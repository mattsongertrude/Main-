"""Varek — localisation loader and translation helpers.

All bot strings are referenced by key; the actual text comes from
`locales/<lang>.json`. Falls back to English when a key is missing.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from config import SETTINGS, SUPPORTED_LANGUAGES

log = logging.getLogger("varek.i18n")

_LOCALES: dict[str, dict[str, str]] = {}
_LOCALES_DIR = Path(__file__).parent / "locales"


def _load_all() -> None:
    for code in SUPPORTED_LANGUAGES:
        path = _LOCALES_DIR / f"{code}.json"
        try:
            with open(path, "r", encoding="utf-8") as f:
                _LOCALES[code] = json.load(f)
        except FileNotFoundError:
            log.warning("Locale %s missing at %s", code, path)
        except json.JSONDecodeError as exc:
            log.error("Locale %s invalid JSON: %s", code, exc)


_load_all()


def t(key: str, lang: str | None = None, **fmt) -> str:
    """Translate `key` into `lang`, formatting with `fmt` variables.

    Falls back to English, then to the raw key, so a missing string never
    raises — Varek keeps speaking even when a locale is incomplete.
    """
    lang = (lang or SETTINGS.default_language).lower()
    if lang not in _LOCALES:
        lang = "en"
    text = _LOCALES.get(lang, {}).get(key)
    if text is None:
        text = _LOCALES.get("en", {}).get(key, key)
    try:
        return text.format(**fmt) if fmt else text
    except (KeyError, IndexError, ValueError):
        return text


def supported_codes() -> list[str]:
    return list(_LOCALES.keys())


def footer(bot_username: str, ref_code: str, lang: str = "en") -> str:
    return t("footer", lang=lang, bot_username=bot_username, ref_code=ref_code)


def with_footer(body: str, bot_username: str, ref_code: str, lang: str = "en") -> str:
    """Append the standard Varek footer to every outgoing message."""
    return f"{body}\n\n{footer(bot_username, ref_code, lang)}"
