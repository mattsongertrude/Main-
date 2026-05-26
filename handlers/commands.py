"""Varek — admin & member commands.

Every command checks tier permissions via the `requires` decorator and is
admin-gated where appropriate. Localisation is applied through `i18n.t`.
"""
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
from config import (
    SETTINGS,
    TIERS,
    FEATURE_TIERS,
    SUPPORTED_LANGUAGES,
    tier_meets,
)
from i18n import t
from handlers import premium, referrals
from handlers.ui import main_menu_keyboard, settings_menu_keyboard


# ---------------- decorators ----------------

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
            group = await db.get_group(chat.id)
            lang = (group or {}).get("language", "en")
            await update.effective_message.reply_text(t("admin_only", lang=lang))
            return
        return await func(update, context)
    return wrapper


def group_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat = update.effective_chat
        msg = update.effective_message
        if not chat or not msg:
            return
        if chat.type == "private":
            await msg.reply_text(t("group_only"))
            return
        return await func(update, context)
    return wrapper


def requires(feature: str):
    """Gate command to a feature's minimum tier."""
    def deco(func):
        @wraps(func)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
            chat = update.effective_chat
            msg = update.effective_message
            if not chat or not msg:
                return
            required = FEATURE_TIERS.get(feature, "free")
            if required == "free":
                return await func(update, context)
            await db.ensure_group(chat.id, (update.effective_user.id if update.effective_user else chat.id))
            current = await db.current_tier(chat.id)
            group = await db.get_group(chat.id)
            lang = (group or {}).get("language", "en")
            if not tier_meets(current, required):
                if feature in ("fun", "trivia", "polls", "wordofday", "giveaway", "daily", "weekly_mvp"):
                    await msg.reply_text(t("feature_locked_fun", lang=lang))
                else:
                    await msg.reply_text(
                        t("feature_locked", lang=lang,
                          required_tier=required, current_tier=current)
                    )
                return
            return await func(update, context)
        return wrapper
    return deco


def owner_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        msg = update.effective_message
        if not user or not msg:
            return
        if not SETTINGS.owner_id or user.id != SETTINGS.owner_id:
            await msg.reply_text(t("promo_owner_only"))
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
    if not msg.text:
        return None
    parts = msg.text.split()[1:]
    for p in parts:
        if p.startswith("@"):
            continue
        try:
            return int(p)
        except ValueError:
            continue
    return None


async def _lang(chat_id: int) -> str:
    g = await db.get_group(chat_id)
    return (g or {}).get("language", "en")


# ---------------- /start, /help ----------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    chat = update.effective_chat
    if not user or not msg or not chat:
        return
    args = context.args or []
    if args:
        arg = args[0]
        if arg.upper().startswith("REF"):
            code = arg[3:]
            group = await db.group_by_referral_code(code)
            if group:
                await referrals.register_pending_signup(group["owner_id"], user.id)

    lang = SETTINGS.default_language
    if chat.type != "private":
        g = await db.get_group(chat.id)
        if g:
            lang = g.get("language", lang)

    body = t("start_welcome", lang=lang, support_handle=SETTINGS.support_handle)
    kb = main_menu_keyboard(lang)
    try:
        await msg.reply_text(body, reply_markup=kb, parse_mode=None,
                              disable_web_page_preview=True)
    except TelegramError:
        await msg.reply_text(body)


# ---------------- /setup ----------------

@group_only
@admin_only
async def cmd_setup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    await db.ensure_group(chat.id, user.id)
    await referrals.attach_pending_referral_to_group(user.id, chat.id)
    days = await db.days_left_on_tier(chat.id)
    lang = await _lang(chat.id)
    await msg.reply_text(t("setup_done", lang=lang, days=days))


@group_only
@admin_only
async def cmd_setlog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    lang = await _lang(update.effective_chat.id)
    if not msg.reply_to_message or not msg.reply_to_message.forward_from_chat:
        await msg.reply_text(t("setlog_usage", lang=lang))
        return
    chan = msg.reply_to_message.forward_from_chat
    await db.update_group(update.effective_chat.id, log_channel_id=chan.id)
    await msg.reply_text(t("setlog_done", lang=lang, title=chan.title or chan.id))


