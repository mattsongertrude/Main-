"""Captcha, raid protection, banned words, link blocking, forwards & verification."""
from __future__ import annotations

import asyncio
import random
import re
from collections import defaultdict, deque
from datetime import datetime, timedelta

from telegram import (
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError
from telegram.ext import ContextTypes

import database as db

URL_RE = re.compile(r"https?://", re.IGNORECASE)

# Per-group rolling join window for raid detection {group_id: deque[timestamps]}
_join_window: dict[int, deque[datetime]] = defaultdict(lambda: deque(maxlen=50))
RAID_THRESHOLD = 5
RAID_WINDOW = timedelta(seconds=60)

CAPTCHA_TIMEOUT = 60  # seconds
WARN_MUTE_THRESHOLD = 3
WARN_BAN_THRESHOLD = 5


def _is_url_message(text: str | None) -> bool:
    return bool(text and URL_RE.search(text))


async def _log_action(
    context: ContextTypes.DEFAULT_TYPE,
    group_id: int,
    action: str,
    user_id: int,
    reason: str,
) -> None:
    await db.add_log(group_id, action, user_id, reason)
    group = await db.get_group(group_id)
    if group and group.get("log_channel_id"):
        try:
            await context.bot.send_message(
                chat_id=group["log_channel_id"],
                text=f"[{action.upper()}] user `{user_id}` — {reason}",
                parse_mode="Markdown",
            )
        except TelegramError:
            pass


async def _is_admin(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR)
    except TelegramError:
        return False


# ---------------- Captcha ----------------

def _build_captcha() -> tuple[str, str, InlineKeyboardMarkup]:
    a, b = random.randint(2, 9), random.randint(2, 9)
    answer = str(a + b)
    options = {answer}
    while len(options) < 4:
        options.add(str(int(answer) + random.randint(-5, 5) or int(answer) + 1))
    opts = list(options)
    random.shuffle(opts)
    buttons = [
        InlineKeyboardButton(o, callback_data=f"captcha:{o}") for o in opts
    ]
    keyboard = InlineKeyboardMarkup([buttons])
    question = f"What is {a} + {b}?"
    return question, answer, keyboard


async def on_new_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or not msg.new_chat_members:
        return

    await db.ensure_group(chat.id, chat.id)

    # raid detection
    now = datetime.utcnow()
    window = _join_window[chat.id]
    window.append(now)
    recent = [t for t in window if now - t <= RAID_WINDOW]
    if len(recent) > RAID_THRESHOLD:
        await _trigger_raid_protection(context, chat.id)

    for user in msg.new_chat_members:
        if user.is_bot:
            continue
        await db.ensure_member(user.id, chat.id)
        await db.update_member(user.id, chat.id, join_date=datetime.utcnow().isoformat())

        # Verification levels
        group = await db.get_group(chat.id)
        min_age = (group or {}).get("min_account_age_days", 0)
        if min_age and _account_age_days(user.id) < min_age:
            try:
                await context.bot.restrict_chat_member(
                    chat.id, user.id,
                    ChatPermissions(can_send_messages=False),
                )
                await msg.reply_text(
                    f"{user.full_name}, your account is too new for this group. "
                    f"Minimum age: {min_age} days."
                )
                await _log_action(context, chat.id, "restrict", user.id, "account too new")
                continue
            except TelegramError:
                pass

        # Captcha
        question, answer, kb = _build_captcha()
        try:
            await context.bot.restrict_chat_member(
                chat.id, user.id,
                ChatPermissions(can_send_messages=False),
            )
        except TelegramError:
            pass
        await db.store_captcha(
            user.id, chat.id, answer,
            datetime.utcnow() + timedelta(seconds=CAPTCHA_TIMEOUT),
        )
        try:
            sent = await msg.reply_text(
                f"Welcome {user.full_name}! Please solve to verify:\n{question}",
                reply_markup=kb,
            )
        except TelegramError:
            sent = None

        context.job_queue.run_once(
            _captcha_timeout_job,
            CAPTCHA_TIMEOUT + 1,
            data={
                "user_id": user.id,
                "chat_id": chat.id,
                "message_id": sent.message_id if sent else None,
            },
            name=f"captcha:{chat.id}:{user.id}",
        )

        # Welcome message + rules DM are handled in premium.py via the same event
        from handlers.premium import send_welcome, dm_rules
        await send_welcome(context, chat, user)
        await dm_rules(context, chat, user)


def _account_age_days(user_id: int) -> int:
    # Heuristic: Telegram IDs grow monotonically (~1B/year recently). Lower
    # ids = older accounts. We anchor "today" at ~8.5B and treat anything
    # below 1B as effectively ancient. Used only as a rough verification gate.
    if user_id < 1_000_000_000:
        return 365 * 10
    today_id_anchor = 8_500_000_000
    ids_per_day = 1_000_000_000 / 365
    return max(0, int((today_id_anchor - user_id) / ids_per_day))


async def _captcha_timeout_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data
    user_id, chat_id = data["user_id"], data["chat_id"]
    captcha = await db.get_captcha(user_id, chat_id)
    if not captcha:
        return
    await db.delete_captcha(user_id, chat_id)
    try:
        await context.bot.ban_chat_member(chat_id, user_id)
        await context.bot.unban_chat_member(chat_id, user_id)  # kick, not ban
    except TelegramError:
        pass
    await _log_action(context, chat_id, "kick", user_id, "failed captcha")
    if data.get("message_id"):
        try:
            await context.bot.delete_message(chat_id, data["message_id"])
        except TelegramError:
            pass


async def captcha_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    chat_id = query.message.chat.id
    user_id = query.from_user.id
    pending = await db.get_captcha(user_id, chat_id)
    if not pending:
        await query.edit_message_text("This captcha is no longer active.")
        return
    _, picked = query.data.split(":", 1)
    if picked == pending["answer"]:
        await db.delete_captcha(user_id, chat_id)
        try:
            await context.bot.restrict_chat_member(
                chat_id, user_id,
                ChatPermissions(
                    can_send_messages=True,
                    can_send_audios=True,
                    can_send_documents=True,
                    can_send_photos=True,
                    can_send_videos=True,
                    can_send_video_notes=True,
                    can_send_voice_notes=True,
                    can_send_polls=True,
                    can_send_other_messages=True,
                    can_add_web_page_previews=True,
                ),
            )
        except TelegramError:
            pass
        await query.edit_message_text(f"{query.from_user.full_name} verified — welcome!")
    else:
        await query.answer("Wrong answer, try again.", show_alert=True)


# ---------------- Raid protection ----------------

async def _trigger_raid_protection(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    group = await db.get_group(chat_id)
    if group and group.get("slow_mode_active"):
        return
    await db.update_group(chat_id, slow_mode_active=1)
    try:
        await context.bot.set_chat_permissions(
            chat_id,
            ChatPermissions(
                can_send_messages=True,
                can_send_audios=False,
                can_send_documents=False,
                can_send_photos=False,
                can_send_videos=False,
                can_send_video_notes=False,
                can_send_voice_notes=False,
                can_send_polls=False,
                can_send_other_messages=False,
                can_add_web_page_previews=False,
            ),
        )
    except TelegramError:
        pass
    await _log_action(context, chat_id, "raid", 0, "raid detected, slow mode enabled")
    from handlers.premium import alert_admins
    await alert_admins(context, chat_id, "Raid detected — slow mode enabled.")


# ---------------- Message filtering ----------------

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or chat.type == "private":
        return
    if user.is_bot:
        return

    await db.ensure_group(chat.id, chat.id)
    if not await db.is_active(chat.id):
        return  # bot disabled until paid

    member = await db.ensure_member(user.id, chat.id)
    await db.record_message(chat.id, user.id)
    await db.increment_member(user.id, chat.id, "message_count")

    if member.get("is_vip"):
        return

    if await _is_admin(context, chat.id, user.id):
        return

    group = await db.get_group(chat.id)
    text = msg.text or msg.caption or ""

    # link blocking for new users
    if _is_url_message(text):
        joined = datetime.fromisoformat(member["join_date"])
        if datetime.utcnow() - joined < timedelta(hours=24):
            await _delete_and_warn(context, msg, user.id, "link from new user")
            return

    # banned words
    banned = db.json_load(group.get("banned_words"), [])
    lowered = text.lower()
    for word in banned:
        if word.lower() in lowered:
            await _delete_and_warn(context, msg, user.id, f"banned word: {word}")
            return

    # forwarded messages
    if group.get("forwards_blocked"):
        fwd_chat = msg.forward_from_chat
        if fwd_chat is not None:
            whitelist = db.json_load(group.get("whitelisted_channels"), [])
            if fwd_chat.id not in whitelist:
                try:
                    await msg.delete()
                except TelegramError:
                    pass
                await _log_action(context, chat.id, "forward_block", user.id,
                                   f"forward from {fwd_chat.id}")
                try:
                    await context.bot.send_message(
                        user.id,
                        f"Your forwarded message in {chat.title} was removed — forwards from "
                        f"non-whitelisted channels are blocked.",
                    )
                except TelegramError:
                    pass
                return

    # lockdown mode — only admins can speak
    if group.get("lockdown_active"):
        try:
            await msg.delete()
        except TelegramError:
            pass
        return

    # auto-purge scheduling for individual message
    duration = group.get("autopurge_duration")
    if duration:
        delay = _parse_duration(duration)
        if delay:
            context.job_queue.run_once(
                _purge_one_job,
                delay,
                data={"chat_id": chat.id, "message_id": msg.message_id},
                name=f"purge:{chat.id}:{msg.message_id}",
            )


def _parse_duration(d: str) -> int | None:
    d = d.strip().lower()
    if d.endswith("h"):
        return int(d[:-1]) * 3600
    if d.endswith("d"):
        return int(d[:-1]) * 86400
    return None


async def _purge_one_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data
    try:
        await context.bot.delete_message(data["chat_id"], data["message_id"])
    except TelegramError:
        pass


async def _delete_and_warn(
    context: ContextTypes.DEFAULT_TYPE,
    msg,
    user_id: int,
    reason: str,
) -> None:
    chat_id = msg.chat.id
    try:
        await msg.delete()
    except TelegramError:
        pass
    warnings = await db.increment_member(user_id, chat_id, "warning_count")
    await db.increment_member(user_id, chat_id, "score", -2)
    await _log_action(context, chat_id, "warn", user_id, reason)

    try:
        await context.bot.send_message(
            chat_id,
            f"⚠️ <a href='tg://user?id={user_id}'>User</a> warned "
            f"({warnings}/{WARN_BAN_THRESHOLD}) — {reason}",
            parse_mode="HTML",
        )
    except TelegramError:
        pass

    if warnings >= WARN_BAN_THRESHOLD:
        try:
            await context.bot.ban_chat_member(chat_id, user_id)
            await db.update_member(user_id, chat_id, is_banned=1)
            await _log_action(context, chat_id, "ban", user_id, "5 warnings")
        except TelegramError:
            pass
    elif warnings >= WARN_MUTE_THRESHOLD:
        until = datetime.utcnow() + timedelta(hours=24)
        try:
            await context.bot.restrict_chat_member(
                chat_id, user_id,
                ChatPermissions(can_send_messages=False),
                until_date=until,
            )
            await db.update_member(user_id, chat_id, mute_until=until.isoformat())
            await _log_action(context, chat_id, "mute", user_id, "3 warnings — 24h mute")
        except TelegramError:
            pass


# Periodic job to reward good behavior (called from main.py)
async def score_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slowly increase score of users with no recent warnings."""
    conn = await db.db()
    async with conn.execute(
        """SELECT user_id, group_id, warning_count, message_count FROM members
           WHERE is_banned = 0"""
    ) as cur:
        rows = await cur.fetchall()
    for r in rows:
        # +1 point per tick if you have no warnings and have been chatting
        if r["warning_count"] == 0 and r["message_count"] > 0:
            await db.increment_member(r["user_id"], r["group_id"], "score", 1)
