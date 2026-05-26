"""Varek — fun features (Pro tier only).

Daily rewards, badges, trivia, polls, word-of-the-day, giveaways,
8-ball, vibe check, and weekly MVP — all gated to Pro+ via /upgrade.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import ContextTypes

import database as db
from config import (
    DAILY_REP_COOLDOWN_HOURS,
    TRIVIA_COOLDOWN_MINUTES,
    GIVEAWAY_MIN_AGE_HOURS,
)
from i18n import t


# ---------------- Data loaders ----------------

_TRIVIA_PATH = Path(__file__).resolve().parent.parent / "data" / "trivia.json"
_TRIVIA: list[dict] = []


def _load_trivia() -> list[dict]:
    global _TRIVIA
    if _TRIVIA:
        return _TRIVIA
    try:
        with open(_TRIVIA_PATH, "r", encoding="utf-8") as f:
            _TRIVIA = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        _TRIVIA = []
    return _TRIVIA


WORD_OF_THE_DAY = [
    ("Quintessential", "Representing the most perfect or typical example.",
     "Her speech was the quintessential blend of wit and wisdom."),
    ("Ephemeral", "Lasting for a very short time.",
     "The beauty of cherry blossoms is ephemeral."),
    ("Serendipity", "The occurrence of pleasant or beneficial events by chance.",
     "Meeting my best friend was pure serendipity."),
    ("Ubiquitous", "Present, appearing, or found everywhere.",
     "Smartphones are ubiquitous in modern life."),
    ("Eloquent", "Fluent or persuasive in speaking or writing.",
     "Her eloquent argument convinced the entire jury."),
    ("Pragmatic", "Dealing with things sensibly and realistically.",
     "We need a pragmatic approach to solving this issue."),
    ("Resilient", "Able to recover quickly from difficulties.",
     "Children are surprisingly resilient."),
    ("Tenacious", "Tending to keep a firm hold; persistent.",
     "Her tenacious effort paid off."),
    ("Effervescent", "Vivacious and enthusiastic.",
     "He has an effervescent personality."),
    ("Mellifluous", "Sweet or musical; pleasant to hear.",
     "She had a mellifluous singing voice."),
    ("Inscrutable", "Impossible to understand or interpret.",
     "His inscrutable expression revealed nothing."),
    ("Sycophant", "A person who acts obsequiously toward someone important.",
     "The king was surrounded by sycophants."),
    ("Magnanimous", "Generous or forgiving, especially toward a rival.",
     "She was magnanimous in victory."),
    ("Pernicious", "Having a harmful effect, often subtle.",
     "The pernicious effects of misinformation spread quickly."),
    ("Sanguine", "Optimistic or positive, especially in difficult situations.",
     "He remained sanguine despite the setbacks."),
    ("Petrichor", "The earthy scent produced when rain falls on dry soil.",
     "I love the petrichor after a summer storm."),
    ("Halcyon", "Denoting a period of time in the past that was idyllically happy.",
     "She fondly remembered the halcyon days of her youth."),
    ("Sonder", "The realization that each random passerby has a life as vivid as your own.",
     "Walking through the airport, sonder hit her."),
    ("Mellifluous", "Pleasingly smooth and musical to hear.",
     "His mellifluous voice put listeners at ease."),
    ("Quotidian", "Of or occurring every day; daily.",
     "He found beauty in quotidian moments."),
]


EIGHT_BALL_RESPONSES = [
    "It is certain.", "It is decidedly so.", "Without a doubt.",
    "Yes — definitely.", "You may rely on it.", "As I see it, yes.",
    "Most likely.", "Outlook good.", "Yes.", "Signs point to yes.",
    "Reply hazy, try again.", "Ask again later.", "Better not tell you now.",
    "Cannot predict now.", "Concentrate and ask again.",
    "Don't count on it.", "My reply is no.", "My sources say no.",
    "Outlook not so good.", "Very doubtful.",
]


VIBES = [
    "🌊 Calm sea, steady ship",
    "🔥 High energy — let it cook",
    "🌙 Reflective, low-key vibes",
    "⚡ Lightning in a bottle",
    "🌿 Grounded and centered",
    "🎯 Locked in, laser focused",
    "🌈 Whimsy and curiosity",
    "🛡️ Iron-clad confidence",
    "💫 Cosmic main-character energy",
    "🍂 Gentle nostalgia",
    "🚀 Launching forward",
    "🌅 Hopeful new dawn",
    "🎨 Creative flow state",
    "🌪️ Chaotic but productive",
    "💎 Crystal clear thinking",
]


# ---------------- Badges ----------------

BADGE_DEFS = {
    "newcomer": "🌱 Newcomer",
    "chatterbox": "💬 Chatterbox",
    "legend": "🏆 Legend",
    "trusted": "⭐ Trusted",
    "onfire": "🔥 On Fire",
    "guardian": "🛡️ Guardian",
    "og": "👑 OG",
}


async def maybe_award_badges(context: ContextTypes.DEFAULT_TYPE,
                              group_id: int, user_id: int) -> list[str]:
    """Check current state and award any unlocked badges."""
    awarded: list[str] = []
    member = await db.get_member(user_id, group_id)
    if not member:
        return awarded

    # newcomer — awarded immediately on first ensure
    if await db.add_badge(user_id, group_id, "newcomer"):
        awarded.append("newcomer")
    # chatterbox — 500+ messages
    if member["message_count"] >= 500 and await db.add_badge(user_id, group_id, "chatterbox"):
        awarded.append("chatterbox")
    # trusted — 50+ rep
    if member["reputation"] >= 50 and await db.add_badge(user_id, group_id, "trusted"):
        awarded.append("trusted")
    # on fire — 7-day daily streak
    if member["daily_streak"] >= 7 and await db.add_badge(user_id, group_id, "onfire"):
        awarded.append("onfire")
    # guardian — zero warnings ever, after >=100 messages
    if (member["warning_count"] == 0 and member["message_count"] >= 100
            and await db.add_badge(user_id, group_id, "guardian")):
        awarded.append("guardian")
    # OG — joined 30+ days ago
    try:
        joined = datetime.fromisoformat(member["join_date"])
        if datetime.utcnow() - joined >= timedelta(days=30):
            if await db.add_badge(user_id, group_id, "og"):
                awarded.append("og")
    except (ValueError, TypeError):
        pass

    for badge in awarded:
        try:
            await context.bot.send_message(
                group_id,
                f"🎖️ Badge unlocked: {BADGE_DEFS.get(badge, badge)} → user {user_id}",
            )
        except TelegramError:
            pass
    return awarded


def render_badges(badges_json: str | list | None) -> str:
    badges = db.json_load(badges_json, [])
    if not badges:
        return "(none)"
    return " ".join(BADGE_DEFS.get(b, b) for b in badges)


# ---------------- Daily reward ----------------

async def daily_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or chat.type == "private" or not user or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    member = await db.ensure_member(user.id, chat.id)
    last_claim = member.get("last_daily_claim")
    now = datetime.utcnow()
    if last_claim:
        try:
            last_dt = datetime.fromisoformat(last_claim)
            if now - last_dt < timedelta(hours=DAILY_REP_COOLDOWN_HOURS):
                remaining = timedelta(hours=DAILY_REP_COOLDOWN_HOURS) - (now - last_dt)
                hours = max(1, int(remaining.total_seconds() // 3600))
                await msg.reply_text(t("daily_already", lang=lang, hours=hours))
                return
            # broken streak if more than 48h gap
            if now - last_dt > timedelta(hours=48):
                streak = 0
            else:
                streak = member.get("daily_streak", 0)
        except ValueError:
            streak = 0
    else:
        streak = 0

    amount = random.randint(1, 10)
    new_streak = streak + 1
    bonus_message = None
    if new_streak == 7:
        amount += 25
        bonus_message = t("daily_streak_bonus", lang=lang, total=member.get("reputation", 0) + amount)

    total = await db.increment_member(user.id, chat.id, "reputation", amount)
    await db.update_member(
        user.id, chat.id,
        last_daily_claim=now.isoformat(),
        daily_streak=new_streak if new_streak < 7 else 0,
    )

    await msg.reply_text(
        t("daily_claimed", lang=lang, amount=amount, streak=new_streak, total=total)
    )
    if bonus_message:
        await msg.reply_text(bonus_message)
    await maybe_award_badges(context, chat.id, user.id)


# ---------------- 8 Ball ----------------

async def eightball_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not context.args:
        await msg.reply_text(t("eightball_no_question", lang=lang))
        return
    response = random.choice(EIGHT_BALL_RESPONSES)
    await msg.reply_text(t("eightball_response", lang=lang, response=response))


# ---------------- Vibe ----------------

async def vibe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    vibe = random.choice(VIBES)
    await msg.reply_text(t("vibe_response", lang=lang, vibe=vibe))


# ---------------- Trivia ----------------

async def trivia_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")

    last_at = group.get("last_trivia_at") if group else None
    if last_at:
        try:
            last_dt = datetime.fromisoformat(last_at)
            if datetime.utcnow() - last_dt < timedelta(minutes=TRIVIA_COOLDOWN_MINUTES):
                remaining = timedelta(minutes=TRIVIA_COOLDOWN_MINUTES) - (datetime.utcnow() - last_dt)
                minutes = max(1, int(remaining.total_seconds() // 60))
                await msg.reply_text(t("trivia_cooldown", lang=lang, minutes=minutes))
                return
        except ValueError:
            pass

    existing = await db.get_trivia_state(chat.id)
    if existing and not existing.get("answered_by"):
        await msg.reply_text(t("trivia_already", lang=lang))
        return

    pool = _load_trivia()
    if not pool:
        await msg.reply_text("Trivia database is empty.")
        return
    q = random.choice(pool)
    options = [q["correct"]] + list(q["wrong"])
    random.shuffle(options)
    correct_index = options.index(q["correct"])
    buttons = [
        [InlineKeyboardButton(opt, callback_data=f"trivia:{i}")]
        for i, opt in enumerate(options)
    ]
    kb = InlineKeyboardMarkup(buttons)
    try:
        sent = await msg.reply_text(
            t("trivia_question", lang=lang, question=q["q"]),
            reply_markup=kb,
        )
    except TelegramError:
        return
    await db.set_trivia_state(chat.id, q["id"], correct_index, sent.message_id)
    await db.update_group(chat.id, last_trivia_at=datetime.utcnow().isoformat())


async def trivia_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    chat_id = query.message.chat.id
    user_id = query.from_user.id
    group = await db.get_group(chat_id)
    lang = (group or {}).get("language", "en")
    state = await db.get_trivia_state(chat_id)
    if not state:
        await query.answer("No active round.")
        return
    if state.get("answered_by"):
        await query.answer(t("trivia_taken", lang=lang))
        return
    _, idx_str = query.data.split(":", 1)
    try:
        picked = int(idx_str)
    except ValueError:
        await query.answer()
        return
    if picked == state["correct_index"]:
        await db.mark_trivia_answered(chat_id, user_id)
        new_rep = await db.increment_member(user_id, chat_id, "reputation", 5)
        await query.answer("✅", show_alert=False)
        try:
            await query.edit_message_text(
                t("trivia_correct", lang=lang, name=query.from_user.full_name)
                + f"\n(+5 rep — total {new_rep})"
            )
        except TelegramError:
            pass
        await db.clear_trivia(chat_id)
        await maybe_award_badges(context, chat_id, user_id)
    else:
        await query.answer(t("trivia_wrong", lang=lang), show_alert=True)


# ---------------- Polls ----------------

async def poll_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    raw = " ".join(context.args) if context.args else ""
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3:
        await msg.reply_text(t("poll_usage", lang=lang))
        return
    question = parts[0]
    options = parts[1:5]
    poll_id = await db.create_poll(chat.id, question, options)
    kb = _poll_keyboard(poll_id, options, {})
    sent = await msg.reply_text(
        f"📊 {question}\n\n" + _render_poll_results(options, {}),
        reply_markup=kb,
    )
    await db.set_poll_message(poll_id, sent.message_id)


def _poll_keyboard(poll_id: int, options: list[str], votes: dict) -> InlineKeyboardMarkup:
    buttons = []
    for i, opt in enumerate(options):
        count = sum(1 for v in votes.values() if v == i)
        buttons.append([InlineKeyboardButton(f"{opt} ({count})", callback_data=f"poll:{poll_id}:{i}")])
    return InlineKeyboardMarkup(buttons)


def _render_poll_results(options: list[str], votes: dict) -> str:
    total = len(votes)
    lines = []
    for i, opt in enumerate(options):
        count = sum(1 for v in votes.values() if v == i)
        pct = (count / total * 100) if total else 0
        bar = "█" * int(pct / 10)
        lines.append(f"{opt}: {count} ({pct:.0f}%) {bar}")
    lines.append(f"\nTotal votes: {total}")
    return "\n".join(lines)


async def poll_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    parts = query.data.split(":")
    if len(parts) != 3:
        await query.answer()
        return
    _, poll_id_str, idx_str = parts
    try:
        poll_id = int(poll_id_str)
        idx = int(idx_str)
    except ValueError:
        await query.answer()
        return
    poll = await db.cast_poll_vote(poll_id, query.from_user.id, idx)
    if not poll:
        await query.answer("Poll closed.")
        return
    options = db.json_load(poll["options"], [])
    votes = db.json_load(poll.get("votes"), {})
    try:
        await query.edit_message_text(
            f"📊 {poll['question']}\n\n" + _render_poll_results(options, votes),
            reply_markup=_poll_keyboard(poll_id, options, votes),
        )
    except TelegramError:
        pass
    await query.answer("✅ Vote recorded.")


async def closepoll_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    poll = await db.active_poll_in_group(chat.id)
    if not poll:
        await msg.reply_text(t("poll_no_active", lang=lang))
        return
    await db.close_poll(poll["poll_id"])
    await msg.reply_text(t("poll_closed", lang=lang))


async def poll_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Periodic job to auto-close expired polls."""
    polls = await db.active_polls()
    now = datetime.utcnow()
    for poll in polls:
        try:
            end = datetime.fromisoformat(poll["end_time"])
        except (ValueError, TypeError):
            continue
        if end <= now:
            await db.close_poll(poll["poll_id"])
            try:
                await context.bot.send_message(
                    poll["group_id"],
                    f"📊 Poll closed: {poll['question']}",
                )
            except TelegramError:
                pass


