"""Referral tracking and lifetime-free reward."""
from __future__ import annotations

from telegram import Bot
from telegram.error import TelegramError

import database as db

LIFETIME_THRESHOLD = 5


def referral_link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start=ref_{code}"


async def register_pending_signup(referrer_user_id: int, signup_user_id: int) -> None:
    """User clicked /start ref_XXX — remember their referrer until they /setup a group."""
    await db.set_pending_referral(signup_user_id, referrer_user_id)


async def attach_pending_referral_to_group(user_id: int, group_id: int) -> None:
    """When a user runs /setup, attach their pending referrer to that group."""
    referrer = await db.pop_pending_referral(user_id)
    if referrer is not None and referrer != user_id:
        await db.add_referral(referrer, group_id)


async def on_payment_completed(bot: Bot, group_id: int) -> None:
    """Mark the related referral as complete and reward the referrer if eligible."""
    referrer_id = await db.complete_referral(group_id)
    if not referrer_id:
        return
    count = await db.successful_referral_count(referrer_id)
    try:
        await bot.send_message(
            referrer_id,
            f"🎉 One of your referrals just paid! You now have {count}/{LIFETIME_THRESHOLD} "
            "successful referrals.",
        )
    except TelegramError:
        pass
    if count >= LIFETIME_THRESHOLD:
        conn = await db.db()
        async with conn.execute(
            "SELECT group_id FROM groups WHERE owner_id = ? AND lifetime_free = 0",
            (referrer_id,),
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.update_group(row["group_id"], lifetime_free=1, paid=1)
            try:
                await bot.send_message(
                    referrer_id,
                    "🏆 You've earned *lifetime free access* for one of your groups — "
                    "no more payments required!",
                    parse_mode="Markdown",
                )
            except TelegramError:
                pass