# ---------------- /setlang ----------------

@group_only
@admin_only
async def cmd_setlang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not context.args:
        await msg.reply_text(
            "Usage: /setlang <code>\nSupported: " + ", ".join(SUPPORTED_LANGUAGES)
        )
        return
    code = context.args[0].lower()
    lang = await _lang(update.effective_chat.id)
    if code not in SUPPORTED_LANGUAGES:
        await msg.reply_text(t("language_unknown", lang=lang,
                                codes=", ".join(SUPPORTED_LANGUAGES)))
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, language=code)
    await msg.reply_text(t("language_set", lang=code, language=code))


# ---------------- /cas ----------------

@group_only
@admin_only
async def cmd_cas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    lang = await _lang(update.effective_chat.id)
    if arg not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /cas on|off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, cas_enabled=1 if arg == "on" else 0)
    await update.effective_message.reply_text(
        t("cas_on" if arg == "on" else "cas_off", lang=lang)
    )


# ---------------- /referral & /sharebot ----------------

async def cmd_referral(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    me = await context.bot.get_me()
    text = await referrals.referral_dashboard_text(user.id, me.username)
    await msg.reply_text(text, disable_web_page_preview=True)


async def cmd_sharebot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg:
        return
    lang = await _lang(chat.id)
    me = await context.bot.get_me()
    text = t("share_bot_message", lang=lang, bot_username=me.username)
    try:
        await context.bot.send_message(chat.id, text, disable_web_page_preview=True)
    except TelegramError:
        pass
    await msg.reply_text(t("share_done", lang=lang))


# ---------------- Banned words ----------------

@group_only
@admin_only
async def cmd_addword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await msg.reply_text(t("addword_usage", lang=lang))
        return
    word = " ".join(context.args).strip().lower()
    group = await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    words = db.json_load(group.get("banned_words"), [])
    if word not in words:
        words.append(word)
    await db.update_group(update.effective_chat.id, banned_words=db.json_dump(words))
    await msg.reply_text(t("addword_done", lang=lang, word=word), parse_mode="Markdown")


@group_only
@admin_only
async def cmd_removeword(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await msg.reply_text(t("addword_usage", lang=lang))
        return
    word = " ".join(context.args).strip().lower()
    group = await db.get_group(update.effective_chat.id)
    words = db.json_load(group.get("banned_words") if group else None, [])
    if word in words:
        words.remove(word)
        await db.update_group(update.effective_chat.id, banned_words=db.json_dump(words))
        await msg.reply_text(t("removeword_done", lang=lang, word=word), parse_mode="Markdown")
    else:
        await msg.reply_text(t("removeword_missing", lang=lang))


# ---------------- Warnings / score ----------------

@group_only
@admin_only
async def cmd_warnings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    target = _target_from_message(update)
    if not target:
        await update.effective_message.reply_text(t("warnings_reply_needed", lang=lang))
        return
    member = await db.ensure_member(target, update.effective_chat.id)
    await update.effective_message.reply_text(
        t("warnings_status", lang=lang, user_id=target, count=member["warning_count"]),
        parse_mode="Markdown",
    )


@group_only
@admin_only
async def cmd_resetwarnings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    target = _target_from_message(update)
    if not target:
        await update.effective_message.reply_text(t("warnings_reply_needed", lang=lang))
        return
    await db.update_member(target, update.effective_chat.id, warning_count=0)
    await update.effective_message.reply_text(
        t("warnings_reset", lang=lang, user_id=target), parse_mode="Markdown"
    )


@group_only
async def cmd_score(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from handlers.fun import render_badges
    target = _target_from_message(update) or update.effective_user.id
    lang = await _lang(update.effective_chat.id)
    member = await db.ensure_member(target, update.effective_chat.id)
    try:
        user_obj = await context.bot.get_chat_member(update.effective_chat.id, target)
        name = user_obj.user.full_name
    except TelegramError:
        name = str(target)
    badges = render_badges(member.get("badges"))
    await update.effective_message.reply_text(
        t(
            "score_status", lang=lang, name=name,
            score=member["score"], reputation=member["reputation"],
            warnings=member["warning_count"], badges=badges,
        )
    )


# ---------------- /stats ----------------

@group_only
@admin_only
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    lang = await _lang(chat.id)
    try:
        member_total = await context.bot.get_chat_member_count(chat.id)
    except TelegramError:
        member_total = 0
    since = datetime.utcnow() - timedelta(days=7)
    logs = await db.recent_logs(chat.id, since)
    bans = sum(1 for l in logs if l["action_type"] == "ban")
    warns = sum(1 for l in logs if l["action_type"] == "warn")
    spam = sum(1 for l in logs if l["action_type"] in ("warn", "forward_block"))
    cas = sum(1 for l in logs if l.get("was_cas_ban"))
    await update.effective_message.reply_text(
        t("stats_summary", lang=lang, members=member_total, bans=bans,
          warns=warns, spam=spam, cas=cas)
    )


# ---------------- Audit (Starter+) ----------------

@group_only
@admin_only
@requires("audit_mode")
async def cmd_audit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    lang = await _lang(update.effective_chat.id)
    if arg not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /audit on|off")
        return
    await db.update_group(update.effective_chat.id, audit_mode=1 if arg == "on" else 0)
    await update.effective_message.reply_text(
        t("audit_on" if arg == "on" else "audit_off", lang=lang)
    )


# ---------------- Welcome & rules (Starter+) ----------------

@group_only
@admin_only
@requires("welcome")
async def cmd_setwelcome(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    lang = await _lang(update.effective_chat.id)
    if not text:
        await update.effective_message.reply_text(
            "Usage: /setwelcome <message>\nVariables: {name}, {group}, {members}"
        )
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, welcome_message=text)
    await update.effective_message.reply_text(t("setwelcome_done", lang=lang))


@group_only
@admin_only
@requires("welcome")
async def cmd_setwelcome_autodelete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    if arg not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /setwelcome_autodelete on|off")
        return
    await db.update_group(update.effective_chat.id, auto_delete_welcome=1 if arg == "on" else 0)
    await update.effective_message.reply_text(f"Welcome auto-delete: {arg}.")


@group_only
@admin_only
@requires("rules_dm")
async def cmd_setrules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    lang = await _lang(update.effective_chat.id)
    if not text:
        await update.effective_message.reply_text("Usage: /setrules <text>")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, rules_message=text)
    await update.effective_message.reply_text(t("setrules_done", lang=lang))


# ---------------- Night mode ----------------

@group_only
@admin_only
@requires("night_mode")
async def cmd_nightmode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text(
            "Usage: /nightmode HH:MM HH:MM (UTC) — or /nightmode off"
        )
        return
    if context.args[0].lower() == "off":
        await db.update_group(
            update.effective_chat.id,
            night_mode_start=None, night_mode_end=None, night_mode_active=0,
        )
        await update.effective_message.reply_text(t("nightmode_off", lang=lang))
        return
    if len(context.args) < 2:
        await update.effective_message.reply_text(
            "Usage: /nightmode HH:MM HH:MM (UTC)"
        )
        return
    start, end = context.args[0], context.args[1]
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(
        update.effective_chat.id,
        night_mode_start=start, night_mode_end=end,
    )
    await update.effective_message.reply_text(
        t("nightmode_set", lang=lang, start=start, end=end)
    )


# ---------------- Forwards / whitelisting ----------------

@group_only
@admin_only
@requires("block_forwards")
async def cmd_blockforwards(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    lang = await _lang(update.effective_chat.id)
    if arg not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /blockforwards on|off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, forwards_blocked=1 if arg == "on" else 0)
    await update.effective_message.reply_text(t("blockforwards_set", lang=lang, state=arg))


@group_only
@admin_only
@requires("block_forwards")
async def cmd_whitelistchannel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text("Usage: /whitelistchannel <channel_id>")
        return
    try:
        cid = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("channel_id must be an integer.")
        return
    group = await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    wl = db.json_load(group.get("whitelisted_channels"), [])
    if cid not in wl:
        wl.append(cid)
    await db.update_group(update.effective_chat.id, whitelisted_channels=db.json_dump(wl))
    await update.effective_message.reply_text(t("whitelistchannel_done", lang=lang, id=cid))


# ---------------- Verification ----------------

@group_only
@admin_only
@requires("verification")
async def cmd_setaccountage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text("Usage: /setaccountage <days>")
        return
    try:
        days = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("days must be a number.")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, min_account_age_days=days)
    await update.effective_message.reply_text(t("setaccountage_set", lang=lang, days=days))


@group_only
@admin_only
@requires("verification")
async def cmd_requirephone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args or ["on"])[0].lower()
    lang = await _lang(update.effective_chat.id)
    if arg not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /requirephone on|off")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, require_phone=1 if arg == "on" else 0)
    await update.effective_message.reply_text(t("requirephone_set", lang=lang, state=arg))


