"""Async SQLite database layer for the moderation bot."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Iterable

import aiosqlite

from config import SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    group_id INTEGER PRIMARY KEY,
    owner_id INTEGER,
    paid INTEGER DEFAULT 0,
    trial_start TEXT,
    lifetime_free INTEGER DEFAULT 0,
    referral_code TEXT UNIQUE,
    stripe_customer_id TEXT,
    log_channel_id INTEGER,
    banned_words TEXT DEFAULT '[]',
    slow_mode_active INTEGER DEFAULT 0,
    welcome_message TEXT,
    rules_message TEXT,
    auto_delete_welcome INTEGER DEFAULT 0,
    forwards_blocked INTEGER DEFAULT 0,
    whitelisted_channels TEXT DEFAULT '[]',
    night_mode_start TEXT,
    night_mode_end TEXT,
    night_mode_active INTEGER DEFAULT 0,
    min_account_age_days INTEGER DEFAULT 0,
    require_phone INTEGER DEFAULT 0,
    rep_threshold INTEGER DEFAULT 0,
    autopurge_duration TEXT,
    lockdown_active INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS members (
    user_id INTEGER,
    group_id INTEGER,
    join_date TEXT,
    warning_count INTEGER DEFAULT 0,
    score INTEGER DEFAULT 0,
    mute_until TEXT,
    is_banned INTEGER DEFAULT 0,
    is_vip INTEGER DEFAULT 0,
    reputation INTEGER DEFAULT 0,
    last_rep_given TEXT,
    message_count INTEGER DEFAULT 0,
    PRIMARY KEY (user_id, group_id)
);

CREATE TABLE IF NOT EXISTS referrals (
    referrer_id INTEGER,
    referred_group_id INTEGER,
    date TEXT,
    completed INTEGER DEFAULT 0,
    PRIMARY KEY (referrer_id, referred_group_id)
);

CREATE TABLE IF NOT EXISTS mod_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    action_type TEXT,
    target_user_id INTEGER,
    reason TEXT,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS scheduled_messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    admin_id INTEGER,
    message_text TEXT,
    scheduled_time TEXT,
    sent INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS broadcasts (
    broadcast_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    admin_id INTEGER,
    message_text TEXT,
    sent_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS message_stats (
    stat_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    user_id INTEGER,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS pending_captcha (
    user_id INTEGER,
    group_id INTEGER,
    answer TEXT,
    expires_at TEXT,
    PRIMARY KEY (user_id, group_id)
);

CREATE TABLE IF NOT EXISTS payment_intents (
    intent_id TEXT PRIMARY KEY,
    group_id INTEGER,
    admin_id INTEGER,
    provider TEXT,
    referral_code TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS pending_referrals (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER,
    created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_msg_stats_group_time ON message_stats(group_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_mod_logs_group_time ON mod_logs(group_id, timestamp);
"""


_db: aiosqlite.Connection | None = None


async def init_db() -> aiosqlite.Connection:
    global _db
    if _db is not None:
        return _db
    _db = await aiosqlite.connect(SETTINGS.db_path)
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _db.commit()
    return _db


async def close_db() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None


async def db() -> aiosqlite.Connection:
    if _db is None:
        return await init_db()
    return _db


def _now() -> str:
    return datetime.utcnow().isoformat()


# ---------- groups ----------

async def ensure_group(group_id: int, owner_id: int) -> dict[str, Any]:
    conn = await db()
    async with conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)) as cur:
        row = await cur.fetchone()
    if row:
        return dict(row)
    referral_code = secrets.token_urlsafe(6)
    await conn.execute(
        """INSERT INTO groups (group_id, owner_id, trial_start, referral_code)
           VALUES (?, ?, ?, ?)""",
        (group_id, owner_id, datetime.utcnow().date().isoformat(), referral_code),
    )
    await conn.commit()
    async with conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)) as cur:
        row = await cur.fetchone()
    return dict(row)


async def get_group(group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def update_group(group_id: int, **fields: Any) -> None:
    if not fields:
        return
    conn = await db()
    cols = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values())
    values.append(group_id)
    await conn.execute(f"UPDATE groups SET {cols} WHERE group_id = ?", values)
    await conn.commit()


async def all_groups() -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute("SELECT * FROM groups") as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def is_active(group_id: int) -> bool:
    g = await get_group(group_id)
    if not g:
        return False
    if g["lifetime_free"] or g["paid"]:
        return True
    if not g["trial_start"]:
        return False
    started = datetime.fromisoformat(g["trial_start"]).date()
    return (datetime.utcnow().date() - started) < timedelta(days=SETTINGS.trial_days)


