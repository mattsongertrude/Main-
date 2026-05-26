"""Varek — entry point.

Wires the Telegram handlers, background jobs, and the aiohttp HTTP server
that processes Telegram, Stripe, and NOWPayments webhooks.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from aiohttp import web
from telegram import Update, BotCommand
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
from handlers import (
    analytics,
    audit,
    commands as cmd,
    federation,
    fun,
    moderation,
    payments,
    premium,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("varek")


PUBLIC_COMMANDS: list[BotCommand] = [
    BotCommand("start", "Show the Varek welcome menu"),
    BotCommand("setup", "Run the in-group setup wizard"),
    BotCommand("upgrade", "Choose a paid tier"),
    BotCommand("myplan", "Show current tier and renewal"),
    BotCommand("referral", "Your referral link and dashboard"),
    BotCommand("redeem", "Redeem a promo code"),
    BotCommand("sharebot", "Promote Varek in this group"),
    BotCommand("setlang", "Change the bot language"),
    BotCommand("cas", "Toggle CAS spam protection"),
    BotCommand("addword", "Add a banned word"),
    BotCommand("removeword", "Remove a banned word"),
    BotCommand("warnings", "Show warning count for a user"),
    BotCommand("resetwarnings", "Reset warnings for a user"),
    BotCommand("score", "Show score, rep, and badges"),
    BotCommand("stats", "7-day moderation stats"),
    BotCommand("audit", "Toggle audit mode"),
    BotCommand("auditreport", "Show audit-mode summary"),
    BotCommand("setwelcome", "Set the welcome message"),
    BotCommand("setrules", "Set rules sent on join"),
    BotCommand("nightmode", "Configure night mode"),
    BotCommand("blockforwards", "Toggle forward blocking"),
    BotCommand("whitelistchannel", "Whitelist a forward source"),
    BotCommand("setaccountage", "Set min account age"),
    BotCommand("requirephone", "Toggle phone verification"),
    BotCommand("vip", "Make a user VIP"),
    BotCommand("unvip", "Remove VIP"),
    BotCommand("analytics", "7-day group health report"),
    BotCommand("autopurge", "Auto-delete timer"),
    BotCommand("broadcast", "DM every group member"),
    BotCommand("schedule", "Schedule a message"),
    BotCommand("schedules", "List scheduled messages"),
    BotCommand("cancelschedule", "Cancel a scheduled message"),
    BotCommand("rep", "+1 rep to a user"),
    BotCommand("repthreshold", "Set auto-VIP threshold"),
    BotCommand("repleaderboard", "Top-10 reputation"),
    BotCommand("unlock", "Lift lockdown"),
    BotCommand("fedinvite", "Create a federation"),
    BotCommand("fedlink", "Join a federation"),
    BotCommand("fedfedban", "Ban across federation"),
    BotCommand("fedunban", "Unban across federation"),
    BotCommand("fedbans", "List federation bans"),
    BotCommand("fedinfo", "Federation info"),
    BotCommand("daily", "Claim daily rep reward"),
    BotCommand("8ball", "Magic 8 ball"),
    BotCommand("vibe", "Random vibe check"),
    BotCommand("trivia", "Start a trivia round"),
    BotCommand("poll", "Create a poll"),
    BotCommand("closepoll", "Close active poll"),
    BotCommand("wordofday", "Configure word of the day"),
    BotCommand("giveaway", "Start a giveaway"),
]


def register_handlers(app: Application) -> None:
    # Basics
    app.add_handler(CommandHandler("start", cmd.cmd_start))
    app.add_handler(CommandHandler("setup", cmd.cmd_setup))
    app.add_handler(CommandHandler("setlog", cmd.cmd_setlog))
    app.add_handler(CommandHandler("setlang", cmd.cmd_setlang))
    app.add_handler(CommandHandler("cas", cmd.cmd_cas))
    app.add_handler(CommandHandler("referral", cmd.cmd_referral))
    app.add_handler(CommandHandler("sharebot", cmd.cmd_sharebot))
    app.add_handler(CommandHandler("redeem", cmd.cmd_redeem))
    app.add_handler(CommandHandler("gencode", cmd.cmd_gencode))

    # Moderation
    app.add_handler(CommandHandler("addword", cmd.cmd_addword))
    app.add_handler(CommandHandler("removeword", cmd.cmd_removeword))
    app.add_handler(CommandHandler("warnings", cmd.cmd_warnings))
    app.add_handler(CommandHandler("resetwarnings", cmd.cmd_resetwarnings))
    app.add_handler(CommandHandler("score", cmd.cmd_score))
    app.add_handler(CommandHandler("stats", cmd.cmd_stats))

    # Audit
    app.add_handler(CommandHandler("audit", cmd.cmd_audit))
    app.add_handler(CommandHandler("auditreport", audit.auditreport_command))

    # Starter+
    app.add_handler(CommandHandler("setwelcome", cmd.cmd_setwelcome))
    app.add_handler(CommandHandler("setwelcome_autodelete", cmd.cmd_setwelcome_autodelete))
    app.add_handler(CommandHandler("setrules", cmd.cmd_setrules))
    app.add_handler(CommandHandler("nightmode", cmd.cmd_nightmode))
    app.add_handler(CommandHandler("blockforwards", cmd.cmd_blockforwards))
    app.add_handler(CommandHandler("whitelistchannel", cmd.cmd_whitelistchannel))
    app.add_handler(CommandHandler("setaccountage", cmd.cmd_setaccountage))
    app.add_handler(CommandHandler("requirephone", cmd.cmd_requirephone))
    app.add_handler(CommandHandler("vip", cmd.cmd_vip))
    app.add_handler(CommandHandler("unvip", cmd.cmd_unvip))
    app.add_handler(CommandHandler("analytics", analytics.cmd_analytics))

    # Pro
    app.add_handler(CommandHandler("autopurge", cmd.cmd_autopurge))
    app.add_handler(CommandHandler("broadcast", cmd.cmd_broadcast))
    app.add_handler(CommandHandler("schedule", cmd.cmd_schedule))
    app.add_handler(CommandHandler("schedules", cmd.cmd_schedules))
    app.add_handler(CommandHandler("cancelschedule", cmd.cmd_cancelschedule))
    app.add_handler(CommandHandler("rep", cmd.cmd_rep))
    app.add_handler(CommandHandler("repthreshold", cmd.cmd_repthreshold))
    app.add_handler(CommandHandler("repleaderboard", cmd.cmd_repleaderboard))
    app.add_handler(CommandHandler("unlock", cmd.cmd_unlock))

    # Federation
    app.add_handler(CommandHandler("fedinvite", federation.fedinvite_command))
    app.add_handler(CommandHandler("fedlink", federation.fedlink_command))
    app.add_handler(CommandHandler("fedfedban", federation.fedfedban_command))
    app.add_handler(CommandHandler("fedunban", federation.fedunban_command))
    app.add_handler(CommandHandler("fedbans", federation.fedbans_command))
    app.add_handler(CommandHandler("fedinfo", federation.fedinfo_command))

    # Fun (Pro)
    app.add_handler(CommandHandler("daily", fun.daily_command))
    app.add_handler(CommandHandler("8ball", fun.eightball_command))
    app.add_handler(CommandHandler("vibe", fun.vibe_command))
    app.add_handler(CommandHandler("trivia", fun.trivia_command))
    app.add_handler(CommandHandler("poll", fun.poll_command))
    app.add_handler(CommandHandler("closepoll", fun.closepoll_command))
    app.add_handler(CommandHandler("wordofday", fun.wordofday_command))
    app.add_handler(CommandHandler("giveaway", fun.giveaway_command))

    # Payments
    app.add_handler(CommandHandler("upgrade", payments.cmd_upgrade))
    app.add_handler(CommandHandler("pay", payments.cmd_upgrade))  # alias
    app.add_handler(CommandHandler("myplan", payments.cmd_myplan))
    app.add_handler(CommandHandler("cancel", payments.cmd_cancel))

    # Callback queries
    app.add_handler(CallbackQueryHandler(moderation.captcha_callback, pattern=r"^captcha:"))
    app.add_handler(CallbackQueryHandler(payments.tier_callback, pattern=r"^tier:"))
    app.add_handler(CallbackQueryHandler(payments.pay_callback, pattern=r"^pay:"))
    app.add_handler(CallbackQueryHandler(premium.alert_callback, pattern=r"^alert:"))
    app.add_handler(CallbackQueryHandler(fun.trivia_callback, pattern=r"^trivia:"))
    app.add_handler(CallbackQueryHandler(fun.poll_callback, pattern=r"^poll:"))
    app.add_handler(CallbackQueryHandler(fun.giveaway_callback, pattern=r"^giveaway:"))
    app.add_handler(CallbackQueryHandler(cmd.menu_callback, pattern=r"^menu:"))
    app.add_handler(CallbackQueryHandler(cmd.settings_callback, pattern=r"^settings:"))
    app.add_handler(CallbackQueryHandler(cmd.language_callback, pattern=r"^lang:"))

    # Telegram payments
    app.add_handler(PreCheckoutQueryHandler(payments.precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, payments.successful_payment))

    # New members + message stream
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, moderation.on_new_members))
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
    jq.run_repeating(fun.poll_tick, interval=300, first=30)
    jq.run_repeating(fun.giveaway_tick, interval=300, first=40)
    jq.run_repeating(fun.wordofday_tick, interval=60, first=50)
    jq.run_repeating(fun.weekly_mvp_tick, interval=300, first=60)


async def _on_startup(app: Application) -> None:
    await db.init_db()
    try:
        await app.bot.set_my_commands(PUBLIC_COMMANDS)
    except Exception as exc:
        log.warning("Could not set bot commands: %s", exc)
    if SETTINGS.webhook_url:
        await app.bot.set_webhook(
            url=f"{SETTINGS.webhook_url}/telegram",
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )
        log.info("Webhook set to %s/telegram", SETTINGS.webhook_url)


async def _on_shutdown(app: Application) -> None:
    await db.close_db()


# ---------------- HTTP server (webhooks) ----------------

async def telegram_webhook(request: web.Request) -> web.Response:
    app: Application = request.app["application"]
    try:
        data = await request.json()
    except Exception:
        return web.Response(status=400, text="bad json")
    update = Update.de_json(data, app.bot)
    await app.process_update(update)
    return web.Response(text="ok")


async def health(request: web.Request) -> web.Response:
    return web.Response(text="Varek standing watch.")


async def payment_ok_page(request: web.Request) -> web.Response:
    return web.Response(
        text="✅ Payment received. Return to Telegram — Varek has upgraded your group.",
        content_type="text/plain",
    )


async def payment_cancel_page(request: web.Request) -> web.Response:
    return web.Response(
        text="❌ Payment cancelled. Return to Telegram any time to try again.",
        content_type="text/plain",
    )


def build_http_app(application: Application) -> web.Application:
    http_app = web.Application()
    http_app["application"] = application
    http_app.router.add_post("/telegram", telegram_webhook)
    http_app.router.add_post("/stripe_webhook", payments.stripe_webhook)
    http_app.router.add_post("/nowpayments_ipn", payments.nowpayments_webhook)
    http_app.router.add_get("/", health)
    http_app.router.add_get("/health", health)
    http_app.router.add_get("/payment_ok", payment_ok_page)
    http_app.router.add_get("/payment_cancel", payment_cancel_page)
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
        log.info("Varek HTTP listening on :%s", SETTINGS.port)
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
            await application.stop()
            await application.shutdown()
    else:
        log.info("No WEBHOOK_URL set — Varek running in long-polling mode (dev).")
        await application.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        try:
            await asyncio.Event().wait()
        finally:
            await application.updater.stop()
            await application.stop()
            await application.shutdown()


if __name__ == "__main__":
    asyncio.run(amain())
