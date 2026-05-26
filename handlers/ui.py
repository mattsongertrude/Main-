"""Varek — inline keyboards, menu layouts, and footer-aware reply helpers.

Centralising UI here lets every handler render the same buttons and footer
without copy-pasting markup.
"""
from __future__ import annotations

from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegram.error import TelegramError

import database as db
from config import SETTINGS, TIERS
from i18n import t, with_footer


async def _ref_for(group_id: int | None, fallback_owner: int = 0) -> tuple[str, str]:
    code = ""
    lang = SETTINGS.default_language
    if group_id is not None:
        group = await db.get_group(group_id)
        if group:
            code = group.get("referral_code") or ""
            lang = group.get("language") or lang
    return code, lang


async def send(message: Message, body: str, group_id: int | None = None,
               reply_markup: InlineKeyboardMarkup | None = None,
               parse_mode: str | None = "HTML",
               disable_web_page_preview: bool = True) -> Message | None:
    """Reply with body + footer in the group's language."""
    code, lang = await _ref_for(group_id)
    text = with_footer(body, SETTINGS.bot_username, code, lang)
    try:
        return await message.reply_text(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )
    except TelegramError:
        try:
            return await message.reply_text(text, reply_markup=reply_markup)
        except TelegramError:
            return None


async def send_to_chat(bot, chat_id: int, body: str, group_id: int | None = None,
                       reply_markup: InlineKeyboardMarkup | None = None,
                       parse_mode: str | None = "HTML") -> Message | None:
    code, lang = await _ref_for(group_id if group_id is not None else chat_id)
    text = with_footer(body, SETTINGS.bot_username, code, lang)
    try:
        return await bot.send_message(chat_id, text, reply_markup=reply_markup,
                                       parse_mode=parse_mode,
                                       disable_web_page_preview=True)
    except TelegramError:
        try:
            return await bot.send_message(chat_id, text, reply_markup=reply_markup)
        except TelegramError:
            return None


def main_menu_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("btn_moderation_stats", lang), callback_data="menu:stats")],
        [
            InlineKeyboardButton(t("btn_analytics", lang), callback_data="menu:analytics"),
            InlineKeyboardButton(t("btn_broadcast", lang), callback_data="menu:broadcast"),
        ],
        [
            InlineKeyboardButton(t("btn_upgrade", lang), callback_data="menu:upgrade"),
            InlineKeyboardButton(t("btn_myplan", lang), callback_data="menu:myplan"),
        ],
        [
            InlineKeyboardButton(t("btn_commands", lang), callback_data="menu:commands"),
            InlineKeyboardButton(t("btn_redeem", lang), callback_data="menu:redeem"),
        ],
        [
            InlineKeyboardButton(t("btn_leaderboard", lang), callback_data="menu:leaderboard"),
            InlineKeyboardButton(t("btn_referral", lang), callback_data="menu:referral"),
        ],
        [
            InlineKeyboardButton(t("btn_federation", lang), callback_data="menu:federation"),
            InlineKeyboardButton(f"{t('btn_settings', lang)} ↓", callback_data="menu:settings"),
        ],
    ])


def settings_menu_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_night_mode", lang), callback_data="settings:nightmode"),
            InlineKeyboardButton(t("btn_autopurge", lang), callback_data="settings:autopurge"),
        ],
        [
            InlineKeyboardButton(t("btn_verification", lang), callback_data="settings:verification"),
            InlineKeyboardButton(t("btn_forwards", lang), callback_data="settings:forwards"),
        ],
        [
            InlineKeyboardButton(t("btn_language", lang), callback_data="settings:language"),
            InlineKeyboardButton(t("btn_audit", lang), callback_data="settings:audit"),
        ],
        [InlineKeyboardButton(t("btn_back", lang), callback_data="menu:home")],
    ])


def payment_menu_keyboard(group_id: int, tier: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ Telegram Stars", callback_data=f"pay:stars:{tier}:{group_id}")],
        [InlineKeyboardButton("💳 Card / Apple Pay", callback_data=f"pay:stripe:{tier}:{group_id}")],
        [InlineKeyboardButton("🔗 Crypto (10% off)", callback_data=f"pay:crypto:{tier}:{group_id}")],
    ])


def tier_picker_keyboard(group_id: int) -> InlineKeyboardMarkup:
    rows = []
    for tier_name, tier in TIERS.items():
        if tier_name == "free":
            continue
        rows.append([
            InlineKeyboardButton(
                f"{tier.label} — ${tier.price_usd:.2f}",
                callback_data=f"tier:{tier_name}:{group_id}",
            )
        ])
    return InlineKeyboardMarkup(rows)


def language_picker_keyboard() -> InlineKeyboardMarkup:
    options = [
        ("en", "🇬🇧 English"),
        ("es", "🇪🇸 Español"),
        ("pt", "🇧🇷 Português"),
        ("ar", "🇸🇦 العربية"),
        ("ru", "🇷🇺 Русский"),
        ("ja", "🇯🇵 日本語"),
        ("id", "🇮🇩 Indonesian"),
    ]
    rows = []
    pair: list[InlineKeyboardButton] = []
    for code, label in options:
        pair.append(InlineKeyboardButton(label, callback_data=f"lang:{code}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    return InlineKeyboardMarkup(rows)
