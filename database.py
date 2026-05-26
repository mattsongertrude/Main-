"""Varek — async SQLite data layer.

All queries go through this module so the storage engine can be swapped for
Postgres later without touching the handlers. Functions are grouped by table.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from typing import Any

import aiosqlite

from config import SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    group_id INTEGER PRIMARY KEY,
    owner_id INTEGER,
    tier TEXT DEFAULT 'free',
    tier_expiry TEXT,
    trial_start TEXT,
    referral_code TEXT UNIQUE,
    stripe_payment_intent_id TEXT,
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
    lockdown_active INTEGER DEFAULT 0,
    wordofday_time TEXT,
    wordofday_enabled INTEGER DEFAULT 0,
    wordofday_last_date TEXT,
    cas_enabled INTEGER DEFAULT 1,
    audit_mode INTEGER DEFAULT 0,
    language TEXT DEFAULT 'en',
    federation_id INTEGER,
    last_mvp_week TEXT,
    last_trivia_at TEXT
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
    daily_streak INTEGER DEFAULT 0,
    last_daily_claim TEXT,
    badges TEXT DEFAULT '[]',
    weekly_mvp INTEGER DEFAULT 0,
    PRIMARY KEY (user_id, group_id)
);

CREATE TABLE IF NOT EXISTS federations (
    federation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    owner_id INTEGER,
    created_at TEXT,
    invite_token TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS federation_groups (
    federation_id INTEGER,
    group_id INTEGER,
    joined_at TEXT,
    PRIMARY KEY (federation_id, group_id)
);

CREATE TABLE IF NOT EXISTS federation_bans (
    ban_id INTEGER PRIMARY KEY AUTOINCREMENT,
    federation_id INTEGER,
    user_id INTEGER,
    reason TEXT,
    banned_by INTEGER,
    timestamp TEXT,
    active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS referrals (
    referrer_id INTEGER,
    referred_group_id INTEGER,
    date TEXT,
    completed INTEGER DEFAULT 0,
    commission_paid INTEGER DEFAULT 0,
    commission_amount INTEGER DEFAULT 0,
    PRIMARY KEY (referrer_id, referred_group_id)
);

CREATE TABLE IF NOT EXISTS mod_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    action_type TEXT,
    target_user_id INTEGER,
    reason TEXT,
    timestamp TEXT,
    was_cas_ban INTEGER DEFAULT 0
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

CREATE TABLE IF NOT EXISTS giveaways (
    giveaway_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    prize TEXT,
    end_time TEXT,
    entries TEXT DEFAULT '[]',
    winner_id INTEGER,
    active INTEGER DEFAULT 1,
    message_id INTEGER
);

CREATE TABLE IF NOT EXISTS promo_codes (
    code TEXT PRIMARY KEY,
    discount_percent INTEGER DEFAULT 0,
    free_lifetime INTEGER DEFAULT 0,
    trial_extension_days INTEGER DEFAULT 0,
    max_uses INTEGER DEFAULT 1,
    uses INTEGER DEFAULT 0,
    expiry TEXT
);

CREATE TABLE IF NOT EXISTS promo_redemptions (
    redemption_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    group_id INTEGER,
    redeemed_by INTEGER,
    redeemed_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    would_have_action TEXT,
    target_user_id INTEGER,
    reason TEXT,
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
    tier TEXT,
    amount_cents INTEGER,
    referral_code TEXT,
    promo_code TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS pending_referrals (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS polls (
    poll_id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    question TEXT,
    options TEXT,
    votes TEXT DEFAULT '{}',
    message_id INTEGER,
    end_time TEXT,
    active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS trivia_state (
    group_id INTEGER PRIMARY KEY,
    question_id INTEGER,
    correct_index INTEGER,
    message_id INTEGER,
    answered_by INTEGER,
    asked_at TEXT
);

CREATE TABLE IF NOT EXISTS referrer_credits (
    user_id INTEGER PRIMARY KEY,
    stars_earned INTEGER DEFAULT 0,
    last_updated TEXT
);

CREATE INDEX IF NOT EXISTS idx_msg_stats_group_time ON message_stats(group_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_mod_logs_group_time ON mod_logs(group_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_group_time ON audit_log(group_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_fedbans_fed ON federation_bans(federation_id, active);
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
    trial_expiry = (datetime.utcnow() + timedelta(days=SETTINGS.trial_days)).isoformat()
    await conn.execute(
        """INSERT INTO groups (group_id, owner_id, tier, tier_expiry, trial_start, referral_code, language)
           VALUES (?, ?, 'pro', ?, ?, ?, ?)""",
        (group_id, owner_id, trial_expiry,
         datetime.utcnow().date().isoformat(), referral_code, SETTINGS.default_language),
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


async def current_tier(group_id: int) -> str:
    g = await get_group(group_id)
    if not g:
        return "free"
    tier = g.get("tier", "free")
    expiry = g.get("tier_expiry")
    if tier == "lifetime":
        return "lifetime"
    if expiry:
        try:
            if datetime.fromisoformat(expiry) < datetime.utcnow():
                # Auto-downgrade
                await update_group(group_id, tier="free", tier_expiry=None)
                return "free"
        except ValueError:
            pass
    return tier or "free"


async def days_left_on_tier(group_id: int) -> int:
    g = await get_group(group_id)
    if not g or not g.get("tier_expiry"):
        return 0
    try:
        expiry = datetime.fromisoformat(g["tier_expiry"])
    except ValueError:
        return 0
    remaining = expiry - datetime.utcnow()
    return max(0, remaining.days)


async def group_by_referral_code(code: str) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute("SELECT * FROM groups WHERE referral_code = ?", (code,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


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
        "INSERT INTO members (user_id, group_id, join_date) VALUES (?, ?, ?)",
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
        "SELECT * FROM members WHERE group_id = ? ORDER BY reputation DESC LIMIT ?",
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


async def add_badge(user_id: int, group_id: int, badge: str) -> bool:
    member = await ensure_member(user_id, group_id)
    badges = json_load(member.get("badges"), [])
    if badge in badges:
        return False
    badges.append(badge)
    await update_member(user_id, group_id, badges=json_dump(badges))
    return True


async def weekly_top_member(group_id: int) -> dict[str, Any] | None:
    conn = await db()
    since = (datetime.utcnow() - timedelta(days=7)).isoformat()
    async with conn.execute(
        """SELECT m.*, COUNT(s.stat_id) AS recent_msgs
           FROM members m
           LEFT JOIN message_stats s
             ON s.user_id = m.user_id AND s.group_id = m.group_id AND s.timestamp >= ?
           WHERE m.group_id = ? AND m.warning_count = 0 AND m.is_banned = 0
           GROUP BY m.user_id
           ORDER BY recent_msgs DESC, m.reputation DESC
           LIMIT 1""",
        (since, group_id),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


# ---------- referrals ----------

async def add_referral(referrer_id: int, referred_group_id: int) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR IGNORE INTO referrals (referrer_id, referred_group_id, date, completed)
           VALUES (?, ?, ?, 0)""",
        (referrer_id, referred_group_id, _now()),
    )
    await conn.commit()


