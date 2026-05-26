"""All admin commands."""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import wraps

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
from config import SETTINGS
from handlers import premium, referrals


def admin_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat = update.effective_chat
        user = update.effective_user
        if not chat or not user:
            return
        if chat.type == "private":
            return await func(update, context)
        try:
            member = await context.bot.get_chat_member(chat.id, user.id)
        except TelegramError:
            return
        if member.status not in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR):
            await update.message.reply_text("Admin only.")
            return
        return await func(update, context)
    return wrapper


def group_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.type == "private":
            await update.message.reply_text("Run this inside the group.")
            return
        return await func(update, context)
    return wrapper


def _target_from_message(update: Update) -> int | None:
    msg = update.effective_message
    if msg.reply_to_message and msg.reply_to_message.from_user:
        return msg.reply_to_message.from_user.id
    if msg.entities:
        for ent in msg.entities:
            if ent.type == "text_mention" and ent.user:
                return ent.user.id
    return None


# ---------------- /start ----------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    args = context.args or []
    if args and args[0].startswith("ref_"):
        code = args[0][4:]
        group = await db.group_by_referral_code(code)
        if group:
            await referrals.register_pending_signup(group["owner_id"], user.id)
    await msg.reply_text(
        "👋 Hi! I'm a moderation bot for Telegram groups.\n\n"
        "Add me to your group as admin, then run /setup inside the group to begin.\n"
        "Free 7-day trial. After that, /pay activates it for life — $10 one-time."
    )


# ---------------- /setup ----------------

@group_only
@admin_only
async def cmd_setup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    await db.ensure_group(chat.id, user.id)
    await referrals.attach_pending_referral_to_group(user.id, chat.id)
    days_left = await db.trial_days_left(chat.id)
    text = (
        "✅ Setup started.\n\n"
        "To finish:\n"
        "1. Make sure I have permission to delete messages, ban users, and pin posts.\n"
        "2. Forward me a message from your private log channel and reply to it with "
        "`/setlog` to set the audit log destination.\n"
        "3. Use `/setwelcome`, `/setrules`, `/addword` to configure moderation.\n\n"
        f"Trial: {days_left} day(s) remaining. Use `/pay` to activate forever."
    )
    await update.message.reply_text(text, parse_mode="Markdown")


@group_only
@admin_only
async def cmd_setlog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg.reply_to_message or not msg.reply_to_message.forward_from_chat:
        await msg.reply_text(
            "Reply to a message forwarded from your private channel with /setlog."
        )
        return
    chan = msg.reply_to_message.forward_from_chat
    await db.update_group(update.effective_chat.id, log_channel_id=chan.id)
    await msg.reply_text(f"📝 Log channel set to {chan.title or chan.id}.")


# ---------------- /referral ----------------

async def cmd_referral(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    group = await db.ensure_group(chat.id if chat.type != "private" else user.id, user.id)
    me = await context.bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{group['referral_code']}"
    count = await db.successful_referral_count(user.id)
    await update.message.reply_text(
        f"🔗 Your referral link:\n{link}\n\nSuccessful referrals: {count}/5\n"
        "5 paid referrals = lifetime free access for one of your groups."
    )


# ---------------- Banned words ----------------

@group_only
@admin_only
async def cmd_addword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /addword <word>")
        return
    word = " ".join(context.args).strip().lower()
    group = await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    words = db.json_load(group.get("banned_words"), [])
    if word not in words:
        words.append(word)
    await db.update_group(update.effective_chat.id, banned_words=db.json_dump(words))
    await update.message.reply_text(f"Added `{word}` to the banned list.", parse_mode="Markdown")


@group_only
@admin_only
async def cmd_removeword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /removeword <word>")
        return
    word = " ".join(context.args).strip().lower()
    group = await db.get_group(update.effective_chat.id)
    words = db.json_load(group.get("banned_words") if group else None, [])
    if word in words:
        words.remove(word)
        await db.update_group(update.effective_chat.id, banned_words=db.json_dump(words))
        await update.message.reply_text(f"Removed `{word}`.", parse_mode="Markdown")
    else:
        await update.message.reply_text("Not in the list.")


# ---------------- Warnings / score ----------------

@group_only
@admin_only
async def cmd_warnings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update)
    if not target:
        await update.message.reply_text("Reply to the user with /warnings.")
        return
    member = await db.ensure_member(target, update.effective_chat.id)
    await update.message.reply_text(
        f"User `{target}` has {member['warning_count']} warning(s).",
        parse_mode="Markdown",
    )


