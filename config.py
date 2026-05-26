"""Varek — centralised configuration and tier definitions.

Loads environment variables from `.env` and exposes the immutable Settings
dataclass used across the bot. Tier prices, gating rules, and feature flags
all live here so a single edit propagates everywhere.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _get(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Environment variable {name} is required but missing.")
    return value or ""


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Tier:
    name: str
    label: str
    price_usd: float
    stars_price: int
    description: str


TIERS: dict[str, Tier] = {
    "free":     Tier("free",     "Free",     0.0,   0,    "Basic moderation — captcha, banned words, raid shield."),
    "starter":  Tier("starter",  "Starter",  4.99,  299,  "Core moderation + welcome system + analytics."),
    "pro":      Tier("pro",      "Pro",      9.99,  599,  "Everything: fun features, broadcast, federation, scheduler."),
    "lifetime": Tier("lifetime", "Lifetime", 49.00, 2999, "Full Pro access forever — one-time payment."),
}

TIER_ORDER = ["free", "starter", "pro", "lifetime"]

FEATURE_TIERS: dict[str, str] = {
    # Free
    "captcha":         "free",
    "cas":             "free",
    "banned_words":    "free",
    "warnings":        "free",
    "raid_protection": "free",
    "link_blocking":   "free",
    "mod_log":         "free",
    "score_tracking":  "free",
    # Starter
    "audit_mode":      "starter",
    "welcome":         "starter",
    "rules_dm":        "starter",
    "analytics":       "starter",
    "block_forwards":  "starter",
    "verification":    "starter",
    "night_mode":      "starter",
    "vip":             "starter",
    # Pro
    "autopurge":       "pro",
    "broadcast":       "pro",
    "scheduler":       "pro",
    "admin_alerts":    "pro",
    "reputation":      "pro",
    "federation":      "pro",
    "fun":             "pro",
    "trivia":          "pro",
    "polls":           "pro",
    "wordofday":       "pro",
    "giveaway":        "pro",
    "daily":           "pro",
    "weekly_mvp":      "pro",
}

CRYPTO_DISCOUNT = 0.10              # 10% discount for crypto payments
REFERRAL_COMMISSION = 0.20          # 20% commission to referrer
REFERRAL_LIFETIME_THRESHOLD = 5     # 5 completed referrals -> lifetime upgrade
BROADCAST_COOLDOWN_HOURS = 24
DAILY_REP_COOLDOWN_HOURS = 24
REP_COOLDOWN_HOURS = 24
TRIVIA_COOLDOWN_MINUTES = 10
GIVEAWAY_MIN_AGE_HOURS = 24

SUPPORTED_LANGUAGES = ["en", "es", "pt", "ar", "ru", "ja", "id"]


@dataclass(frozen=True)
class Settings:
    bot_token: str
    bot_username: str
    stripe_secret_key: str
    stripe_webhook_secret: str
    nowpayments_api_key: str
    nowpayments_ipn_secret: str
    owner_id: int
    webhook_url: str
    port: int
    db_path: str
    trial_days: int
    default_language: str
    support_handle: str


def load_settings() -> Settings:
    return Settings(
        bot_token=_get("BOT_TOKEN", required=True),
        bot_username=_get("BOT_USERNAME", "VarekBot"),
        stripe_secret_key=_get("STRIPE_SECRET_KEY"),
        stripe_webhook_secret=_get("STRIPE_WEBHOOK_SECRET"),
        nowpayments_api_key=_get("NOWPAYMENTS_API_KEY"),
        nowpayments_ipn_secret=_get("NOWPAYMENTS_IPN_SECRET"),
        owner_id=_get_int("OWNER_ID", 0),
        webhook_url=_get("WEBHOOK_URL"),
        port=_get_int("PORT", 8080),
        db_path=_get("DB_PATH", "varek.db"),
        trial_days=_get_int("TRIAL_DAYS", 7),
        default_language=_get("DEFAULT_LANGUAGE", "en"),
        support_handle=_get("SUPPORT_HANDLE", "@VarekSupport"),
    )


SETTINGS = load_settings()


def tier_meets(current_tier: str, required: str) -> bool:
    """Return True if `current_tier` is at least `required` in the ordering."""
    if current_tier not in TIER_ORDER or required not in TIER_ORDER:
        return False
    return TIER_ORDER.index(current_tier) >= TIER_ORDER.index(required)
