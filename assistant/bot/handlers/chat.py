"""Telegram chat handlers: start/help, interactive chat, voice note, reset."""

import asyncio
import logging
import subprocess
import tempfile
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from assistant.bot import chat_memory
from assistant.bot.handlers.dev import handle_clone
from assistant.bot.helpers import (
    HELP_TEXT, _edit_or_send, _send_long, build_bot_stats, get_config,
    is_prompt_enabled, log_error, log_message,
)
from assistant.dev.git import (
    extract_branch_from_message, extract_url_from_message, is_clone_request,
)
from assistant.dev.thinker import correct_transcription, think

logger = logging.getLogger(__name__)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)


async def process_and_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, task: str):
    """Proses task, kirim balasan."""
    cfg = get_config(context)
    status_msg = await update.message.reply_text("⏳ Menganalisis tugas Anda...")

    try:
        summary, plan_path = await asyncio.to_thread(think, task, cfg)
    except Exception as e:
        log_error(cfg, "process_task", e)
        await status_msg.edit_text(f"❌ Gagal memproses tugas:\n```\n{e}\n```")
        return

    if plan_path is None:
        await status_msg.edit_text(summary)
        log_message(cfg, update, task=task, response=summary, plan_path=None)
        return

    await status_msg.edit_text(summary)

    try:
        await update.message.reply_document(
            document=open(plan_path, "rb"),
            filename=plan_path.name,
            caption="📄 Rencana implementasi",
        )
    except Exception as e:
        log_error(cfg, "send_document", e)
        await update.message.reply_text(f"📄 Rencana disimpan di: `{plan_path}`")

    log_message(cfg, update, task=task, response=summary, plan_path=str(plan_path))


async def chat_flow(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    cfg = get_config(context)
    status_msg = await update.message.reply_text("💬 Berpikir...")
    chat_id = update.effective_chat.id if update.effective_chat else cfg["bot"]["owner_id"]
    try:
        reply = await asyncio.to_thread(chat_memory.chat_reply, cfg, chat_id, text)
    except Exception as e:
        log_error(cfg, "chat", e)
        reply = None
    if reply:
        await _send_long(update, reply, status_msg)
        log_message(cfg, update, task=text, response=reply)
        return
    try:
        await status_msg.edit_text("⏳ Memproses sebagai tugas...")
    except Exception:
        pass
    await process_and_reply(update, context, text)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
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

    if not is_prompt_enabled(cfg):
        await update.message.reply_text(build_bot_stats(cfg))
        return

    await chat_flow(update, context, text)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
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
        log_error(cfg, "download_voice", e)
        await status_msg.edit_text("❌ Gagal mendownload voice note.")
        return

    stt_cfg = cfg.get("stt", {})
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
        log_error(cfg, "transcribe", e)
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

    corrected = text
    if stt_cfg.get("correct_with_llm", True):
        await status_msg.edit_text("🔧 Mengoreksi transkripsi dengan LLM...")
        try:
            corrected = await asyncio.to_thread(correct_transcription, text, cfg)
        except Exception as e:
            log_error(cfg, "correct_transcription", e)
            corrected = text

    if corrected != text:
        preview_orig = text[:120] + ("..." if len(text) > 120 else "")
        preview_corr = corrected[:200] + ("..." if len(corrected) > 200 else "")
        await status_msg.edit_text(
            f"🎙️ Asli: _{preview_orig}_\n\n✅ Dikoreksi:\n```\n{preview_corr}\n```"
        )
    else:
        await status_msg.edit_text(f"✅ Terdeteksi: _{text[:200]}{'...' if len(text) > 200 else ''}_")

    if not is_prompt_enabled(cfg):
        await update.message.reply_text(build_bot_stats(cfg))
        return

    await chat_flow(update, context, corrected)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    logger.error("Exception saat menangani update: %s", context.error, exc_info=context.error)
    log_error(cfg, "global_handler", context.error)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    chat_id = update.effective_chat.id if update.effective_chat else cfg["bot"]["owner_id"]
    chat_memory.reset_history(cfg, chat_id)
    await update.message.reply_text("🧹 Riwayat chat direset.")
