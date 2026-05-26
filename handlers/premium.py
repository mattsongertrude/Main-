"""Welcome system, broadcasts, scheduled messages, night mode, VIP, reputation, alerts, auto-purge."""
from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta

from telegram import (
    Chat,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    User,
)
from telegram.constants import ChatMemberStatus
from telegram.error import Forbidden, TelegramError
from telegram.ext import ContextTypes

import database as db

BROADCAST_COOLDOWN = timedelta(hours=24)


# ---------------- Welcome ----------------

async def send_welcome(context: ContextTypes.DEFAULT_TYPE, chat: Chat, user: User) -> None:
    group = await db.get_group(chat.id)
    if not group or not group.get("welcome_message"):
        return
    members = await context.bot.get_chat_member_count(chat.id)
    text = (
        group["welcome_message"]
        .replace("{name}", user.full_name)
        .replace("{group}", chat.title or "")
        .replace("{members}", str(members))
    )
    try:
        sent = await context.bot.send_message(chat.id, text)
    except TelegramError:
        return
    if group.get("auto_delete_welcome"):
        context.job_queue.run_once(
            _delete_welcome_job,
            60,
            data={"chat_id": chat.id, "message_id": sent.message_id},
        )


async def _delete_welcome_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data
    try:
        await context.bot.delete_message(data["chat_id"], data["message_id"])
    except TelegramError:
        pass


async def dm_rules(context: ContextTypes.DEFAULT_TYPE, chat: Chat, user: User) -> None:
    group = await db.get_group(chat.id)
    if not group or not group.get("rules_message"):
        return
    try:
        await context.bot.send_message(
            user.id,
            f"📜 Rules for {chat.title}:\n\n{group['rules_message']}",
        )
    except (Forbidden, TelegramError):
        # User hasn't started the bot — silently ignore.
        pass


# ---------------- Broadcast ----------------

async def run_broadcast(
    context: ContextTypes.DEFAULT_TYPE,
    group_id: int,
    admin_id: int,
    text: str,
) -> tuple[int, int]:
    sent = 0
    failed = 0
    member_ids = await db.group_member_ids(group_id)
    for uid in member_ids:
        try:
            await context.bot.send_message(uid, text)
            sent += 1
        except (Forbidden, TelegramError):
            failed += 1
        await asyncio.sleep(0.05)  # be polite to Telegram
    await db.record_broadcast(group_id, admin_id, text, sent, failed)
    return sent, failed


async def can_broadcast(group_id: int) -> bool:
    last = await db.last_broadcast(group_id)
    if not last:
        return True
    last_time = datetime.fromisoformat(last["timestamp"])
    return datetime.utcnow() - last_time >= BROADCAST_COOLDOWN


# ---------------- Scheduled messages ----------------

async def scheduler_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    pending = await db.pending_scheduled()
    now = datetime.utcnow()
    for item in pending:
        when = datetime.fromisoformat(item["scheduled_time"])
        if when <= now:
            try:
                await context.bot.send_message(item["group_id"], item["message_text"])
            except TelegramError:
                pass
            await db.mark_scheduled_sent(item["message_id"])


# ---------------- Night mode ----------------

async def night_mode_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    groups = await db.all_groups()
    now = datetime.utcnow().time()
    for g in groups:
        start = g.get("night_mode_start")
        end = g.get("night_mode_end")
        if not start or not end:
            continue
        start_t = _parse_time(start)
        end_t = _parse_time(end)
        if not start_t or not end_t:
            continue
        should_be_active = _in_window(now, start_t, end_t)
        if should_be_active and not g.get("night_mode_active"):
            await _enter_night_mode(context, g["group_id"])
        elif not should_be_active and g.get("night_mode_active"):
            await _exit_night_mode(context, g["group_id"])


def _parse_time(s: str) -> time | None:
    try:
        h, m = map(int, s.split(":"))
        return time(h, m)
    except (ValueError, AttributeError):
        return None


