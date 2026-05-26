"""Varek — referrals, commissions, and the lifetime-free reward.

Tracks who referred whom, pays out a 20% commission as Telegram Stars on
completed paid signups, and auto-grants Lifetime Pro at 5 completed referrals.
"""
from __future__ import annotations

from telegram import Bot
from telegram.error import TelegramError

import database as db
from config import REFERRAL_COMMISSION, REFERRAL_LIFETIME_THRESHOLD, TIERS, SETTINGS
from i18n import t


def referral_link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start=REF{code}"


async def register_pending_signup(referrer_user_id: int, signup_user_id: int) -> None:
    """User clicked /start REFXXX — remember their referrer until they /setup a group."""
    await db.set_pending_referral(signup_user_id, referrer_user_id)


async def attach_pending_referral_to_group(user_id: int, group_id: int) -> None:
    """When a user runs /setup, attach their pending referrer to that group."""
    referrer = await db.pop_pending_referral(user_id)
    if referrer is not None and referrer != user_id:
        await db.add_referral(referrer, group_id)


async def on_payment_completed(bot: Bot, group_id: int, tier: str, amount_cents: int) -> None:
    """Called after a successful payment of any kind. Pays out commission and
    triggers the lifetime upgrade if the referrer hits 5 completed referrals."""
    commission_cents = int(amount_cents * REFERRAL_COMMISSION)
    tier_info = TIERS.get(tier)
    stars_cut = int((tier_info.stars_price if tier_info else 0) * REFERRAL_COMMISSION)

    referrer_id = await db.complete_referral(group_id, stars_cut)
    if not referrer_id:
        return

    total_credit = await db.add_referrer_credit(referrer_id, stars_cut)
    await db.mark_commission_paid(referrer_id, group_id)

    count = await db.successful_referral_count(referrer_id)
    try:
        await bot.send_message(
            referrer_id,
            f"🎉 A referred group just subscribed to {tier_info.label if tier_info else tier}!\n"
            f"You earned +{stars_cut} stars (20% commission). "
            f"Total earnings: {total_credit} stars.\n"
            f"Progress: {count}/{REFERRAL_LIFETIME_THRESHOLD} referrals toward Lifetime Pro.",
        )
    except TelegramError:
        pass

    if count >= REFERRAL_LIFETIME_THRESHOLD:
        conn = await db.db()
        async with conn.execute(
            "SELECT group_id FROM groups WHERE owner_id = ? AND tier != 'lifetime' LIMIT 1",
            (referrer_id,),
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.update_group(row["group_id"], tier="lifetime", tier_expiry=None)
            try:
                await bot.send_message(
                    referrer_id,
                    "🎉 You've referred 5 groups! You've earned **Lifetime Pro** "
                    "access for free — Varek will stand guard forever.",
                    parse_mode="Markdown",
                )
            except TelegramError:
                pass


async def referral_dashboard_text(user_id: int, bot_username: str) -> str:
    """Build the /referral and 🎁 Refer & Earn dashboard text."""
    # Use the user's most recent group as the dashboard reference.
    conn = await db.db()
    async with conn.execute(
        "SELECT * FROM groups WHERE owner_id = ? ORDER BY group_id DESC LIMIT 1",
        (user_id,),
    ) as cur:
        row = await cur.fetchone()
    if row:
        code = row["referral_code"]
        lang = row["language"] or "en"
    else:
        # Fallback: synthesise a personal code keyed off user_id for sharing.
        code = f"U{user_id}"
        lang = SETTINGS.default_language
    count = await db.successful_referral_count(user_id)
    stars = await db.get_referrer_credit(user_id)
    link = referral_link(bot_username, code)
    body = t(
        "referral_dashboard",
        lang=lang,
        link=link,
        count=count,
        stars=stars,
    )
    remaining = max(0, REFERRAL_LIFETIME_THRESHOLD - count)
    if remaining:
        body += f"\n\n{remaining} more referral(s) = Lifetime Pro ($49 value)."
    return body