@group_only
@admin_only
async def cmd_resetwarnings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update)
    if not target:
        await update.message.reply_text("Reply to the user with /resetwarnings.")
        return
    await db.update_member(target, update.effective_chat.id, warning_count=0)
    await update.message.reply_text(f"Warnings reset for `{target}`.", parse_mode="Markdown")


@group_only
async def cmd_score(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update) or update.effective_user.id
    member = await db.ensure_member(target, update.effective_chat.id)
    await update.message.reply_text(
        f"User `{target}`: score = {member['score']}, rep = {member['reputation']}",
        parse_mode="Markdown",
    )


# ---------------- /stats ----------------

@group_only
@admin_only
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    member_total = await context.bot.get_chat_member_count(chat.id)
    since = datetime.utcnow() - timedelta(days=7)
    logs = await db.recent_logs(chat.id, since)
    bans = sum(1 for l in logs if l["action_type"] == "ban")
    warns = sum(1 for l in logs if l["action_type"] == "warn")
    spam = sum(1 for l in logs if l["action_type"] in ("warn", "forward_block"))
    await update.message.reply_text(
        f"📈 Stats (7d):\nMembers: {member_total}\nBans: {bans}\nWarnings: {warns}\nSpam removed: {spam}"
    )


# ---------------- Welcome & rules ----------------

@group_only
@admin_only
async def cmd_setwelcome(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        await update.message.reply_text(
            "Usage: /setwelcome <message>\nVariables: {name}, {group}, {members}"
        )
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, welcome_message=text, auto_delete_welcome=1)
    await update.message.reply_text("✅ Welcome message saved.")


@group_only
@admin_only
async def cmd_setrules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        await update.message.reply_text("Usage: /setrules <rules text>")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, rules_message=text)
    await update.message.reply_text("✅ Rules saved — they will DM new joiners.")


# ---------------- Auto-purge ----------------

@group_only
@admin_only
async def cmd_autopurge(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /autopurge 1h | 24h | 7d | off")
        return
    arg = context.args[0].lower()
    if arg == "off":
        await db.update_group(update.effective_chat.id, autopurge_duration=None)
        await update.message.reply_text("Auto-purge disabled.")
        return
    if arg not in ("1h", "24h", "7d"):
        await update.message.reply_text("Allowed: 1h, 24h, 7d, off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, autopurge_duration=arg)
    await update.message.reply_text(f"Auto-purge set: messages auto-delete after {arg}.")


# ---------------- Broadcast ----------------

@group_only
@admin_only
async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    if not context.args:
        await update.message.reply_text("Usage: /broadcast <message>")
        return
    if not await premium.can_broadcast(chat_id):
        await update.message.reply_text("⏳ You can only broadcast once per 24h.")
        return
    text = " ".join(context.args)
    await update.message.reply_text("Broadcasting… I'll report back when done.")
    sent, failed = await premium.run_broadcast(
        context, chat_id, update.effective_user.id, text
    )
    await update.message.reply_text(f"📣 Delivered: {sent} | Failed: {failed}")


# ---------------- Scheduled messages ----------------

@group_only
@admin_only
async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) < 3:
        await update.message.reply_text(
            "Usage: /schedule YYYY-MM-DD HH:MM <message>  (UTC)"
        )
        return
    try:
        when = datetime.fromisoformat(f"{context.args[0]}T{context.args[1]}")
    except ValueError:
        await update.message.reply_text("Bad date/time. Use YYYY-MM-DD HH:MM (UTC).")
        return
    if when <= datetime.utcnow():
        await update.message.reply_text("That time is in the past.")
        return
    text = " ".join(context.args[2:])
    mid = await db.add_scheduled(
        update.effective_chat.id, update.effective_user.id, text, when
    )
    await update.message.reply_text(f"📅 Scheduled (id {mid}) for {when.isoformat()} UTC.")


@group_only
@admin_only
async def cmd_schedules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    items = await db.pending_scheduled(update.effective_chat.id)
    if not items:
        await update.message.reply_text("No pending scheduled messages.")
        return
    lines = [
        f"#{i['message_id']} — {i['scheduled_time']}\n  {i['message_text'][:80]}"
        for i in items
    ]
    await update.message.reply_text("Pending:\n\n" + "\n\n".join(lines))


@group_only
@admin_only
async def cmd_cancelschedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /cancelschedule <id>")
        return
    try:
        mid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID must be a number.")
        return
    ok = await db.cancel_scheduled(mid, update.effective_chat.id)
    await update.message.reply_text("✅ Cancelled." if ok else "Not found.")


# ---------------- Forwards / whitelisting ----------------

@group_only
@admin_only
async def cmd_blockforwards(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    if arg not in ("on", "off"):
        await update.message.reply_text("Usage: /blockforwards on|off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, forwards_blocked=(1 if arg == "on" else 0))
    await update.message.reply_text(f"Forward blocking: {arg}.")


@group_only
@admin_only
async def cmd_whitelistchannel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /whitelistchannel <channel_id>")
        return
    try:
        cid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("channel_id must be an integer.")
        return
    group = await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    wl = db.json_load(group.get("whitelisted_channels"), [])
    if cid not in wl:
        wl.append(cid)
    await db.update_group(update.effective_chat.id, whitelisted_channels=db.json_dump(wl))
    await update.message.reply_text(f"Whitelisted channel {cid}.")


# ---------------- VIP ----------------

@group_only
@admin_only
async def cmd_vip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update)
    if not target:
        await update.message.reply_text("Reply to the user with /vip.")
        return
    await db.ensure_member(target, update.effective_chat.id)
    await db.update_member(target, update.effective_chat.id, is_vip=1)
    await update.message.reply_text(f"👑 User `{target}` is now VIP.", parse_mode="Markdown")


@group_only
@admin_only
async def cmd_unvip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update)
    if not target:
        await update.message.reply_text("Reply to the user with /unvip.")
        return
    await db.update_member(target, update.effective_chat.id, is_vip=0)
    await update.message.reply_text(f"User `{target}` VIP removed.", parse_mode="Markdown")


# ---------------- Night mode ----------------

@group_only
@admin_only
async def cmd_nightmode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /nightmode HH:MM HH:MM  (24h start end, UTC) — or `/nightmode off`"
        )
        return
    if context.args[0] == "off":
        await db.update_group(
            update.effective_chat.id,
            night_mode_start=None, night_mode_end=None, night_mode_active=0,
        )
        await update.message.reply_text("Night mode disabled.")
        return
    start, end = context.args[0], context.args[1]
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(
        update.effective_chat.id,
        night_mode_start=start, night_mode_end=end,
    )
    await update.message.reply_text(f"🌙 Night mode set: {start} – {end} UTC.")