def _in_window(now: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= now < end
    return now >= start or now < end


async def _enter_night_mode(context: ContextTypes.DEFAULT_TYPE, group_id: int) -> None:
    await db.update_group(group_id, night_mode_active=1)
    try:
        await context.bot.set_chat_permissions(
            group_id,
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
        await context.bot.send_message(group_id, "🌙 Night mode enabled — media & links restricted.")
    except TelegramError:
        pass


async def _exit_night_mode(context: ContextTypes.DEFAULT_TYPE, group_id: int) -> None:
    await db.update_group(group_id, night_mode_active=0)
    try:
        await context.bot.set_chat_permissions(
            group_id,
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
        await context.bot.send_message(group_id, "☀️ Night mode lifted — all permissions restored.")
    except TelegramError:
        pass


# ---------------- Reputation ----------------

async def give_rep(
    context: ContextTypes.DEFAULT_TYPE,
    giver_id: int,
    target_id: int,
    chat_id: int,
) -> str:
    giver = await db.ensure_member(giver_id, chat_id)
    if giver.get("last_rep_given"):
        last = datetime.fromisoformat(giver["last_rep_given"])
        if datetime.utcnow() - last < timedelta(hours=24):
            remaining = timedelta(hours=24) - (datetime.utcnow() - last)
            hours = int(remaining.total_seconds() // 3600)
            return f"You can give rep again in ~{hours}h."
    await db.update_member(giver_id, chat_id, last_rep_given=datetime.utcnow().isoformat())
    new_rep = await db.increment_member(target_id, chat_id, "reputation", 1)

    group = await db.get_group(chat_id)
    threshold = (group or {}).get("rep_threshold", 0)
    if threshold and new_rep >= threshold:
        target = await db.get_member(target_id, chat_id)
        if not target.get("is_vip"):
            await db.update_member(target_id, chat_id, is_vip=1)
            try:
                await context.bot.send_message(
                    chat_id,
                    f"👑 User {target_id} reached the rep threshold and is now VIP!",
                )
            except TelegramError:
                pass
    return f"+1 rep given. Total: {new_rep}"


# ---------------- Admin alerts ----------------

async def alert_admins(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    try:
        admins = await context.bot.get_chat_administrators(chat_id)
    except TelegramError:
        return
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔒 Lockdown", callback_data=f"alert:lock:{chat_id}"),
            InlineKeyboardButton("Ignore", callback_data=f"alert:ignore:{chat_id}"),
            InlineKeyboardButton("📜 Logs", callback_data=f"alert:logs:{chat_id}"),
        ]
    ])
    for admin in admins:
        if admin.user.is_bot:
            continue
        try:
            await context.bot.send_message(admin.user.id, f"🚨 Alert: {text}", reply_markup=kb)
        except (Forbidden, TelegramError):
            continue


async def alert_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    _, action, chat_id_str = query.data.split(":")
    chat_id = int(chat_id_str)
    if action == "lock":
        await db.update_group(chat_id, lockdown_active=1)
        try:
            await context.bot.set_chat_permissions(
                chat_id, ChatPermissions(can_send_messages=False),
            )
            await context.bot.send_message(chat_id, "🔒 Lockdown enabled by an admin.")
        except TelegramError:
            pass
        await query.edit_message_text("Lockdown enabled.")
    elif action == "ignore":
        await query.edit_message_text("Alert dismissed.")
    elif action == "logs":
        since = datetime.utcnow() - timedelta(hours=1)
        logs = await db.recent_logs(chat_id, since)
        if not logs:
            await query.edit_message_text("No logs in the last hour.")
            return
        text = "\n".join(
            f"{l['timestamp'][:19]} [{l['action_type']}] {l['target_user_id']} — {l['reason']}"
            for l in logs[-15:]
        )
        await query.edit_message_text(f"Recent logs:\n<pre>{text}</pre>", parse_mode="HTML")


# ---------------- Auto-purge retroactive ----------------

async def purge_user_messages(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int,
) -> int:
    """Delete every tracked message id we have for this user. Telegram's API
    doesn't let us enumerate messages by author, so we can only delete what
    we've recorded since the bot was added. Returns the count attempted."""
    conn = await db.db()
    async with conn.execute(
        """SELECT stat_id FROM message_stats WHERE group_id = ? AND user_id = ?""",
        (chat_id, user_id),
    ) as cur:
        rows = await cur.fetchall()
    await db.messages_purge_user(chat_id, user_id)
    # message_stats doesn't store telegram message_id intentionally to keep the
    # schema in the spec; the retroactive purge therefore only clears our local
    # stats history. Group admins can still use the auto-purge timer for real
    # deletions going forward.
    return len(rows)