async def trial_days_left(group_id: int) -> int:
    g = await get_group(group_id)
    if not g or not g["trial_start"]:
        return 0
    started = datetime.fromisoformat(g["trial_start"]).date()
    delta = timedelta(days=SETTINGS.trial_days) - (datetime.utcnow().date() - started)
    return max(0, delta.days)


# ---------- members ----------

async def ensure_member(user_id: int, group_id: int) -> dict[str, Any]:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM members WHERE user_id = ? AND group_id = ?", (user_id, group_id)
    ) as cur:
        row = await cur.fetchone()
    if row:
        return dict(row)
    await conn.execute(
        """INSERT INTO members (user_id, group_id, join_date)
           VALUES (?, ?, ?)""",
        (user_id, group_id, _now()),
    )
    await conn.commit()
    async with conn.execute(
        "SELECT * FROM members WHERE user_id = ? AND group_id = ?", (user_id, group_id)
    ) as cur:
        row = await cur.fetchone()
    return dict(row)


async def get_member(user_id: int, group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM members WHERE user_id = ? AND group_id = ?", (user_id, group_id)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def update_member(user_id: int, group_id: int, **fields: Any) -> None:
    if not fields:
        return
    conn = await db()
    cols = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values())
    values.extend([user_id, group_id])
    await conn.execute(
        f"UPDATE members SET {cols} WHERE user_id = ? AND group_id = ?", values
    )
    await conn.commit()


async def increment_member(user_id: int, group_id: int, field: str, delta: int = 1) -> int:
    await ensure_member(user_id, group_id)
    conn = await db()
    await conn.execute(
        f"UPDATE members SET {field} = COALESCE({field}, 0) + ? WHERE user_id = ? AND group_id = ?",
        (delta, user_id, group_id),
    )
    await conn.commit()
    async with conn.execute(
        f"SELECT {field} FROM members WHERE user_id = ? AND group_id = ?",
        (user_id, group_id),
    ) as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def group_member_ids(group_id: int) -> list[int]:
    conn = await db()
    async with conn.execute(
        "SELECT user_id FROM members WHERE group_id = ? AND is_banned = 0", (group_id,)
    ) as cur:
        rows = await cur.fetchall()
    return [r[0] for r in rows]


async def top_reputation(group_id: int, limit: int = 10) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        """SELECT * FROM members WHERE group_id = ? ORDER BY reputation DESC LIMIT ?""",
        (group_id, limit),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def top_offenders(group_id: int, limit: int = 5) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        """SELECT * FROM members WHERE group_id = ? AND warning_count > 0
           ORDER BY warning_count DESC LIMIT ?""",
        (group_id, limit),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


# ---------- referrals ----------

async def add_referral(referrer_id: int, referred_group_id: int) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR IGNORE INTO referrals (referrer_id, referred_group_id, date, completed)
           VALUES (?, ?, ?, 0)""",
        (referrer_id, referred_group_id, _now()),
    )
    await conn.commit()


async def complete_referral(referred_group_id: int) -> int | None:
    """Mark the referral for the given group as completed and return the referrer id."""
    conn = await db()
    async with conn.execute(
        "SELECT referrer_id FROM referrals WHERE referred_group_id = ? AND completed = 0",
        (referred_group_id,),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    referrer_id = row[0]
    await conn.execute(
        "UPDATE referrals SET completed = 1 WHERE referred_group_id = ?",
        (referred_group_id,),
    )
    await conn.commit()
    return referrer_id


async def successful_referral_count(referrer_id: int) -> int:
    conn = await db()
    async with conn.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id = ? AND completed = 1",
        (referrer_id,),
    ) as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def group_by_referral_code(code: str) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM groups WHERE referral_code = ?", (code,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


# ---------- mod logs ----------

async def add_log(group_id: int, action_type: str, target_user_id: int, reason: str) -> None:
    conn = await db()
    await conn.execute(
        """INSERT INTO mod_logs (group_id, action_type, target_user_id, reason, timestamp)
           VALUES (?, ?, ?, ?, ?)""",
        (group_id, action_type, target_user_id, reason, _now()),
    )
    await conn.commit()


async def recent_logs(group_id: int, since: datetime) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM mod_logs WHERE group_id = ? AND timestamp >= ?",
        (group_id, since.isoformat()),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


# ---------- scheduled messages ----------

async def add_scheduled(group_id: int, admin_id: int, text: str, when: datetime) -> int:
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO scheduled_messages (group_id, admin_id, message_text, scheduled_time, sent)
           VALUES (?, ?, ?, ?, 0)""",
        (group_id, admin_id, text, when.isoformat()),
    )
    await conn.commit()
    return cur.lastrowid