async def complete_referral(referred_group_id: int, commission_stars: int) -> int | None:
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
        """UPDATE referrals SET completed = 1, commission_amount = ?
           WHERE referred_group_id = ?""",
        (commission_stars, referred_group_id),
    )
    await conn.commit()
    return referrer_id


async def mark_commission_paid(referrer_id: int, referred_group_id: int) -> None:
    conn = await db()
    await conn.execute(
        """UPDATE referrals SET commission_paid = 1
           WHERE referrer_id = ? AND referred_group_id = ?""",
        (referrer_id, referred_group_id),
    )
    await conn.commit()


async def add_referrer_credit(user_id: int, stars: int) -> int:
    conn = await db()
    await conn.execute(
        """INSERT INTO referrer_credits (user_id, stars_earned, last_updated)
           VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
               stars_earned = stars_earned + ?, last_updated = ?""",
        (user_id, stars, _now(), stars, _now()),
    )
    await conn.commit()
    async with conn.execute(
        "SELECT stars_earned FROM referrer_credits WHERE user_id = ?", (user_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def get_referrer_credit(user_id: int) -> int:
    conn = await db()
    async with conn.execute(
        "SELECT stars_earned FROM referrer_credits WHERE user_id = ?", (user_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def successful_referral_count(referrer_id: int) -> int:
    conn = await db()
    async with conn.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id = ? AND completed = 1",
        (referrer_id,),
    ) as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


# ---------- mod logs ----------

async def add_log(group_id: int, action_type: str, target_user_id: int,
                  reason: str, was_cas_ban: bool = False) -> None:
    conn = await db()
    await conn.execute(
        """INSERT INTO mod_logs (group_id, action_type, target_user_id, reason, timestamp, was_cas_ban)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (group_id, action_type, target_user_id, reason, _now(), 1 if was_cas_ban else 0),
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


# ---------- audit log ----------

async def add_audit(group_id: int, would_have_action: str,
                    target_user_id: int, reason: str) -> None:
    conn = await db()
    await conn.execute(
        """INSERT INTO audit_log (group_id, would_have_action, target_user_id, reason, timestamp)
           VALUES (?, ?, ?, ?, ?)""",
        (group_id, would_have_action, target_user_id, reason, _now()),
    )
    await conn.commit()


async def recent_audits(group_id: int, since: datetime) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM audit_log WHERE group_id = ? AND timestamp >= ?",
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


async def messages_purge_user(group_id: int, user_id: int) -> int:
    conn = await db()
    cur = await conn.execute(
        "DELETE FROM message_stats WHERE group_id = ? AND user_id = ?",
        (group_id, user_id),
    )
    await conn.commit()
    return cur.rowcount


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
                        provider: str, tier: str, amount_cents: int,
                        referral_code: str | None = None,
                        promo_code: str | None = None) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO payment_intents
           (intent_id, group_id, admin_id, provider, tier, amount_cents,
            referral_code, promo_code, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (intent_id, group_id, admin_id, provider, tier, amount_cents,
         referral_code, promo_code, _now()),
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


# ---------- federations ----------

async def create_federation(name: str, owner_id: int) -> dict[str, Any]:
    token = secrets.token_urlsafe(12)
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO federations (name, owner_id, created_at, invite_token)
           VALUES (?, ?, ?, ?)""",
        (name, owner_id, _now(), token),
    )
    await conn.commit()
    return {
        "federation_id": cur.lastrowid,
        "name": name,
        "owner_id": owner_id,
        "invite_token": token,
    }


async def get_federation(federation_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM federations WHERE federation_id = ?", (federation_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def get_federation_by_token(token: str) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM federations WHERE invite_token = ?", (token,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def link_group_to_federation(federation_id: int, group_id: int) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO federation_groups (federation_id, group_id, joined_at)
           VALUES (?, ?, ?)""",
        (federation_id, group_id, _now()),
    )
    await conn.execute(
        "UPDATE groups SET federation_id = ? WHERE group_id = ?",
        (federation_id, group_id),
    )
    await conn.commit()


async def federation_groups_list(federation_id: int) -> list[int]:
    conn = await db()
    async with conn.execute(
        "SELECT group_id FROM federation_groups WHERE federation_id = ?",
        (federation_id,),
    ) as cur:
        rows = await cur.fetchall()
    return [r[0] for r in rows]


async def add_federation_ban(federation_id: int, user_id: int, reason: str, banned_by: int) -> int:
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO federation_bans (federation_id, user_id, reason, banned_by, timestamp, active)
           VALUES (?, ?, ?, ?, ?, 1)""",
        (federation_id, user_id, reason, banned_by, _now()),
    )
    await conn.commit()
    return cur.lastrowid


async def remove_federation_ban(federation_id: int, user_id: int) -> bool:
    conn = await db()
    cur = await conn.execute(
        """UPDATE federation_bans SET active = 0
           WHERE federation_id = ? AND user_id = ? AND active = 1""",
        (federation_id, user_id),
    )
    await conn.commit()
    return cur.rowcount > 0


async def federation_bans_list(federation_id: int) -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM federation_bans WHERE federation_id = ? AND active = 1 ORDER BY timestamp DESC",
        (federation_id,),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def is_user_fedbanned(federation_id: int, user_id: int) -> bool:
    conn = await db()
    async with conn.execute(
        """SELECT 1 FROM federation_bans WHERE federation_id = ? AND user_id = ? AND active = 1
           LIMIT 1""",
        (federation_id, user_id),
    ) as cur:
        row = await cur.fetchone()
    return row is not None


# ---------- giveaways ----------

async def create_giveaway(group_id: int, prize: str, hours: int) -> int:
    end = (datetime.utcnow() + timedelta(hours=hours)).isoformat()
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO giveaways (group_id, prize, end_time, entries, active)
           VALUES (?, ?, ?, '[]', 1)""",
        (group_id, prize, end),
    )
    await conn.commit()
    return cur.lastrowid


async def set_giveaway_message(giveaway_id: int, message_id: int) -> None:
    conn = await db()
    await conn.execute(
        "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
        (message_id, giveaway_id),
    )
    await conn.commit()


async def get_giveaway(giveaway_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM giveaways WHERE giveaway_id = ?", (giveaway_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def add_giveaway_entry(giveaway_id: int, user_id: int) -> bool:
    g = await get_giveaway(giveaway_id)
    if not g or not g.get("active"):
        return False
    entries = json_load(g.get("entries"), [])
    if user_id in entries:
        return False
    entries.append(user_id)
    conn = await db()
    await conn.execute(
        "UPDATE giveaways SET entries = ? WHERE giveaway_id = ?",
        (json_dump(entries), giveaway_id),
    )
    await conn.commit()
    return True


async def close_giveaway(giveaway_id: int, winner_id: int | None) -> None:
    conn = await db()
    await conn.execute(
        "UPDATE giveaways SET active = 0, winner_id = ? WHERE giveaway_id = ?",
        (winner_id, giveaway_id),
    )
    await conn.commit()


async def active_giveaways() -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute("SELECT * FROM giveaways WHERE active = 1") as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


# ---------- promo codes ----------

async def create_promo(code: str, discount_percent: int, max_uses: int,
                       expiry: str | None, free_lifetime: bool = False,
                       trial_extension_days: int = 0) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO promo_codes
           (code, discount_percent, max_uses, uses, expiry, free_lifetime, trial_extension_days)
           VALUES (?, ?, ?, 0, ?, ?, ?)""",
        (code, discount_percent, max_uses, expiry,
         1 if free_lifetime else 0, trial_extension_days),
    )
    await conn.commit()


async def get_promo(code: str) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM promo_codes WHERE code = ?", (code,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def consume_promo(code: str, group_id: int, user_id: int) -> bool:
    conn = await db()
    promo = await get_promo(code)
    if not promo:
        return False
    if promo["uses"] >= promo["max_uses"]:
        return False
    if promo.get("expiry"):
        try:
            if datetime.fromisoformat(promo["expiry"]) < datetime.utcnow():
                return False
        except ValueError:
            pass
    await conn.execute("UPDATE promo_codes SET uses = uses + 1 WHERE code = ?", (code,))
    await conn.execute(
        """INSERT INTO promo_redemptions (code, group_id, redeemed_by, redeemed_at)
           VALUES (?, ?, ?, ?)""",
        (code, group_id, user_id, _now()),
    )
    await conn.commit()
    return True


# ---------- polls ----------

async def create_poll(group_id: int, question: str, options: list[str], hours: int = 24) -> int:
    end = (datetime.utcnow() + timedelta(hours=hours)).isoformat()
    conn = await db()
    cur = await conn.execute(
        """INSERT INTO polls (group_id, question, options, votes, end_time, active)
           VALUES (?, ?, ?, '{}', ?, 1)""",
        (group_id, question, json_dump(options), end),
    )
    await conn.commit()
    return cur.lastrowid


async def set_poll_message(poll_id: int, message_id: int) -> None:
    conn = await db()
    await conn.execute(
        "UPDATE polls SET message_id = ? WHERE poll_id = ?",
        (message_id, poll_id),
    )
    await conn.commit()


async def get_poll(poll_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM polls WHERE poll_id = ?", (poll_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def active_poll_in_group(group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM polls WHERE group_id = ? AND active = 1 ORDER BY poll_id DESC LIMIT 1",
        (group_id,),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def cast_poll_vote(poll_id: int, user_id: int, option_index: int) -> dict[str, Any] | None:
    poll = await get_poll(poll_id)
    if not poll or not poll["active"]:
        return None
    votes = json_load(poll.get("votes"), {})
    votes[str(user_id)] = option_index
    conn = await db()
    await conn.execute(
        "UPDATE polls SET votes = ? WHERE poll_id = ?",
        (json_dump(votes), poll_id),
    )
    await conn.commit()
    poll["votes"] = votes
    return poll


async def close_poll(poll_id: int) -> None:
    conn = await db()
    await conn.execute("UPDATE polls SET active = 0 WHERE poll_id = ?", (poll_id,))
    await conn.commit()


async def active_polls() -> list[dict[str, Any]]:
    conn = await db()
    async with conn.execute("SELECT * FROM polls WHERE active = 1") as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


# ---------- trivia ----------

async def set_trivia_state(group_id: int, question_id: int, correct_index: int,
                            message_id: int) -> None:
    conn = await db()
    await conn.execute(
        """INSERT OR REPLACE INTO trivia_state
           (group_id, question_id, correct_index, message_id, answered_by, asked_at)
           VALUES (?, ?, ?, ?, NULL, ?)""",
        (group_id, question_id, correct_index, message_id, _now()),
    )
    await conn.commit()


async def get_trivia_state(group_id: int) -> dict[str, Any] | None:
    conn = await db()
    async with conn.execute(
        "SELECT * FROM trivia_state WHERE group_id = ?", (group_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def mark_trivia_answered(group_id: int, user_id: int) -> None:
    conn = await db()
    await conn.execute(
        "UPDATE trivia_state SET answered_by = ? WHERE group_id = ?",
        (user_id, group_id),
    )
    await conn.commit()


async def clear_trivia(group_id: int) -> None:
    conn = await db()
    await conn.execute("DELETE FROM trivia_state WHERE group_id = ?", (group_id,))
    await conn.commit()


# ---------- helpers ----------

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