# ---------------- VIP (Starter+) ----------------

@group_only
@admin_only
@requires("vip")
async def cmd_vip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    target = _target_from_message(update)
    if not target:
        await update.effective_message.reply_text(t("warnings_reply_needed", lang=lang))
        return
    await db.ensure_member(target, update.effective_chat.id)
    await db.update_member(target, update.effective_chat.id, is_vip=1)
    await update.effective_message.reply_text(
        t("vip_set", lang=lang, user_id=target), parse_mode="Markdown"
    )


@group_only
@admin_only
@requires("vip")
async def cmd_unvip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    target = _target_from_message(update)
    if not target:
        await update.effective_message.reply_text(t("warnings_reply_needed", lang=lang))
        return
    await db.update_member(target, update.effective_chat.id, is_vip=0)
    await update.effective_message.reply_text(
        t("vip_removed", lang=lang, user_id=target), parse_mode="Markdown"
    )


# ---------------- Auto-purge (Pro) ----------------

@group_only
@admin_only
@requires("autopurge")
async def cmd_autopurge(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text(t("autopurge_usage", lang=lang))
        return
    arg = context.args[0].lower()
    if arg == "off":
        await db.update_group(update.effective_chat.id, autopurge_duration=None)
        await update.effective_message.reply_text(t("autopurge_off", lang=lang))
        return
    if arg not in ("1h", "24h", "7d"):
        await update.effective_message.reply_text(t("autopurge_usage", lang=lang))
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, autopurge_duration=arg)
    await update.effective_message.reply_text(t("autopurge_set", lang=lang, duration=arg))


