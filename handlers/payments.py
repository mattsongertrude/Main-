"""Payment flows: Telegram Stars, Stripe Checkout, NOWPayments crypto."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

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
from config import SETTINGS
from handlers.referrals import on_payment_completed

stripe.api_key = SETTINGS.stripe_secret_key

STARS_PRICE = SETTINGS.group_price_usd * 50  # 1 USD ≈ 50 XTR is a rough guideline


async def cmd_pay(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return

    # Determine which group the user wants to pay for
    if chat.type in ("group", "supergroup"):
        group_id = chat.id
    else:
        # in DM, the most recent group they admin'd is implicit; we ask if missing
        await update.message.reply_text(
            "Use this command inside the group you want to activate, or set up the group first."
        )
        return

    await db.ensure_group(group_id, user.id)
    if await db.is_active(group_id):
        await update.effective_message.reply_text("✅ This group is already active. No payment needed.")
        return

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ Telegram Stars", callback_data=f"pay:stars:{group_id}")],
        [InlineKeyboardButton("💳 Card / Apple Pay", callback_data=f"pay:stripe:{group_id}")],
        [InlineKeyboardButton("🔗 Crypto", callback_data=f"pay:crypto:{group_id}")],
    ])
    await update.effective_message.reply_text(
        f"Activate this group for a one-time *${SETTINGS.group_price_usd}*.\n"
        "Pick a payment method below.",
        parse_mode="Markdown",
        reply_markup=kb,
    )


async def pay_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    _, method, group_id_str = query.data.split(":")
    group_id = int(group_id_str)
    user_id = query.from_user.id

    if method == "stars":
        await _send_stars_invoice(context, query.message.chat.id, group_id, user_id)
    elif method == "stripe":
        url = await _create_stripe_link(group_id, user_id)
        if url:
            await query.message.reply_text(f"💳 Pay here: {url}")
        else:
            await query.message.reply_text("Stripe is not configured.")
    elif method == "crypto":
        info = await _create_crypto_invoice(group_id, user_id)
        if info:
            await query.message.reply_text(
                "🔗 Send *exactly* the amount shown to this address:\n\n"
                f"Address: `{info['pay_address']}`\n"
                f"Amount: `{info['pay_amount']}` {info['pay_currency'].upper()}\n\n"
                "We'll auto-activate the group once the network confirms.",
                parse_mode="Markdown",
            )
        else:
            await query.message.reply_text("Crypto payments are not configured.")


# ---------------- Telegram Stars ----------------

async def _send_stars_invoice(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    group_id: int,
    admin_id: int,
) -> None:
    payload = f"stars:{group_id}:{admin_id}"
    await db.store_intent(payload, group_id, admin_id, "stars", None)
    try:
        await context.bot.send_invoice(
            chat_id=chat_id,
            title="Activate moderation bot",
            description=f"One-time activation for group {group_id}",
            payload=payload,
            provider_token="",  # Stars uses an empty provider token
            currency="XTR",
            prices=[LabeledPrice("Activation", STARS_PRICE)],
        )
    except TelegramError as exc:
        await context.bot.send_message(chat_id, f"Could not create Stars invoice: {exc}")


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
    await db.update_group(intent["group_id"], paid=1)
    await on_payment_completed(context.bot, intent["group_id"])
    await update.message.reply_text("✅ Payment received — your group is now activated. Thank you!")


# ---------------- Stripe ----------------

async def _create_stripe_link(group_id: int, admin_id: int) -> str | None:
    if not SETTINGS.stripe_secret_key:
        return None
    intent_id = f"stripe_{secrets.token_urlsafe(12)}"
    await db.store_intent(intent_id, group_id, admin_id, "stripe", None)
    try:
        session = await stripe.checkout.Session.create_async(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": "usd",
                    "product_data": {"name": f"Group activation #{group_id}"},
                    "unit_amount": SETTINGS.group_price_usd * 100,
                },
                "quantity": 1,
            }],
            success_url=f"{SETTINGS.webhook_url}/payment_ok",
            cancel_url=f"{SETTINGS.webhook_url}/payment_cancel",
            metadata={"intent_id": intent_id, "group_id": str(group_id), "admin_id": str(admin_id)},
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

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        metadata = session.get("metadata") or {}
        intent_id = metadata.get("intent_id")
        if intent_id:
            intent = await db.get_intent(intent_id)
            if intent:
                await db.update_group(intent["group_id"], paid=1)
                application = request.app["application"]
                await on_payment_completed(application.bot, intent["group_id"])
    return web.Response(status=200, text="ok")


# ---------------- NOWPayments ----------------

NOWPAY_BASE = "https://api.nowpayments.io/v1"


async def _create_crypto_invoice(group_id: int, admin_id: int) -> dict | None:
    if not SETTINGS.nowpayments_api_key:
        return None
    intent_id = f"crypto_{secrets.token_urlsafe(12)}"
    await db.store_intent(intent_id, group_id, admin_id, "crypto", None)

    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{NOWPAY_BASE}/payment",
            headers={
                "x-api-key": SETTINGS.nowpayments_api_key,
                "Content-Type": "application/json",
            },
            json={
                "price_amount": SETTINGS.group_price_usd,
                "price_currency": "usd",
                "pay_currency": "usdttrc20",
                "order_id": intent_id,
                "order_description": f"Group {group_id} activation",
                "ipn_callback_url": f"{SETTINGS.webhook_url}/nowpayments_ipn",
            },
        ) as resp:
            if resp.status != 201:
                return None
            return await resp.json()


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
            await db.update_group(intent["group_id"], paid=1)
            application = request.app["application"]
            await on_payment_completed(application.bot, intent["group_id"])
    return web.Response(status=200, text="ok")
