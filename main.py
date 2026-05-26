"""Entry point — wires handlers, jobs, and the webhook HTTP server together."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from aiohttp import web
from telegram import Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters,
)

import database as db
from config import SETTINGS
from handlers import analytics, commands as cmd, moderation, payments, premium

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("bot")


def register_handlers(app: Application) -> None:
    # Commands
    app.add_handler(CommandHandler("start", cmd.cmd_start))
    app.add_handler(CommandHandler("setup", cmd.cmd_setup))
    app.add_handler(CommandHandler("setlog", cmd.cmd_setlog))
    app.add_handler(CommandHandler("pay", payments.cmd_pay))
    app.add_handler(CommandHandler("referral", cmd.cmd_referral))
    app.add_handler(CommandHandler("addword", cmd.cmd_addword))
    app.add_handler(CommandHandler("removeword", cmd.cmd_removeword))
    app.add_handler(CommandHandler("warnings", cmd.cmd_warnings))
    app.add_handler(CommandHandler("resetwarnings", cmd.cmd_resetwarnings))
    app.add_handler(CommandHandler("score", cmd.cmd_score))
    app.add_handler(CommandHandler("stats", cmd.cmd_stats))
    app.add_handler(CommandHandler("setwelcome", cmd.cmd_setwelcome))
    app.add_handler(CommandHandler("setrules", cmd.cmd_setrules))
    app.add_handler(CommandHandler("autopurge", cmd.cmd_autopurge))
    app.add_handler(CommandHandler("broadcast", cmd.cmd_broadcast))
    app.add_handler(CommandHandler("schedule", cmd.cmd_schedule))
    app.add_handler(CommandHandler("schedules", cmd.cmd_schedules))
    app.add_handler(CommandHandler("cancelschedule", cmd.cmd_cancelschedule))
    app.add_handler(CommandHandler("analytics", analytics.cmd_analytics))
    app.add_handler(CommandHandler("blockforwards", cmd.cmd_blockforwards))
    app.add_handler(CommandHandler("whitelistchannel", cmd.cmd_whitelistchannel))
    app.add_handler(CommandHandler("vip", cmd.cmd_vip))
    app.add_handler(CommandHandler("unvip", cmd.cmd_unvip))
    app.add_handler(CommandHandler("nightmode", cmd.cmd_nightmode))
    app.add_handler(CommandHandler("setaccountage", cmd.cmd_setaccountage))
    app.add_handler(CommandHandler("requirephone", cmd.cmd_requirephone))
    app.add_handler(CommandHandler("rep", cmd.cmd_rep))
    app.add_handler(CommandHandler("repthreshold", cmd.cmd_repthreshold))
    app.add_handler(CommandHandler("repleaderboard", cmd.cmd_repleaderboard))
    app.add_handler(CommandHandler("unlock", cmd.cmd_unlock))

    # Callbacks
    app.add_handler(CallbackQueryHandler(moderation.captcha_callback, pattern=r"^captcha:"))
    app.add_handler(CallbackQueryHandler(payments.pay_callback, pattern=r"^pay:"))
    app.add_handler(CallbackQueryHandler(premium.alert_callback, pattern=r"^alert:"))

    # Payments (Stars)
    app.add_handler(PreCheckoutQueryHandler(payments.precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, payments.successful_payment))

    # New members
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, moderation.on_new_members))

    # Everything else
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
            moderation.on_message,
        )
    )


def register_jobs(app: Application) -> None:
    jq = app.job_queue
    jq.run_repeating(premium.scheduler_tick, interval=60, first=10)
    jq.run_repeating(premium.night_mode_tick, interval=60, first=20)
    jq.run_repeating(moderation.score_tick, interval=timedelta(hours=12), first=60)


async def _on_startup(app: Application) -> None:
    await db.init_db()
    if SETTINGS.webhook_url:
        await app.bot.set_webhook(
            url=f"{SETTINGS.webhook_url}/telegram",
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )
        log.info("Webhook set to %s/telegram", SETTINGS.webhook_url)


async def _on_shutdown(app: Application) -> None:
    await db.close_db()


# ---------------- aiohttp HTTP server for webhooks ----------------

async def telegram_webhook(request: web.Request) -> web.Response:
    app: Application = request.app["application"]
    data = await request.json()
    update = Update.de_json(data, app.bot)
    await app.process_update(update)
    return web.Response(text="ok")


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def build_http_app(application: Application) -> web.Application:
    http_app = web.Application()
    http_app["application"] = application
    http_app.router.add_post("/telegram", telegram_webhook)
    http_app.router.add_post("/stripe_webhook", payments.stripe_webhook)
    http_app.router.add_post("/nowpayments_ipn", payments.nowpayments_webhook)
    http_app.router.add_get("/", health)
    http_app.router.add_get("/health", health)
    return http_app


async def amain() -> None:
    application = ApplicationBuilder().token(SETTINGS.bot_token).build()
    register_handlers(application)
    register_jobs(application)

    application.post_init = _on_startup
    application.post_shutdown = _on_shutdown

    await application.initialize()
    await application.start()

    if SETTINGS.webhook_url:
        http_app = build_http_app(application)
        runner = web.AppRunner(http_app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", SETTINGS.port)
        await site.start()
        log.info("HTTP server listening on :%s", SETTINGS.port)
        # Sleep forever
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
            await application.stop()
            await application.shutdown()
    else:
        log.info("No WEBHOOK_URL set — falling back to long polling for local dev.")
        await application.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        try:
            await asyncio.Event().wait()
        finally:
            await application.updater.stop()
            await application.stop()
            await application.shutdown()


if __name__ == "__main__":
    asyncio.run(amain())