# ---------------- Broadcast (Pro) ----------------

@group_only
@admin_only
@requires("broadcast")
async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    lang = await _lang(chat_id)
    if not context.args:
        await update.effective_message.reply_text("Usage: /broadcast <message>")
        return
    if not await premium.can_broadcast(chat_id):
        await update.effective_message.reply_text(t("broadcast_cooldown", lang=lang))
        return
    text = " ".join(context.args)
    await update.effective_message.reply_text("📡 Broadcasting — Varek will report when complete.")
    sent, failed = await premium.run_broadcast(
        context, chat_id, update.effective_user.id, text
    )
    await update.effective_message.reply_text(
        t("broadcast_done", lang=lang, sent=sent, failed=failed)
    )


# ---------------- Scheduled (Pro) ----------------

@group_only
@admin_only
@requires("scheduler")
async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if len(context.args) < 3:
        await update.effective_message.reply_text(t("schedule_usage", lang=lang))
        return
    try:
        when = datetime.fromisoformat(f"{context.args[0]}T{context.args[1]}")
    except ValueError:
        await update.effective_message.reply_text(t("scheduled_bad", lang=lang))
        return
    if when <= datetime.utcnow():
        await update.effective_message.reply_text(t("scheduled_past", lang=lang))
        return
    text = " ".join(context.args[2:])
    mid = await db.add_scheduled(
        update.effective_chat.id, update.effective_user.id, text, when
    )
    await update.effective_message.reply_text(
        t("scheduled_ok", lang=lang, id=mid, when=when.isoformat())
    )


@group_only
@admin_only
@requires("scheduler")
async def cmd_schedules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    items = await db.pending_scheduled(update.effective_chat.id)
    if not items:
        await update.effective_message.reply_text(t("scheduled_none", lang=lang))
        return
    lines = [
        f"#{i['message_id']} — {i['scheduled_time']}\n  {i['message_text'][:80]}"
        for i in items
    ]
    await update.effective_message.reply_text("📅 Pending:\n\n" + "\n\n".join(lines))