async def pending_scheduled(group_id: int | None = None) -> list[dict[str, Any]]:
    conn = await db()
    if group_id is not None:
        sql = "SELECT * FROM scheduled_messages WHERE sent = 0 AND group_id = ? ORDER BY scheduled_time"
        params: tuple = (group_id,)
    else:
        sql = "SELECT * FROM scheduled_messages WHERE sent = 0 ORDER BY scheduled_time"
        params = ()
    async with conn.execute(sql, params) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def mark_scheduled_sent(message_id: int) -> None:
    conn = await db()
    await conn.execute(
        "UPDATE scheduled_messages SET sent = 1 WHERE message_id = ?", (message_id,)
    )
    await conn.commit()


async def cancel_scheduled(message_id: int, group_id: int) -> bool:
    conn = await db()
    cur = await conn.execute(
        "DELETE FROM scheduled_messages WHERE message_id = ? AND group_id = ? AND sent = 0",
        (message_id, group_id),
    )
    await conn.commit()
    return cur.rowcount > 0


# ---------- broadcasts ----------

async def last_broadcast(group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM broadcasts WHERE group_id = ? ORDER BY timestamp DESC LIMIT 1",
        (group_id,),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def record_broadcast(group_id: int, admin_id: int, text: str,
                            sent_count: int, failed_count: int) -> int:
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO broadcasts (group_id, admin_id, message_text, sent_count, failed_count, timestamp)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (group_id, admin_id, text, sent_count, failed_count, _now()),
    )
    await conn.commit()
    return cur.lastrowid


# ---------- message stats ----------

async def record_message(group_id: int, user_id: int) -> None:
    conn = await db()
    await conn.execute(
        "INSERT INTO message_stats (group_id, user_id, timestamp) VALUES (?, ?, ?)",
        (group_id, user_id, _now()),
    )
    await conn.commit()


async def messages_between(group_id: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM message_stats WHERE group_id = ? AND timestamp >= ? AND timestamp < ?",
        (group_id, start.isoformat(), end.isoformat()),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def messages_purge_user(group_id: int, user_id: int) -> None:
    conn = await db()
    await conn.execute(
        "DELETE FROM message_stats WHERE group_id = ? AND user_id = ?",
        (group_id, user_id),
    )
    await conn.commit()


# ---------- captcha ----------

async def store_captcha(user_id: int, group_id: int, answer: str, expires_at: datetime) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO pending_captcha (user_id, group_id, answer, expires_at)
           VALUES (?, ?, ?, ?)""",
        (user_id, group_id, answer, expires_at.isoformat()),
    )
    await conn.commit()


async def get_captcha(user_id: int, group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM pending_captcha WHERE user_id = ? AND group_id = ?",
        (user_id, group_id),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def delete_captcha(user_id: int, group_id: int) -> None:
    conn = await db()
    await conn.execute(
        "DELETE FROM pending_captcha WHERE user_id = ? AND group_id = ?",
        (user_id, group_id),
    )
    await conn.commit()


# ---------- payment intents ----------

async def store_intent(intent_id: str, group_id: int, admin_id: int,
                        provider: str, referral_code: str | None) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO payment_intents
           (intent_id, group_id, admin_id, provider, referral_code, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (intent_id, group_id, admin_id, provider, referral_code, _now()),
    )
    await conn.commit()


async def get_intent(intent_id: str) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM payment_intents WHERE intent_id = ?", (intent_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


# ---------- pending referrals ----------

async def set_pending_referral(user_id: int, referrer_id: int) -> None:
    if user_id == referrer_id:
        return
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO pending_referrals (user_id, referrer_id, created_at)
           VALUES (?, ?, ?)""",
        (user_id, referrer_id, _now()),
    )
    await conn.commit()


async def pop_pending_referral(user_id: int) -> int | None:
    conn = await db()
    async with conn.execute(
        "SELECT referrer_id FROM pending_referrals WHERE user_id = ?", (user_id,)
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    await conn.execute("DELETE FROM pending_referrals WHERE user_id = ?", (user_id,))
    await conn.commit()
    return int(row[0])


# ---------- helpers for JSON columns ----------

def json_load(val: Any, default: Any) -> Any:
    if val is None:
        return default
    if isinstance(val, (list, dict)):
        return val
    try:
        return json.loads(val)
    except (ValueError, TypeError):
        return default


def json_dump(val: Any) -> str:
    return json.dumps(val)
