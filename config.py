"""Centralised configuration loaded from environment variables."""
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


@dataclass(frozen=True)
class Settings:
    bot_token: str
    stripe_secret_key: str
    stripe_webhook_secret: str
    nowpayments_api_key: str
    nowpayments_ipn_secret: str
    webhook_url: str
    port: int
    db_path: str
    group_price_usd: int
    trial_days: int


def load_settings() -> Settings:
    return Settings(
        bot_token=_get("BOT_TOKEN", required=True),
        stripe_secret_key=_get("STRIPE_SECRET_KEY"),
        stripe_webhook_secret=_get("STRIPE_WEBHOOK_SECRET"),
        nowpayments_api_key=_get("NOWPAYMENTS_API_KEY"),
        nowpayments_ipn_secret=_get("NOWPAYMENTS_IPN_SECRET"),
        webhook_url=_get("WEBHOOK_URL"),
        port=int(_get("PORT", "8080")),
        db_path=_get("DB_PATH", "bot.db"),
        group_price_usd=int(_get("GROUP_PRICE_USD", "10")),
        trial_days=int(_get("TRIAL_DAYS", "7")),
    )


SETTINGS = load_settings()