@group_only
@admin_only
@requires("scheduler")
async def cmd_cancelschedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text("Usage: /cancelschedule <id>")
        return
    try:
        mid = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("ID must be a number.")
        return
    ok = await db.cancel_scheduled(mid, update.effective_chat.id)
    await update.effective_message.reply_text(
        t("scheduled_canceled" if ok else "scheduled_not_found", lang=lang)
    )


# ---------------- Reputation (Pro) ----------------

@group_only
@requires("reputation")
async def cmd_rep(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    target = _target_from_message(update)
    if not target:
        await update.effective_message.reply_text(t("rep_target_needed", lang=lang))
        return
    if target == update.effective_user.id:
        await update.effective_message.reply_text(t("rep_self", lang=lang))
        return
    result = await premium.give_rep(
        context, update.effective_user.id, target, update.effective_chat.id
    )
    await update.effective_message.reply_text(result)


@group_only
@admin_only
@requires("reputation")
async def cmd_repthreshold(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    if not context.args:
        await update.effective_message.reply_text("Usage: /repthreshold <n>")
        return
    try:
        n = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("n must be a number.")
        return
    await db.ensure_group(update.effective_chat.id, update.effective_user.id)
    await db.update_group(update.effective_chat.id, rep_threshold=n)
    await update.effective_message.reply_text(t("rep_threshold_set", lang=lang, n=n))


@group_only
@requires("reputation")
async def cmd_repleaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
    top = await db.top_reputation(update.effective_chat.id, 10)
    if not top:
        await update.effective_message.reply_text(t("leaderboard_empty", lang=lang))
        return
    lines = [t("leaderboard_title", lang=lang), ""]
    for i, m in enumerate(top, 1):
        lines.append(f"{i}. `{m['user_id']}` — {m['reputation']} rep")
    await update.effective_message.reply_text("\n".join(lines), parse_mode="Markdown")


# ---------------- Lockdown (Pro) ----------------

@group_only
@admin_only
@requires("admin_alerts")
async def cmd_unlock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lang = await _lang(update.effective_chat.id)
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
    await update.effective_message.reply_text(t("lockdown_lifted", lang=lang))


# ---------------- Promo codes ----------------

async def cmd_redeem(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.effective_message
    chat = update.effective_chat
    if not user or not msg or not chat:
        return
    lang = await _lang(chat.id) if chat.type != "private" else "en"
    if not context.args:
        await msg.reply_text(t("redeem_usage", lang=lang))
        return
    code = context.args[0].strip().upper()
    group_id = chat.id if chat.type != "private" else user.id

    promo = await db.get_promo(code)
    if not promo:
        await msg.reply_text(t("promo_invalid", lang=lang))
        return
    ok = await db.consume_promo(code, group_id, user.id)
    if not ok:
        await msg.reply_text(t("promo_invalid", lang=lang))
        return

    details = []
    if promo.get("free_lifetime"):
        await db.update_group(group_id, tier="lifetime", tier_expiry=None)
        details.append("Lifetime Pro unlocked.")
    if promo.get("trial_extension_days"):
        days = promo["trial_extension_days"]
        group = await db.get_group(group_id)
        current_expiry = group.get("tier_expiry") if group else None
        try:
            base = datetime.fromisoformat(current_expiry) if current_expiry else datetime.utcnow()
        except (ValueError, TypeError):
            base = datetime.utcnow()
        new_expiry = max(base, datetime.utcnow()) + timedelta(days=days)
        await db.update_group(group_id, tier_expiry=new_expiry.isoformat())
        details.append(f"+{days} day(s) trial extension.")
    if promo.get("discount_percent"):
        details.append(f"{promo['discount_percent']}% discount on next upgrade.")
    if not details:
        details.append("Code accepted.")
    await msg.reply_text(t("promo_redeemed", lang=lang, details=" ".join(details)))


@owner_only
async def cmd_gencode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if len(context.args) < 3:
        await msg.reply_text(
            "Usage: /gencode <discount%|lifetime> <uses> <YYYY-MM-DD>"
        )
        return
    discount_arg, uses_arg, expiry_arg = context.args[:3]
    import secrets
    code = secrets.token_urlsafe(6).upper()
    try:
        uses = int(uses_arg)
    except ValueError:
        await msg.reply_text("uses must be a number.")
        return
    try:
        datetime.fromisoformat(expiry_arg)
    except ValueError:
        await msg.reply_text("expiry must be YYYY-MM-DD.")
        return
    free_lifetime = discount_arg.lower() == "lifetime"
    discount = 0
    if not free_lifetime:
        try:
            discount = int(discount_arg.rstrip("%"))
        except ValueError:
            await msg.reply_text("discount must be a percentage or 'lifetime'.")
            return
    await db.create_promo(
        code, discount, uses, expiry_arg,
        free_lifetime=free_lifetime,
        trial_extension_days=0,
    )
    await msg.reply_text(
        f"🔑 Generated promo code: `{code}`\n"
        f"Discount: {'Lifetime' if free_lifetime else str(discount) + '%'}\n"
        f"Uses: {uses}\n"
        f"Expiry: {expiry_arg}",
        parse_mode="Markdown",
    )


# ---------------- Menu callbacks ----------------

async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    _, action = query.data.split(":", 1)
    chat = query.message.chat
    user = query.from_user
    lang = await _lang(chat.id if chat.type != "private" else user.id)

    if action == "home":
        try:
            await query.edit_message_text(
                t("start_welcome", lang=lang, support_handle=SETTINGS.support_handle),
                reply_markup=main_menu_keyboard(lang),
            )
        except TelegramError:
            pass
        return
    if action == "settings":
        try:
            await query.edit_message_text(
                "⚙️ Settings — pick a control to configure:",
                reply_markup=settings_menu_keyboard(lang),
            )
        except TelegramError:
            pass
        return
    if action == "stats":
        await cmd_stats(update, context)
        return
    if action == "analytics":
        from handlers.analytics import build_report
        try:
            report = await build_report(chat.id)
        except Exception:
            report = "📊 Analytics unavailable."
        try:
            await query.message.reply_text(report, parse_mode="Markdown")
        except TelegramError:
            pass
        return
    if action == "broadcast":
        await query.message.reply_text(
            "Use /broadcast <message> in your group to DM every member."
        )
        return
    if action == "upgrade":
        from handlers.payments import cmd_upgrade
        await cmd_upgrade(update, context)
        return
    if action == "myplan":
        from handlers.payments import cmd_myplan
        await cmd_myplan(update, context)
        return
    if action == "commands":
        await query.message.reply_text(t("commands_list", lang=lang))
        return
    if action == "redeem":
        await query.message.reply_text(t("redeem_usage", lang=lang))
        return
    if action == "leaderboard":
        await cmd_repleaderboard(update, context)
        return
    if action == "referral":
        await cmd_referral(update, context)
        return
    if action == "federation":
        from handlers.federation import fedinfo_command
        await fedinfo_command(update, context)
        return


async def settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    _, action = query.data.split(":", 1)
    chat = query.message.chat
    if action == "language":
        from handlers.ui import language_picker_keyboard
        try:
            await query.edit_message_text(
                "🌐 Choose Varek's language for this group:",
                reply_markup=language_picker_keyboard(),
            )
        except TelegramError:
            pass
    elif action == "nightmode":
        await query.message.reply_text("Use /nightmode HH:MM HH:MM (UTC) or /nightmode off.")
    elif action == "autopurge":
        await query.message.reply_text("Use /autopurge 1h | 24h | 7d | off.")
    elif action == "verification":
        await query.message.reply_text(
            "Use /setaccountage <days> and /requirephone on|off."
        )
    elif action == "forwards":
        await query.message.reply_text(
            "Use /blockforwards on|off and /whitelistchannel <id>."
        )
    elif action == "audit":
        await query.message.reply_text("Use /audit on|off and /auditreport.")


async def language_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    _, code = query.data.split(":", 1)
    if code not in SUPPORTED_LANGUAGES:
        return
    chat = query.message.chat
    if chat.type == "private":
        return
    await db.ensure_group(chat.id, query.from_user.id)
    await db.update_group(chat.id, language=code)
    try:
        await query.edit_message_text(t("language_set", lang=code, language=code))
    except TelegramError:
        pass
