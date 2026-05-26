"""Varek — federation system.

Federations let multiple groups share a ban list. Banning a user in any
federated group bans them across every linked group within ~5 seconds via
the in-process sync function.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

import database as db
from config import SETTINGS
from i18n import t
from handlers.ui import send, send_to_chat


def _target_from_message(update: Update) -> int | None:
    msg = update.effective_message
    if not msg:
        return None
    if msg.reply_to_message and msg.reply_to_message.from_user:
        return msg.reply_to_message.from_user.id
    if msg.entities:
        for ent in msg.entities:
            if ent.type == "text_mention" and ent.user:
                return ent.user.id
    args = (update.message.text or "").split()[1:]
    for arg in args:
        if arg.startswith("@"):
            continue
        try:
            return int(arg)
        except ValueError:
            continue
    return None


async def fedinvite_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user or chat.type == "private":
        return
    args = context.args or []
    name = " ".join(args).strip() or f"{chat.title or chat.id} federation"
    fed = await db.create_federation(name, user.id)
    await db.link_group_to_federation(fed["federation_id"], chat.id)
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    text = t("fed_created", lang=lang, name=fed["name"], token=fed["invite_token"])
    await send(update.effective_message, text, chat.id)


async def fedlink_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type == "private":
        return
    args = context.args or []
    if not args:
        await send(update.effective_message, "Usage: /fedlink <invite_token>", chat.id)
        return
    token = args[0].strip()
    if token.startswith("http"):
        token = token.rsplit("/", 1)[-1]
    fed = await db.get_federation_by_token(token)
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not fed:
        await send(update.effective_message, t("fed_invalid_token", lang=lang), chat.id)
        return
    await db.link_group_to_federation(fed["federation_id"], chat.id)
    await send(update.effective_message, t("fed_joined", lang=lang, name=fed["name"]), chat.id)


async def fedfedban_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or chat.type == "private" or not user or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not group or not group.get("federation_id"):
        await send(msg, t("fed_not_in", lang=lang), chat.id)
        return
    target = _target_from_message(update)
    if not target:
        await send(msg, "Reply to a user or include their numeric ID with /fedfedban.", chat.id)
        return
    args = context.args or []
    args_filtered = [a for a in args if not a.startswith("@") and not a.lstrip("-").isdigit()]
    reason = " ".join(args_filtered).strip() or "federation ban"

    federation_id = group["federation_id"]
    await db.add_federation_ban(federation_id, target, reason, user.id)

    group_ids = await db.federation_groups_list(federation_id)
    fed = await db.get_federation(federation_id)
    source_name = chat.title or str(chat.id)
    for gid in group_ids:
        try:
            await context.bot.ban_chat_member(gid, target)
        except TelegramError:
            pass
        if gid != chat.id:
            announce = t(
                "fed_ban_announce",
                lang=(await db.get_group(gid) or {}).get("language", "en"),
                user_id=target,
                group=source_name,
                reason=reason,
            )
            try:
                await send_to_chat(context.bot, gid, announce, gid)
            except TelegramError:
                pass
        await asyncio.sleep(0.05)

    await send(msg, f"⛔ User {target} banned across the federation '{fed['name']}'.", chat.id)


async def fedunban_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not group or not group.get("federation_id"):
        await send(msg, t("fed_not_in", lang=lang), chat.id)
        return
    target = _target_from_message(update)
    if not target:
        await send(msg, "Reply to a user or include their numeric ID.", chat.id)
        return
    federation_id = group["federation_id"]
    await db.remove_federation_ban(federation_id, target)
    for gid in await db.federation_groups_list(federation_id):
        try:
            await context.bot.unban_chat_member(gid, target, only_if_banned=True)
        except TelegramError:
            pass
        await asyncio.sleep(0.05)
    await send(msg, t("fed_unban_done", lang=lang, user_id=target), chat.id)


async def fedbans_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not group or not group.get("federation_id"):
        await send(msg, t("fed_not_in", lang=lang), chat.id)
        return
    bans = await db.federation_bans_list(group["federation_id"])
    if not bans:
        await send(msg, t("fed_bans_empty", lang=lang), chat.id)
        return
    lines = ["🔗 Federation bans:"]
    for b in bans[:30]:
        ts = b["timestamp"][:19].replace("T", " ")
        lines.append(f"• {b['user_id']} — {b['reason']} ({ts})")
    await send(msg, "\n".join(lines), chat.id)


async def fedinfo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type == "private" or not msg:
        return
    group = await db.get_group(chat.id)
    lang = (group or {}).get("language", "en")
    if not group or not group.get("federation_id"):
        await send(msg, t("fed_not_in", lang=lang), chat.id)
        return
    fed = await db.get_federation(group["federation_id"])
    groups = await db.federation_groups_list(group["federation_id"])
    bans = await db.federation_bans_list(group["federation_id"])
    text = t(
        "fed_info",
        lang=lang,
        name=fed["name"],
        owner_id=fed["owner_id"],
        count=len(groups),
        bans=len(bans),
    )
    await send(msg, text, chat.id)


async def enforce_federation_bans_on_join(context: ContextTypes.DEFAULT_TYPE,
                                          chat_id: int, user_id: int) -> bool:
    """If the joining user is banned in this group's federation, ban them immediately.

    Returns True if a ban was applied.
    """
    group = await db.get_group(chat_id)
    if not group or not group.get("federation_id"):
        return False
    if await db.is_user_fedbanned(group["federation_id"], user_id):
        try:
            await context.bot.ban_chat_member(chat_id, user_id)
            await db.add_log(chat_id, "fedban_sync", user_id, "federation ban applied on join")
            return True
        except TelegramError:
            return False
    return False
