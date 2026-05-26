"""Varek — premium features.

Welcome system, broadcast tool, scheduled messages, night mode, VIP, admin
alerts, reputation, and retroactive auto-purge — gated by tier in commands.py.
"""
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
from telegram.error import Forbidden, TelegramError
from telegram.ext import ContextTypes

import database as db
from config import BROADCAST_COOLDOWN_HOURS, REP_COOLDOWN_HOURS
from i18n import t


# ---------------- Welcome ----------------

async def send_welcome(context: ContextTypes.DEFAULT_TYPE, chat: Chat, user: User) -> None:
    group = await db.get_group(chat.id)
    if not group or not group.get("welcome_message"):
        return
    try:
        members = await context.bot.get_chat_member_count(chat.id)
    except TelegramError:
        members = 0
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
        pass


# ---------------- Broadcast ----------------

async def run_broadcast(context: ContextTypes.DEFAULT_TYPE, group_id: int,
                         admin_id: int, text: str) -> tuple[int, int]:
    sent = 0
    failed = 0
    member_ids = await db.group_member_ids(group_id)
    for uid in member_ids:
        try:
            await context.bot.send_message(uid, text)
            sent += 1
        except (Forbidden, TelegramError):
            failed += 1
        await asyncio.sleep(0.05)
    await db.record_broadcast(group_id, admin_id, text, sent, failed)
    return sent, failed


async def can_broadcast(group_id: int) -> bool:
    last = await db.last_broadcast(group_id)
    if not last:
        return True
    try:
        last_time = datetime.fromisoformat(last["timestamp"])
    except (ValueError, TypeError):
        return True
    return datetime.utcnow() - last_time >= timedelta(hours=BROADCAST_COOLDOWN_HOURS)


# ---------------- Scheduled messages ----------------

async def scheduler_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    pending = await db.pending_scheduled()
    now = datetime.utcnow()
    for item in pending:
        try:
            when = datetime.fromisoformat(item["scheduled_time"])
        except (ValueError, TypeError):
            continue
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
            await _enter_night_mode(context, g["group_id"], g.get("language", "en"))
        elif not should_be_active and g.get("night_mode_active"):
            await _exit_night_mode(context, g["group_id"], g.get("language", "en"))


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


async def _enter_night_mode(context: ContextTypes.DEFAULT_TYPE, group_id: int, lang: str) -> None:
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
        await context.bot.send_message(group_id, t("night_mode_on", lang=lang))
    except TelegramError:
        pass


async def _exit_night_mode(context: ContextTypes.DEFAULT_TYPE, group_id: int, lang: str) -> None:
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
        await context.bot.send_message(group_id, t("night_mode_off", lang=lang))
    except TelegramError:
        pass


# ---------------- Reputation ----------------

async def give_rep(context: ContextTypes.DEFAULT_TYPE, giver_id: int,
                   target_id: int, chat_id: int) -> str:
    group = await db.get_group(chat_id)
    lang = (group or {}).get("language", "en")
    giver = await db.ensure_member(giver_id, chat_id)
    if giver.get("last_rep_given"):
        try:
            last = datetime.fromisoformat(giver["last_rep_given"])
            if datetime.utcnow() - last < timedelta(hours=REP_COOLDOWN_HOURS):
                remaining = timedelta(hours=REP_COOLDOWN_HOURS) - (datetime.utcnow() - last)
                hours = max(1, int(remaining.total_seconds() // 3600))
                return t("rep_cooldown", lang=lang, hours=hours)
        except (ValueError, TypeError):
            pass
    await db.update_member(giver_id, chat_id, last_rep_given=datetime.utcnow().isoformat())
    new_rep = await db.increment_member(target_id, chat_id, "reputation", 1)

    threshold = (group or {}).get("rep_threshold", 0)
    if threshold and new_rep >= threshold:
        target = await db.get_member(target_id, chat_id)
        if target and not target.get("is_vip"):
            await db.update_member(target_id, chat_id, is_vip=1)
            try:
                await context.bot.send_message(
                    chat_id,
                    f"👑 User {target_id} reached the rep threshold and is now VIP!",
                )
            except TelegramError:
                pass
    return t("rep_given", lang=lang, total=new_rep)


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
            await context.bot.send_message(admin.user.id, f"🚨 Varek alert: {text}", reply_markup=kb)
        except (Forbidden, TelegramError):
            continue


async def alert_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    parts = query.data.split(":")
    if len(parts) != 3:
        return
    _, action, chat_id_str = parts
    chat_id = int(chat_id_str)
    group = await db.get_group(chat_id)
    lang = (group or {}).get("language", "en")
    if action == "lock":
        await db.update_group(chat_id, lockdown_active=1)
        try:
            await context.bot.set_chat_permissions(
                chat_id, ChatPermissions(can_send_messages=False),
            )
            await context.bot.send_message(chat_id, t("lockdown_enabled", lang=lang))
        except TelegramError:
            pass
        try:
            await query.edit_message_text("Lockdown enabled.")
        except TelegramError:
            pass
    elif action == "ignore":
        try:
            await query.edit_message_text("Alert dismissed.")
        except TelegramError:
            pass
    elif action == "logs":
        since = datetime.utcnow() - timedelta(hours=1)
        logs = await db.recent_logs(chat_id, since)
        if not logs:
            try:
                await query.edit_message_text("No logs in the last hour.")
            except TelegramError:
                pass
            return
        text = "\n".join(
            f"{l['timestamp'][:19]} [{l['action_type']}] {l['target_user_id']} — {l['reason']}"
            for l in logs[-15:]
        )
        try:
            await query.edit_message_text(f"Recent logs:\n<pre>{text}</pre>", parse_mode="HTML")
        except TelegramError:
            pass


# ---------------- Auto-purge retroactive ----------------

async def purge_user_messages(context: ContextTypes.DEFAULT_TYPE,
                              chat_id: int, user_id: int) -> int:
    """Clear tracked stats for the user (Telegram's API does not let bots
    enumerate every message a user has sent)."""
    return await db.messages_purge_user(chat_id, user_id)
