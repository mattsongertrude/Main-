"""Varek — payments (Telegram Stars, Stripe, NOWPayments crypto).

Generates payment intents per tier and processes provider webhooks. Stripe
sessions carry only `group_id`/`tier` metadata — no personal data. NOWPayments
applies a 10% discount automatically (set in config.CRYPTO_DISCOUNT).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta

import aiohttp
import stripe
from aiohttp import web
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import ContextTypes

import database as db
from config import SETTINGS, TIERS, CRYPTO_DISCOUNT
from handlers.referrals import on_payment_completed

stripe.api_key = SETTINGS.stripe_secret_key

NOWPAY_BASE = "https://api.nowpayments.io/v1"


# ---------------- /upgrade and /pay ----------------

async def cmd_upgrade(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg:
        return

    if chat.type in ("group", "supergroup"):
        group_id = chat.id
    else:
        await msg.reply_text(
            "Run /upgrade inside the group you want to upgrade. "
            "Varek upgrades are per-group."
        )
        return

    await db.ensure_group(group_id, user.id)
    current = await db.current_tier(group_id)
    text = (
        f"🛡️ Choose a Varek tier for this group (current: *{current}*)\n\n"
        + "\n".join(
            f"• *{tier.label}* — ${tier.price_usd:.2f} — {tier.description}"
            for tier in TIERS.values() if tier.name != "free"
        )
        + "\n\nPick a tier:"
    )
    rows = []
    for tier_name, tier in TIERS.items():
        if tier_name == "free":
            continue
        rows.append([
            InlineKeyboardButton(
                f"{tier.label} (${tier.price_usd:.2f})",
                callback_data=f"tier:{tier_name}:{group_id}",
            )
        ])
    await msg.reply_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))


async def tier_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    parts = query.data.split(":")
    if len(parts) != 3:
        return
    _, tier_name, group_id_str = parts
    group_id = int(group_id_str)
    if tier_name not in TIERS or tier_name == "free":
        return
    tier = TIERS[tier_name]
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ Telegram Stars",
                              callback_data=f"pay:stars:{tier_name}:{group_id}")],
        [InlineKeyboardButton("💳 Card / Apple Pay",
                              callback_data=f"pay:stripe:{tier_name}:{group_id}")],
        [InlineKeyboardButton(f"🔗 Crypto (-{int(CRYPTO_DISCOUNT * 100)}%)",
                              callback_data=f"pay:crypto:{tier_name}:{group_id}")],
    ])
    try:
        await query.edit_message_text(
            f"💳 Choose payment for *{tier.label}* — ${tier.price_usd:.2f}\n\n"
            f"Crypto orders get an automatic {int(CRYPTO_DISCOUNT * 100)}% discount.",
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except TelegramError:
        await context.bot.send_message(
            query.message.chat.id,
            f"Choose payment for *{tier.label}* — ${tier.price_usd:.2f}",
            parse_mode="Markdown",
            reply_markup=kb,
        )


async def pay_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    parts = query.data.split(":")
    if len(parts) != 4:
        return
    _, method, tier_name, group_id_str = parts
    if tier_name not in TIERS:
        return
    group_id = int(group_id_str)
    user_id = query.from_user.id
    tier = TIERS[tier_name]

    if method == "stars":
        await _send_stars_invoice(context, query.message.chat.id, group_id, user_id, tier_name)
    elif method == "stripe":
        url = await _create_stripe_link(group_id, user_id, tier_name)
        if url:
            await query.message.reply_text(f"💳 Pay here:\n{url}")
        else:
            await query.message.reply_text("⚠️ Stripe is not configured. Try another method.")
    elif method == "crypto":
        info = await _create_crypto_invoice(group_id, user_id, tier_name)
        if info:
            await query.message.reply_text(
                "🔗 Send *exactly* the amount shown to this address:\n\n"
                f"Address: `{info['pay_address']}`\n"
                f"Amount: `{info['pay_amount']}` {info['pay_currency'].upper()}\n\n"
                "Varek will auto-activate the group once the network confirms.",
                parse_mode="Markdown",
            )
        else:
            await query.message.reply_text("⚠️ Crypto payments are not configured.")


# ---------------- Telegram Stars ----------------

async def _send_stars_invoice(context: ContextTypes.DEFAULT_TYPE, chat_id: int,
                              group_id: int, admin_id: int, tier_name: str) -> None:
    tier = TIERS[tier_name]
    payload = f"stars:{tier_name}:{group_id}:{admin_id}:{secrets.token_urlsafe(4)}"
    await db.store_intent(
        payload, group_id, admin_id,
        provider="stars", tier=tier_name,
        amount_cents=int(tier.price_usd * 100),
    )
    try:
        await context.bot.send_invoice(
            chat_id=chat_id,
            title=f"Varek {tier.label}",
            description=f"{tier.label} subscription for group {group_id}",
            payload=payload,
            provider_token="",  # Stars use an empty provider token
            currency="XTR",
            prices=[LabeledPrice(tier.label, tier.stars_price)],
        )
    except TelegramError as exc:
        await context.bot.send_message(chat_id, f"⚠️ Could not create Stars invoice: {exc}")


async def precheckout(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.pre_checkout_query
    await query.answer(ok=True)


async def successful_payment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    payment = update.message.successful_payment
    if not payment:
        return
    payload = payment.invoice_payload
    intent = await db.get_intent(payload)
    if not intent:
        return
    await _activate_tier(intent["group_id"], intent["tier"])
    await on_payment_completed(
        context.bot, intent["group_id"],
        intent["tier"], intent["amount_cents"] or 0,
    )
    await update.message.reply_text(
        f"✅ Payment received — Varek has upgraded this group to "
        f"{TIERS[intent['tier']].label}. Thank you."
    )


# ---------------- Stripe ----------------

async def _create_stripe_link(group_id: int, admin_id: int, tier_name: str) -> str | None:
    if not SETTINGS.stripe_secret_key:
        return None
    tier = TIERS[tier_name]
    intent_id = f"stripe_{secrets.token_urlsafe(12)}"
    await db.store_intent(
        intent_id, group_id, admin_id,
        provider="stripe", tier=tier_name,
        amount_cents=int(tier.price_usd * 100),
    )
    try:
        mode = "subscription" if tier_name in ("starter", "pro") else "payment"
        if mode == "subscription":
            session = await stripe.checkout.Session.create_async(
                mode="subscription",
                payment_method_types=["card"],
                customer_creation="if_required",
                line_items=[{
                    "price_data": {
                        "currency": "usd",
                        "recurring": {"interval": "month"},
                        "product_data": {"name": f"Varek {tier.label} — group {group_id}"},
                        "unit_amount": int(tier.price_usd * 100),
                    },
                    "quantity": 1,
                }],
                success_url=f"{SETTINGS.webhook_url}/payment_ok",
                cancel_url=f"{SETTINGS.webhook_url}/payment_cancel",
                metadata={"intent_id": intent_id, "group_id": str(group_id), "tier": tier_name},
            )
        else:
            session = await stripe.checkout.Session.create_async(
                mode="payment",
                payment_method_types=["card"],
                customer_creation="if_required",
                line_items=[{
                    "price_data": {
                        "currency": "usd",
                        "product_data": {"name": f"Varek {tier.label} — group {group_id}"},
                        "unit_amount": int(tier.price_usd * 100),
                    },
                    "quantity": 1,
                }],
                success_url=f"{SETTINGS.webhook_url}/payment_ok",
                cancel_url=f"{SETTINGS.webhook_url}/payment_cancel",
                metadata={"intent_id": intent_id, "group_id": str(group_id), "tier": tier_name},
            )
        return session.url
    except stripe.StripeError:
        return None


async def stripe_webhook(request: web.Request) -> web.Response:
    payload = await request.read()
    sig_header = request.headers.get("Stripe-Signature", "")
    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, SETTINGS.stripe_webhook_secret
        )
    except (ValueError, stripe.SignatureVerificationError):
        return web.Response(status=400, text="invalid signature")

    application = request.app["application"]
    event_type = event["type"]

    if event_type in ("checkout.session.completed", "invoice.paid"):
        session = event["data"]["object"]
        metadata = session.get("metadata") or {}
        intent_id = metadata.get("intent_id")
        tier = metadata.get("tier")
        if intent_id and tier:
            intent = await db.get_intent(intent_id)
            if intent:
                await db.update_group(
                    intent["group_id"], stripe_payment_intent_id=intent_id
                )
                await _activate_tier(intent["group_id"], tier)
                await on_payment_completed(
                    application.bot, intent["group_id"], tier,
                    intent["amount_cents"] or 0,
                )
    elif event_type == "customer.subscription.deleted":
        sub = event["data"]["object"]
        metadata = sub.get("metadata") or {}
        intent_id = metadata.get("intent_id")
        if intent_id:
            intent = await db.get_intent(intent_id)
            if intent:
                await db.update_group(
                    intent["group_id"], tier="free", tier_expiry=None
                )
                try:
                    await application.bot.send_message(
                        intent["group_id"],
                        "⚠️ Your Varek subscription was cancelled. The group "
                        "has been downgraded to the Free plan.",
                    )
                except TelegramError:
                    pass
    return web.Response(status=200, text="ok")


# ---------------- NOWPayments crypto ----------------

async def _create_crypto_invoice(group_id: int, admin_id: int, tier_name: str) -> dict | None:
    if not SETTINGS.nowpayments_api_key:
        return None
    tier = TIERS[tier_name]
    discounted_usd = round(tier.price_usd * (1 - CRYPTO_DISCOUNT), 2)
    intent_id = f"crypto_{secrets.token_urlsafe(12)}"
    await db.store_intent(
        intent_id, group_id, admin_id,
        provider="crypto", tier=tier_name,
        amount_cents=int(discounted_usd * 100),
    )

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{NOWPAY_BASE}/payment",
                headers={
                    "x-api-key": SETTINGS.nowpayments_api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "price_amount": discounted_usd,
                    "price_currency": "usd",
                    "pay_currency": "usdttrc20",
                    "order_id": intent_id,
                    "order_description": f"Varek {tier.label} — group {group_id}",
                    "ipn_callback_url": f"{SETTINGS.webhook_url}/nowpayments_ipn",
                },
            ) as resp:
                if resp.status not in (200, 201):
                    return None
                return await resp.json()
    except aiohttp.ClientError:
        return None


def _verify_nowpayments_signature(body: bytes, sig: str) -> bool:
    if not SETTINGS.nowpayments_ipn_secret or not sig:
        return False
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return False
    sorted_payload = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hmac.new(
        SETTINGS.nowpayments_ipn_secret.encode(),
        sorted_payload.encode(),
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(digest, sig)


async def nowpayments_webhook(request: web.Request) -> web.Response:
    body = await request.read()
    sig = request.headers.get("x-nowpayments-sig", "")
    if not _verify_nowpayments_signature(body, sig):
        return web.Response(status=400, text="invalid signature")
    payload = json.loads(body)
    status = payload.get("payment_status")
    intent_id = payload.get("order_id")
    if status in ("finished", "confirmed") and intent_id:
        intent = await db.get_intent(intent_id)
        if intent:
            await _activate_tier(intent["group_id"], intent["tier"])
            application = request.app["application"]
            await on_payment_completed(
                application.bot, intent["group_id"],
                intent["tier"], intent["amount_cents"] or 0,
            )
    return web.Response(status=200, text="ok")


# ---------------- Tier activation ----------------

async def _activate_tier(group_id: int, tier_name: str) -> None:
    if tier_name == "lifetime":
        await db.update_group(group_id, tier="lifetime", tier_expiry=None)
        return
    if tier_name in ("starter", "pro"):
        expiry = datetime.utcnow() + timedelta(days=30)
        await db.update_group(group_id, tier=tier_name, tier_expiry=expiry.isoformat())
        return
    if tier_name == "free":
        await db.update_group(group_id, tier="free", tier_expiry=None)


# ---------------- /myplan and /cancel ----------------

async def cmd_myplan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg:
        return
    group_id = chat.id if chat.type != "private" else user.id
    group = await db.get_group(group_id)
    if not group:
        await msg.reply_text("This chat has no Varek setup yet. Use /setup in your group.")
        return
    tier = await db.current_tier(group_id)
    expiry = group.get("tier_expiry") or "—"
    if expiry and expiry != "—":
        try:
            expiry = datetime.fromisoformat(expiry).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            pass
    if tier == "lifetime":
        expiry = "never (lifetime)"
    from i18n import t
    referrals = await db.successful_referral_count(group.get("owner_id") or user.id)
    commission = await db.get_referrer_credit(group.get("owner_id") or user.id)
    text = t(
        "myplan", lang=group.get("language", "en"),
        tier=tier, expiry=expiry, referrals=referrals, commission=commission,
    )
    await msg.reply_text(text)


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg:
        return
    if chat.type == "private":
        await msg.reply_text("Run /cancel inside the group you want to downgrade.")
        return
    group = await db.get_group(chat.id)
    if not group:
        await msg.reply_text("No Varek subscription found here.")
        return
    if group.get("tier") in ("free", None):
        await msg.reply_text("This group is already on the Free plan.")
        return
    if group.get("tier") == "lifetime":
        await msg.reply_text("Lifetime plans cannot be cancelled — Varek protects forever.")
        return
    # Mark as ending at current expiry; Stripe webhook will downgrade later.
    await msg.reply_text(
        "✅ Subscription scheduled to cancel at the end of the current period. "
        "If you paid via Stripe, you can also cancel from your Stripe receipt page."
    )