# ---------------- Verification levels ----------------

@group_only
@admin_only
async def cmd_setaccountage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /setaccountage <days>")
        return
    try:
        days = int(context.args[0])
    except ValueError:
        await update.message.reply_text("days must be a number.")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, min_account_age_days=days)
    await update.message.reply_text(f"Minimum account age set to {days} days.")


@group_only
@admin_only
async def cmd_requirephone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    if arg not in ("on", "off"):
        await update.message.reply_text("Usage: /requirephone on|off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, require_phone=(1 if arg == "on" else 0))
    await update.message.reply_text(f"Phone verification requirement: {arg}.")


# ---------------- Reputation ----------------

@group_only
async def cmd_rep(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = _target_from_message(update)
    if not target:
        await update.message.reply_text("Reply to a user with /rep to give +1.")
        return
    if target == update.effective_user.id:
        await update.message.reply_text("You can't give rep to yourself.")
        return
    result = await premium.give_rep(
        context, update.effective_user.id, target, update.effective_chat.id
    )
    await update.message.reply_text(result)


@group_only
@admin_only
async def cmd_repthreshold(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /repthreshold <number>")
        return
    try:
        n = int(context.args[0])
    except ValueError:
        await update.message.reply_text("number required")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, rep_threshold=n)
    await update.message.reply_text(f"Rep threshold for auto-VIP set to {n}.")


@group_only
async def cmd_repleaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    top = await db.top_reputation(update.effective_chat.id, 10)
    if not top:
        await update.message.reply_text("No reputation data yet.")
        return
    lines = ["🏆 *Reputation leaderboard*", ""]
    for i, m in enumerate(top, 1):
        lines.append(f"{i}. `{m['user_id']}` — {m['reputation']} rep")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


# ---------------- Lockdown ----------------

@group_only
@admin_only
async def cmd_unlock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await db.update_group(update.effective_chat.id, lockdown_active=0)
    try:
        await context.bot.set_chat_permissions(
            update.effective_chat.id,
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
    await update.message.reply_text("🔓 Lockdown lifted.")
