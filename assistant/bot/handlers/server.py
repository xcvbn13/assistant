"""Server operations commands: health, Docker, logs, services, SSL, uptime, security."""

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from assistant.bot.helpers import _edit_or_send, get_config, log_error
from assistant.ops import formatters as ops_fmt
from assistant.ops import security, server

logger = logging.getLogger(__name__)


async def cmd_health(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    msg = await update.message.reply_text("🖥️ Cek kesehatan server...")
    try:
        data = await asyncio.to_thread(server.server_health)
        await _edit_or_send(update, msg, ops_fmt.format_health(data))
    except Exception as e:
        log_error(cfg, "health", e)
        await _edit_or_send(update, msg, f"❌ Gagal cek health: {e}")


async def cmd_docker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    args = context.args or []
    action = args[0].lower() if args else "list"
    container = None
    lines = 50
    if action == "logs":
        if len(args) < 2:
            await update.message.reply_text("Penggunaan: `/docker logs <container> [baris]`")
            return
        container = args[1]
        if len(args) >= 3 and args[2].isdigit():
            lines = int(args[2])
    elif action in ("start", "stop", "restart", "inspect"):
        if len(args) < 2:
            await update.message.reply_text(f"Penggunaan: `/docker {action} <container>`")
            return
        container = args[1]
    elif action != "list":
        await update.message.reply_text("Penggunaan: `/docker [list|logs|start|stop|restart|inspect] ...`")
        return
    msg = await update.message.reply_text(f"🐳 Docker {action}...")
    try:
        res = await asyncio.to_thread(server.docker_manager, action, container, lines)
        await _edit_or_send(update, msg, ops_fmt.format_docker(res))
    except Exception as e:
        log_error(cfg, "docker", e)
        await _edit_or_send(update, msg, f"❌ Docker error: {e}")


async def cmd_logs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    args = context.args or []
    unit = None
    keyword = None
    lines = 100
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-e", "--grep") and i + 1 < len(args):
            keyword = args[i + 1]
            i += 2
            continue
        if a.isdigit():
            lines = int(a)
        elif unit is None:
            unit = a
        i += 1
    msg = await update.message.reply_text("📜 Menganalisis log...")
    try:
        res = await asyncio.to_thread(server.log_analyzer, unit, lines, "1h", keyword, None)
        await _edit_or_send(update, msg, ops_fmt.format_logs(res))
    except Exception as e:
        log_error(cfg, "logs", e)
        await _edit_or_send(update, msg, f"❌ Gagal analisis log: {e}")


async def cmd_services(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    args = context.args or []
    action = args[0].lower() if args else ""
    if action in ("start", "stop", "restart", "reload") and len(args) >= 2:
        msg = await update.message.reply_text(f"⚙️ {action} {args[1]}...")
        try:
            res = await asyncio.to_thread(server.service_action, args[1], action)
            text = f"✅ Service {action} `{args[1]}` berhasil." if res.get("ok") else f"❌ Gagal: {res.get('error')}"
            await _edit_or_send(update, msg, text)
        except Exception as e:
            log_error(cfg, "service_action", e)
            await _edit_or_send(update, msg, f"❌ {e}")
        return
    list_all = action == "all"
    name = None if list_all or not args else args[0]
    msg = await update.message.reply_text("⚙️ Cek service...")
    try:
        res = await asyncio.to_thread(server.service_monitor, name, list_all, cfg)
        await _edit_or_send(update, msg, ops_fmt.format_services(res))
    except Exception as e:
        log_error(cfg, "services", e)
        await _edit_or_send(update, msg, f"❌ Gagal cek service: {e}")


async def cmd_ssl(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    domains = None
    if context.args:
        domains = [d.strip() for d in ",".join(context.args).split(",") if d.strip()]
    msg = await update.message.reply_text("🔒 Cek sertifikat SSL...")
    try:
        res = await asyncio.to_thread(server.ssl_monitor, cfg, domains)
        await _edit_or_send(update, msg, ops_fmt.format_ssl(res))
    except Exception as e:
        log_error(cfg, "ssl", e)
        await _edit_or_send(update, msg, f"❌ SSL error: {e}")


async def cmd_uptime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    msg = await update.message.reply_text("⏱️ Cek uptime...")
    try:
        res = await asyncio.to_thread(server.uptime_monitor, cfg)
        await _edit_or_send(update, msg, ops_fmt.format_uptime(res))
    except Exception as e:
        log_error(cfg, "uptime", e)
        await _edit_or_send(update, msg, f"❌ Uptime error: {e}")


async def cmd_security(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    as_text = bool(context.args and context.args[0].lower() == "text")
    msg = await update.message.reply_text("🔐 Menyusun laporan keamanan...")
    try:
        report = await asyncio.to_thread(security.build_report, cfg)
        if not as_text:
            try:
                png = await asyncio.to_thread(security.render_table_png, report)
                await msg.edit_text("🔐 Laporan keamanan siap.")
                await update.message.reply_photo(
                    photo=png,
                    caption=f"🔐 Laporan Keamanan Server — {report['hostname']} ({report['days']} hari)",
                )
                return
            except Exception as render_err:
                logger.warning("render security png: %s", render_err)
        text = security.format_text(report)
        await _edit_or_send(update, msg, f"```\n{text}\n```")
    except Exception as e:
        log_error(cfg, "security", e)
        await _edit_or_send(update, msg, f"❌ Gagal buat laporan: {e}")