# ---------------- Word of the Day ----------------

async def wordofday_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not context.args:
        await msg.reply_text("Usage: /wordofday HH:MM  (or /wordofday off)")
        return
    arg = context.args[0].strip().lower()
    if arg == "off":
        await db.update_group(chat.id, wordofday_enabled=0, wordofday_time=None)
        await msg.reply_text(t("wordofday_off", lang=lang))
        return
    try:
        hh, mm = map(int, arg.split(":"))
        assert 0 <= hh < 24 and 0 <= mm < 60
    except (ValueError, AssertionError):
        await msg.reply_text("Bad time. Use HH:MM (UTC).")
        return
    await db.update_group(chat.id, wordofday_enabled=1, wordofday_time=arg)
    await msg.reply_text(t("wordofday_on", lang=lang, time=arg))


async def wordofday_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Posts the word once per day at the configured time."""
    groups = await db.all_groups()
    now = datetime.utcnow()
    now_hm = now.strftime("%H:%M")
    today = now.date().isoformat()
    for g in groups:
        if not g.get("wordofday_enabled"):
            continue
        if g.get("wordofday_time") != now_hm:
            continue
        if g.get("wordofday_last_date") == today:
            continue
        word, definition, example = random.choice(WORD_OF_THE_DAY)
        text = f"📚 **Word of the Day**\n\n**{word}**\n_{definition}_\n\n💡 {example}"
        try:
            await context.bot.send_message(g["group_id"], text, parse_mode="Markdown")
        except TelegramError:
            pass
        await db.update_group(g["group_id"], wordofday_last_date=today)


# ---------------- Giveaway ----------------

async def giveaway_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    args = context.args or []
    if len(args) < 2:
        await msg.reply_text("Usage: /giveaway <prize> <hours>")
        return
    try:
        hours = int(args[-1])
    except ValueError:
        await msg.reply_text("Last argument must be hours (integer).")
        return
    prize = " ".join(args[:-1])
    giveaway_id = await db.create_giveaway(chat.id, prize, hours)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(t("giveaway_join", lang=lang),
                              callback_data=f"giveaway:{giveaway_id}")]
    ])
    sent = await msg.reply_text(
        t("giveaway_started", lang=lang, prize=prize, hours=hours),
        reply_markup=kb,
    )
    await db.set_giveaway_message(giveaway_id, sent.message_id)


async def giveaway_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    _, gid_str = query.data.split(":", 1)
    try:
        giveaway_id = int(gid_str)
    except ValueError:
        await query.answer()
        return
    chat_id = query.message.chat.id
    user_id = query.from_user.id
    group = await db.get_group(chat_id)
    lang = (group or {}).get("language", "en")

    member = await db.ensure_member(user_id, chat_id)
    try:
        joined = datetime.fromisoformat(member["join_date"])
    except (ValueError, TypeError):
        joined = datetime.utcnow()
    if datetime.utcnow() - joined < timedelta(hours=GIVEAWAY_MIN_AGE_HOURS):
        await query.answer(t("giveaway_too_new", lang=lang), show_alert=True)
        return
    added = await db.add_giveaway_entry(giveaway_id, user_id)
    if added:
        await query.answer(t("giveaway_joined", lang=lang))
    else:
        await query.answer(t("giveaway_already", lang=lang))


async def giveaway_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Periodic job — close expired giveaways and pick winners."""
    giveaways = await db.active_giveaways()
    now = datetime.utcnow()
    for g in giveaways:
        try:
            end = datetime.fromisoformat(g["end_time"])
        except (ValueError, TypeError):
            continue
        if end > now:
            continue
        entries = db.json_load(g.get("entries"), [])
        chat_id = g["group_id"]
        group = await db.get_group(chat_id)
        lang = (group or {}).get("language", "en")
        if not entries:
            await db.close_giveaway(g["giveaway_id"], None)
            try:
                await context.bot.send_message(chat_id, t("giveaway_no_entries", lang=lang))
            except TelegramError:
                pass
            continue
        winner = random.choice(entries)
        await db.close_giveaway(g["giveaway_id"], winner)
        await db.increment_member(winner, chat_id, "reputation", 20)
        try:
            await context.bot.send_message(
                chat_id,
                t("giveaway_winner", lang=lang, winner=f"<a href='tg://user?id={winner}'>winner</a>",
                  prize=g["prize"]),
                parse_mode="HTML",
            )
        except TelegramError:
            pass


# ---------------- Weekly MVP ----------------

async def weekly_mvp_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Every Monday at 12:00 UTC pick the weekly MVP for each group."""
    now = datetime.utcnow()
    if now.weekday() != 0 or now.hour != 12 or now.minute > 5:
        return
    week_key = now.strftime("%Y-W%U")
    groups = await db.all_groups()
    for g in groups:
        if g.get("last_mvp_week") == week_key:
            continue
        mvp = await db.weekly_top_member(g["group_id"])
        if not mvp:
            continue
        await db.update_group(g["group_id"], last_mvp_week=week_key)
        await db.update_member(mvp["user_id"], g["group_id"], weekly_mvp=1)
        await db.increment_member(mvp["user_id"], g["group_id"], "reputation", 15)
        await db.add_badge(mvp["user_id"], g["group_id"], "legend")
        lang = g.get("language", "en")
        try:
            await context.bot.send_message(
                g["group_id"],
                t("weekly_mvp", lang=lang,
                  name=f"<a href='tg://user?id={mvp['user_id']}'>MVP</a>"),
                parse_mode="HTML",
            )
        except TelegramError:
            pass
