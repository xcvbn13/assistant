"""Telegram Bot: menerima pesan, memproses tugas, membalas dengan ringkasan + file rencana."""

import asyncio
import json
import logging
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from config_loader import load_config
from githook import (
    check_all_repos,
    clone_repo,
    extract_branch_from_message,
    extract_url_from_message,
    is_clone_request,
)
from scanner import scan_all_projects
from thinker import think

logger = logging.getLogger(__name__)

CONFIG = load_config()
OWNER_ID = CONFIG["bot"]["owner_id"]
TOKEN = CONFIG["bot"]["token"]

LOGS_DIR = Path(CONFIG["paths"]["logs_dir"]).expanduser()
MESSAGES_LOG = LOGS_DIR / "messages"
ERRORS_LOG = LOGS_DIR / "errors"


class OwnerFilter(filters.UpdateFilter):
    """Filter: hanya pemilik bot yang bisa berinteraksi."""

    def filter(self, update: Update) -> bool:
        if update.effective_user is None:
            return False
        return update.effective_user.id == OWNER_ID


owner_filter = OwnerFilter()


def log_message(update: Update, task: str | None = None, response: str | None = None, plan_path: str | None = None):
    """Catat pesan masuk ke JSON log."""
    MESSAGES_LOG.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).astimezone()

    entry = {
        "timestamp": now.isoformat(),
        "user_id": update.effective_user.id if update.effective_user else 0,
        "username": update.effective_user.username if update.effective_user else "",
        "chat_id": update.effective_chat.id if update.effective_chat else 0,
        "type": "text",
        "message": task or update.message.text if update.message else "",
        "response_summary": response,
        "plan_file": plan_path,
    }

    if update.message and update.message.voice:
        entry["type"] = "voice"
        entry["voice_file_id"] = update.message.voice.file_id
        entry["voice_duration"] = update.message.voice.duration

    log_file = MESSAGES_LOG / f"{now:%Y-%m-%d}.jsonl"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_error(context: str, error: Exception):
    """Catat error ke log."""
    ERRORS_LOG.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).astimezone()

    entry = {
        "timestamp": now.isoformat(),
        "context": context,
        "error": str(error),
        "type": type(error).__name__,
    }

    log_file = ERRORS_LOG / f"{now:%Y-%m-%d}.jsonl"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 **Asisten Pribadi** siap.\n\n"
        "Kirim tugas pemrograman sebagai teks atau voice note.\n"
        "Aku akan menganalisis dan membuat rencana implementasi.\n\n"
        "Perintah:\n"
        "/clone `<url>` [branch] — Clone repo (opsional: branch tujuan)\n"
        "/scan — Pindai ulang semua proyek\n"
        "/status — Status repositori\n"
        "/help — Bantuan"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "**Cara menggunakan:**\n\n"
        "1. Clone proyek via Telegram:\n"
        "   `/clone https://github.com/user/repo`\n"
        "   `/clone https://github.com/user/repo main`\n"
        "   atau kirim \"clone repo dari link ... main\"\n"
        "2. Kirim pesan teks atau voice note berisi tugas\n"
        "3. Bot akan menganalisis dan membuat rencana\n"
        "4. Rencana dikirim sebagai teks + file markdown\n\n"
        "**Perintah:**\n"
        "/clone `<url>` [branch] — Clone repo\n"
        "/scan — Pindai ulang semua proyek\n"
        "/status — Status repositori\n\n"
        "**Sinkronisasi ke laptop:**\n"
        "Jalankan `./sync.sh` untuk rsync plans/ ke laptop via Tailscale"
    )


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("🔍 Memindai semua proyek...")
    results = await asyncio.to_thread(scan_all_projects, CONFIG)
    text = "**Hasil Pemindaian:**\n\n" + "\n".join(results)
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("📡 Memeriksa status repositori...")
    results = await check_all_repos(CONFIG)
    if results:
        text = "**Status Repositori:**\n\n" + "\n\n".join(results)
    else:
        text = "✅ Tidak ada perubahan di semua repositori."
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


async def handle_clone(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str, target_branch: str | None = None):
    msg = url
    if target_branch:
        msg += f"\nbranch: `{target_branch}`"
    status_msg = await update.message.reply_text(f"📦 Meng-clone...\n`{msg}`")
    try:
        result = await clone_repo(url, CONFIG, target_branch)
    except Exception as e:
        log_error("clone", e)
        result = f"❌ Gagal clone:\n```\n{e}\n```"
    try:
        await status_msg.edit_text(result)
    except Exception:
        await update.message.reply_text(result)
    log_message(update, task=f"[clone] {url}", response=result)


async def cmd_clone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Penggunaan: `/clone <url> [branch]`\n"
            "Contoh:\n"
            "  `/clone https://github.com/user/repo.git`\n"
            "  `/clone git@github.com:user/repo.git main`\n"
            "  `/clone https://github.com/user/repo.git --branch develop`\n\n"
            "Atau kirim pesan biasa:\n"
            "\"clone repo dari link https://github.com/user/repo main\""
        )
        return
    url = context.args[0]
    branch = None
    if "--branch" in context.args or "-b" in context.args:
        try:
            idx = context.args.index("--branch") if "--branch" in context.args else context.args.index("-b")
            branch = context.args[idx + 1]
        except (ValueError, IndexError):
            pass
    elif len(context.args) >= 2:
        branch = context.args[1]

    await handle_clone(update, context, url, branch)


