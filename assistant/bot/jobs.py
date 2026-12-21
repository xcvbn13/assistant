"""Scheduled background jobs: git poll, GC, morning call, nightly scraper, alerts, weekly security."""

import asyncio
import gc
import json
import logging
from datetime import datetime

from telegram.ext import ContextTypes

from assistant.bot.helpers import alert_state_file, get_config, log_error
from assistant.config import get_timezone
from assistant.dev.git import check_all_repos
from assistant.finance import intelligence, nightly
from assistant.ops import security

logger = logging.getLogger(__name__)

_NIGHTLY_RUNNING = False


async def gc_job(context: ContextTypes.DEFAULT_TYPE):
    collected = gc.collect()
    if collected > 0:
        logger.info("GC: collected %d objects", collected)


async def morning_call_job(context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    stock_cfg = cfg.get("stock", {})
    if not stock_cfg.get("morning_call", {}).get("enabled", True):
        return
    try:
        data = await asyncio.to_thread(intelligence.morning_advice, cfg)
        text = data.get("text") or "⚠️ Morning call kosong."
        await context.bot.send_message(chat_id=cfg["bot"]["owner_id"], text=text[:4000])
        logger.info("Morning call terkirim")
    except Exception as e:
        log_error(cfg, "morning_call", e)


async def nightly_scrape_job(context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    global _NIGHTLY_RUNNING
    if _NIGHTLY_RUNNING:
        return
    nightly_cfg = cfg.get("stock", {}).get("nightly", {})
    if not nightly_cfg.get("enabled", True):
        return
    now = datetime.now(get_timezone(cfg))
    if not nightly.in_window(now, nightly_cfg.get("start", "23:00"), nightly_cfg.get("end", "04:00")):
        return
    _NIGHTLY_RUNNING = True
    try:
        res = await asyncio.to_thread(nightly.run_window, cfg, now)
        logger.info("Nightly scrape: %s", res)
    except Exception as e:
        log_error(cfg, "nightly_scrape", e)
    finally:
        _NIGHTLY_RUNNING = False


async def alert_check_job(context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    alert_cfg = cfg.get("stock", {}).get("alert_check", {})
    if not alert_cfg.get("enabled", True):
        return
    try:
        data = await asyncio.to_thread(intelligence.watchlist_alerts, cfg, True)
        alerts = data.get("alerts", [])
        active = {f"{a['ticker']}:{a['alert_type']}" for a in alerts}
        state_file = alert_state_file(cfg)
        try:
            previous = set(json.loads(state_file.read_text())) if state_file.exists() else set()
        except Exception:
            previous = set()
        new_alerts = [a for a in alerts if f"{a['ticker']}:{a['alert_type']}" not in previous]
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(sorted(active)))
        if new_alerts:
            lines = ["🔔 *Watchlist Alert:*"]
            for a in new_alerts:
                lines.append(
                    f"• *{a['ticker']}* {a['alert_type']} — Rp {a['current_price']:,.0f} "
                    f"(trigger Rp {a['alert_price']:,.0f})"
                )
            await context.bot.send_message(chat_id=cfg["bot"]["owner_id"], text="\n".join(lines))
    except Exception as e:
        log_error(cfg, "alert_check", e)


async def weekly_security_job(context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    sec = cfg.get("security", {})
    if not sec.get("enabled", True):
        return
    now = datetime.now(get_timezone(cfg))
    day_map = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
               "friday": 4, "saturday": 5, "sunday": 6}
    target = day_map.get(str(sec.get("day", "sunday")).lower(), 6)
    if now.weekday() != target:
        return
    try:
        report = await asyncio.to_thread(security.build_report, cfg)
        try:
            png = await asyncio.to_thread(security.render_table_png, report)
            await context.bot.send_photo(
                chat_id=cfg["bot"]["owner_id"], photo=png,
                caption=f"🔐 Laporan Keamanan Server — {report['hostname']} ({report['days']} hari)",
            )
        except Exception as render_err:
            logger.warning("render png gagal: %s", render_err)
            text = security.format_text(report)
            await context.bot.send_message(chat_id=cfg["bot"]["owner_id"], text=f"```\n{text}\n```")
    except Exception as e:
        log_error(cfg, "weekly_security", e)


async def git_poll_job(context: ContextTypes.DEFAULT_TYPE):
    """Job periodik: periksa perubahan git (hanya log, tidak kirim ke Telegram)."""
    cfg = get_config(context)
    try:
        results = await check_all_repos(cfg)
        if results:
            for line in results:
                logger.info("Git poll: %s", line)
    except Exception as e:
        log_error(cfg, "git_poll", e)
