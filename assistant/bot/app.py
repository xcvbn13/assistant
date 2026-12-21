"""Application bootstrap: register Telegram handlers and scheduled jobs."""

from datetime import time

from telegram.ext import Application, CommandHandler, MessageHandler, filters

from assistant.bot import jobs
from assistant.bot.handlers import chat, dev, finance, server
from assistant.bot.helpers import OwnerFilter
from assistant.config import get_timezone


def build_application(config: dict) -> Application:
    """Bangun dan konfigurasi aplikasi Telegram bot."""
    app = Application.builder().token(config["bot"]["token"]).build()
    app.bot_data["config"] = config

    owner_filter = OwnerFilter(config["bot"]["owner_id"])
    commands = {
        "start": chat.start,
        "help": chat.help_cmd,
        "reset": chat.cmd_reset,
        # Dev & bot
        "clone": dev.cmd_clone,
        "scan": dev.cmd_scan,
        "status": dev.cmd_status,
        "whats_new": dev.cmd_whats_new,
        "models": dev.cmd_models,
        "model": dev.cmd_model,
        "variant": dev.cmd_variant,
        "prompt_on": dev.cmd_prompt_on,
        "prompt_off": dev.cmd_prompt_off,
        "bot_stats": dev.cmd_bot_stats,
        # Finance
        "saham": finance.cmd_saham,
        "sinyal": finance.cmd_sinyal,
        "pantau": finance.cmd_pantau,
        "berita": finance.cmd_berita,
        "update": finance.cmd_update,
        "emiten": finance.cmd_emiten,
        "corpact": finance.cmd_corpact,
        "riset": finance.cmd_riset,
        "fundamental": finance.cmd_fundamental,
        "earnings": finance.cmd_earnings,
        "sentimen": finance.cmd_sentimen,
        "insider": finance.cmd_insider,
        "kalender": finance.cmd_kalender,
        "morning": finance.cmd_morning,
        "portfolio": finance.cmd_portfolio,
        # Server ops
        "health": server.cmd_health,
        "docker": server.cmd_docker,
        "logs": server.cmd_logs,
        "services": server.cmd_services,
        "ssl": server.cmd_ssl,
        "uptime": server.cmd_uptime,
        "security": server.cmd_security,
    }
    for name, handler in commands.items():
        app.add_handler(CommandHandler(name, handler, filters=owner_filter))

    app.add_handler(MessageHandler(filters.TEXT & owner_filter & ~filters.COMMAND, chat.handle_text))
    app.add_handler(MessageHandler(filters.VOICE & owner_filter, chat.handle_voice))
    app.add_error_handler(chat.error_handler)

    interval = config["git"]["poll_interval_minutes"] * 60
    app.job_queue.run_repeating(jobs.git_poll_job, interval=interval, first=30)
    app.job_queue.run_repeating(jobs.gc_job, interval=600, first=300)

    tz = get_timezone(config)

    morning_cfg = config.get("stock", {}).get("morning_call", {})
    if morning_cfg.get("enabled", True):
        app.job_queue.run_daily(
            jobs.morning_call_job,
            time=time(int(morning_cfg.get("hour", 8)), int(morning_cfg.get("minute", 0)), tzinfo=tz),
        )

    nightly_cfg = config.get("stock", {}).get("nightly", {})
    if nightly_cfg.get("enabled", True):
        app.job_queue.run_repeating(jobs.nightly_scrape_job, interval=900, first=20)

    alert_cfg = config.get("stock", {}).get("alert_check", {})
    if alert_cfg.get("enabled", True):
        app.job_queue.run_repeating(
            jobs.alert_check_job,
            interval=int(alert_cfg.get("interval_minutes", 60)) * 60,
            first=120,
        )

    sec_cfg = config.get("security", {})
    if sec_cfg.get("enabled", True):
        app.job_queue.run_daily(
            jobs.weekly_security_job,
            time=time(int(sec_cfg.get("hour", 7)), int(sec_cfg.get("minute", 0)), tzinfo=tz),
        )

    return app
