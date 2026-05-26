"""Varek — audit mode.

When `audit_mode` is on, the bot records what it *would* have done
without taking action. `/auditreport` summarises the dry-run findings so
admins can confirm a rule is safe before enabling enforcement.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from telegram import Update
from telegram.ext import ContextTypes

import database as db
from handlers.ui import send


AUDIT_REPORT_WINDOW_HOURS = 24


async def log_would_have(group_id: int, action: str, target_user_id: int, reason: str) -> None:
    """Record a would-be action when the group is in audit mode."""
    await db.add_audit(group_id, action, target_user_id, reason)


async def build_report(group_id: int, hours: int = AUDIT_REPORT_WINDOW_HOURS) -> dict:
    since = datetime.utcnow() - timedelta(hours=hours)
    entries = await db.recent_audits(group_id, since)
    counts: Counter = Counter(e["would_have_action"] for e in entries)
    return {
        "deletes": counts.get("delete", 0),
        "warns": counts.get("warn", 0),
        "mutes": counts.get("mute", 0),
        "bans": counts.get("ban", 0),
        "total": len(entries),
        "hours": hours,
    }


async def auditreport_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat:
        return
    report = await build_report(chat.id)
    if report["total"] == 0:
        await send(update.effective_message, "🧪 Audit log is empty. Enable filters and let Varek observe.", chat.id)
        return
    from i18n import t
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    text = t(
        "audit_report",
        lang=lang,
        hours=report["hours"],
        deletes=report["deletes"],
        warns=report["warns"],
        mutes=report["mutes"],
        bans=report["bans"],
    )
    await send(update.effective_message, text, chat.id)
