"""Varek — group analytics report.

`/analytics` summarises the last 7 days against the previous 7 days: activity,
peak hours, top offenders, spam by type, and CAS bans.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from telegram import Update
from telegram.ext import ContextTypes

import database as db


async def build_report(group_id: int) -> str:
    now = datetime.utcnow()
    week_start = now - timedelta(days=7)
    prev_week_start = now - timedelta(days=14)

    this_week = await db.messages_between(group_id, week_start, now)
    last_week = await db.messages_between(group_id, prev_week_start, week_start)

    counts = Counter(m["user_id"] for m in this_week)
    top_active = counts.most_common(5)

    hours = Counter(_safe_hour(m["timestamp"]) for m in this_week)
    peak_hours = [h for h, _ in hours.most_common(3) if h is not None]

    logs = await db.recent_logs(group_id, week_start)
    new_members_count = sum(1 for l in logs if l["action_type"] == "join")
    left_count = sum(1 for l in logs if l["action_type"] in ("kick", "ban", "leave"))
    cas_bans = sum(1 for l in logs if l.get("was_cas_ban"))

    offenders = await db.top_offenders(group_id, 5)

    spam_logs = [l for l in logs if l["action_type"] in ("warn", "forward_block")]
    spam_by_type: Counter = Counter()
    for l in spam_logs:
        reason = (l["reason"] or "").lower()
        if "link" in reason:
            spam_by_type["links"] += 1
        elif "banned word" in reason:
            spam_by_type["banned words"] += 1
        elif "forward" in reason:
            spam_by_type["forwards"] += 1
        else:
            spam_by_type["other"] += 1

    lines = ["📊 *Varek Group Health Report (last 7 days)*", ""]
    lines.append(f"Total messages: *{len(this_week)}* (prev week: {len(last_week)})")
    lines.append(f"New members: *{new_members_count}* — left/removed: *{left_count}*")
    lines.append(f"CAS auto-bans: *{cas_bans}*")
    lines.append("")
    lines.append("*Most active members:*")
    if top_active:
        for uid, c in top_active:
            lines.append(f"  • `{uid}` — {c} msgs")
    else:
        lines.append("  (no data)")
    lines.append("")
    lines.append("*Peak hours (UTC):* " + (", ".join(f"{h:02d}:00" for h in peak_hours) or "n/a"))
    lines.append("")
    lines.append("*Top offenders:*")
    if offenders:
        for o in offenders:
            lines.append(f"  • `{o['user_id']}` — {o['warning_count']} warnings")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append("*Spam caught:*")
    if spam_by_type:
        for kind, c in spam_by_type.most_common():
            lines.append(f"  • {kind}: {c}")
    else:
        lines.append("  (none)")
    return "\n".join(lines)


def _safe_hour(ts: str | None) -> int | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).hour
    except (ValueError, TypeError):
        return None


async def cmd_analytics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg:
        return
    report = await build_report(chat.id)
    await msg.reply_text(report, parse_mode="Markdown")