async def process_and_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, task: str):
    """Proses task, kirim balasan."""
    status_msg = await update.message.reply_text("⏳ Menganalisis tugas Anda...")

    try:
        summary, plan_path = await asyncio.to_thread(think, task, CONFIG)
    except Exception as e:
        log_error("process_task", e)
        await status_msg.edit_text(f"❌ Gagal memproses tugas:\n```\n{e}\n```")
        return

    if plan_path is None:
        await status_msg.edit_text(summary)
        log_message(update, task=task, response=summary, plan_path=None)
        return

    await status_msg.edit_text(summary)

    try:
        await update.message.reply_document(
            document=open(plan_path, "rb"),
            filename=plan_path.name,
            caption="📄 Rencana implementasi",
        )
    except Exception as e:
        log_error("send_document", e)
        await update.message.reply_text(f"📄 Rencana disimpan di: `{plan_path}`")

    log_message(update, task=task, response=summary, plan_path=str(plan_path))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    if not text:
        return

    if is_clone_request(text):
        url = extract_url_from_message(text)
        if url:
            branch = extract_branch_from_message(text)
            await handle_clone(update, context, url, branch)
            return

    await process_and_reply(update, context, text)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.voice:
        return

    voice = update.message.voice
    file_unique_id = voice.file_unique_id

    status_msg = await update.message.reply_text("🎙️ Mendownload voice note...")

    try:
        tg_file = await context.bot.get_file(voice.file_id)
        ogg_path = Path(tempfile.gettempdir()) / f"asst_voice_{file_unique_id}.ogg"
        await tg_file.download_to_drive(str(ogg_path))
    except Exception as e:
        log_error("download_voice", e)
        await status_msg.edit_text("❌ Gagal mendownload voice note.")
        return

    stt_cfg = CONFIG.get("stt", {})
    if not stt_cfg.get("enabled", False):
        await status_msg.edit_text(
            "⚠️ Transkripsi suara tidak diaktifkan.\n"
            "Mohon kirim ulang tugas dalam bentuk teks."
        )
        return

    await status_msg.edit_text("🎙️ Mentranskripsi suara...")

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        await status_msg.edit_text(
            "⚠️ `faster-whisper` tidak terinstal.\n"
            "Install dengan: `pip install faster-whisper`\n"
            "Mohon kirim ulang dalam bentuk teks."
        )
        return

    wav_path = Path(tempfile.gettempdir()) / f"asst_voice_{file_unique_id}.wav"

    try:
        ffmpeg_result = subprocess.run(
            [
                "ffmpeg",
                "-i",
                str(ogg_path),
                "-ar",
                "16000",
                "-ac",
                "1",
                str(wav_path),
                "-y",
                "-loglevel",
                "error",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if ffmpeg_result.returncode != 0:
            await status_msg.edit_text("❌ Gagal konversi audio (ffmpeg error).")
            return
    except FileNotFoundError:
        await status_msg.edit_text("❌ `ffmpeg` tidak terinstal. Install: `sudo pacman -S ffmpeg`")
        return
    except subprocess.TimeoutExpired:
        await status_msg.edit_text("❌ Timeout saat konversi audio.")
        return

    await status_msg.edit_text("🔊 Mentranskripsi...")

    try:
        model = WhisperModel(stt_cfg.get("model_size", "tiny"), device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(wav_path), language=stt_cfg.get("language", "id"))
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
    except Exception as e:
        log_error("transcribe", e)
        await status_msg.edit_text(f"❌ Gagal transkripsi: {e}\nMohon kirim ulang dalam teks.")
        return
    finally:
        try:
            ogg_path.unlink(missing_ok=True)
            wav_path.unlink(missing_ok=True)
        except Exception:
            pass

    if not text:
        await status_msg.edit_text("⚠️ Tidak ada teks yang terdeteksi dari voice note. Mohon kirim teks.")
        return

    await status_msg.edit_text(f"✅ Terdeteksi: _{text[:200]}{'...' if len(text) > 200 else ''}_")

    await process_and_reply(update, context, text)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Exception saat menangani update: %s", context.error, exc_info=context.error)
    log_error("global_handler", context.error)


async def git_poll_job(context: ContextTypes.DEFAULT_TYPE):
    """Job periodik: periksa perubahan git."""
    try:
        results = await check_all_repos(CONFIG)
        if results:
            for line in results:
                logger.info("Git poll: %s", line)
            if CONFIG["bot"]["owner_id"]:
                try:
                    await context.bot.send_message(
                        chat_id=CONFIG["bot"]["owner_id"],
                        text="📡 **Git Poll:**\n\n" + "\n\n".join(results),
                    )
                except Exception:
                    pass
    except Exception as e:
        log_error("git_poll", e)


def build_application() -> Application:
    """Bangun dan konfigurasi aplikasi Telegram bot."""
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start, filters=owner_filter))
    app.add_handler(CommandHandler("help", help_cmd, filters=owner_filter))
    app.add_handler(CommandHandler("clone", cmd_clone, filters=owner_filter))
    app.add_handler(CommandHandler("scan", cmd_scan, filters=owner_filter))
    app.add_handler(CommandHandler("status", cmd_status, filters=owner_filter))
    app.add_handler(MessageHandler(filters.TEXT & owner_filter & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.VOICE & owner_filter, handle_voice))
    app.add_error_handler(error_handler)

    interval = CONFIG["git"]["poll_interval_minutes"] * 60
    app.job_queue.run_repeating(git_poll_job, interval=interval, first=30)

    return app
