"""Telegram Bot: menerima pesan, memproses tugas, membalas dengan ringkasan + file rencana."""

import asyncio
import gc
import json
import logging
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, time, timezone
from pathlib import Path

from collections import defaultdict

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from config_loader import load_config, get_timezone
from githook import (
    check_all_repos,
    clone_repo,
    extract_branch_from_message,
    extract_url_from_message,
    is_clone_request,
)
from scanner import scan_all_projects, scan_project, get_total_cost
from thinker import correct_transcription, think
import stock_ai
import stock_analyzer
import stock_db as stockdb
import stock_feeder as feeder
import stock_formatters as stock_fmt
import stock_news as stocknews
import stock_corpact as corpact
import stock_portfolio as stock_portfolio
import chat as chat_mod
import financial_agent as fin
import server_ops
import security_report
import nightly_scraper

_OPENCODE = (
    shutil.which("opencode")
    or shutil.which("opencode", path=str(Path("~/.opencode/bin").expanduser()))
    or "opencode"
)

logger = logging.getLogger(__name__)

CONFIG = load_config()
OWNER_ID = CONFIG["bot"]["owner_id"]
TOKEN = CONFIG["bot"]["token"]

LOGS_DIR = Path(CONFIG["paths"]["logs_dir"]).expanduser()
MESSAGES_LOG = LOGS_DIR / "messages"
ERRORS_LOG = LOGS_DIR / "errors"
PROMPT_STATE_FILE = LOGS_DIR / ".prompt_state.json"
STARTUP_FILE = LOGS_DIR / ".startup.json"
ALERT_STATE_FILE = LOGS_DIR / ".alert_state.json"
_NIGHTLY_RUNNING = False


class OwnerFilter(filters.UpdateFilter):
    """Filter: hanya pemilik bot yang bisa berinteraksi."""

    def filter(self, update: Update) -> bool:
        if update.effective_user is None:
            return False
        return update.effective_user.id == OWNER_ID


owner_filter = OwnerFilter()


def is_prompt_enabled() -> bool:
    try:
        if PROMPT_STATE_FILE.exists():
            return json.loads(PROMPT_STATE_FILE.read_text()).get("enabled", True)
        return True
    except Exception:
        return True


def set_prompt_state(enabled: bool):
    PROMPT_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROMPT_STATE_FILE.write_text(json.dumps({"enabled": enabled}))


def get_uptime() -> str:
    try:
        state = json.loads(STARTUP_FILE.read_text())
        started = datetime.fromisoformat(state["started_at"])
        delta = datetime.now(timezone.utc).astimezone() - started
        h, rem = divmod(int(delta.total_seconds()), 3600)
        m = rem // 60
        return f"{h}j {m}m"
    except Exception:
        return "?"


def build_bot_stats() -> str:
    limit = CONFIG["llm"]["cost_limit"]
    current = get_total_cost()

    budget_file = LOGS_DIR / ".budget_state.json"
    try:
        bstate = json.loads(budget_file.read_text()) if budget_file.exists() else {}
    except Exception:
        bstate = {}
    start_cost = bstate.get("start_cost", current or 0)
    used_today = (current - start_cost) if current else 0

    repos_dir = Path(CONFIG["paths"]["repos_dir"]).expanduser()
    knowledge_dir = Path(CONFIG["paths"]["knowledge_dir"]).expanduser()
    projects = []
    if repos_dir.exists():
        for entry in sorted(repos_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not (entry / ".git").exists():
                continue
            proj_kd = knowledge_dir / entry.name
            md_files = sorted(proj_kd.glob("*.md")) if proj_kd.exists() else []
            scan_state = {}
            sfile = proj_kd / ".scan_state.json"
            if sfile.exists():
                try:
                    scan_state = json.loads(sfile.read_text())
                except Exception:
                    pass
            scan_commit = scan_state.get("commit", "—")[:8]
            projects.append((entry.name, len(md_files), scan_commit))

    prompt_status = "🟢 AKTIF" if is_prompt_enabled() else "🔴 NONAKTIF"
    uptime = get_uptime()

    lines = [
        "📊 **BOT STATISTICS**",
        "",
        "🤖 **Status**",
        f"• Prompt   : {prompt_status}",
        f"• Uptime   : {uptime}",
        f"• Poll     : setiap {CONFIG['git']['poll_interval_minutes']} menit",
        f"• Model    : `{CONFIG['llm']['model']}`",
        f"• Variant  : `{CONFIG['llm'].get('variant') or 'default'}`",
        f"• STT      : {CONFIG['stt']['engine']} ({CONFIG['stt']['model_size']})",
        "",
        "💰 **Budget Hari Ini**",
        f"• Terpakai : ${used_today:.2f}",
        f"• Limit    : ${limit:.2f}",
        f"• Sisa     : ${limit - used_today:.2f}",
    ]
    if current:
        lines.append(f"• Total    : ${current:.2f}")

    lines.append("")
    lines.append("📁 **Proyek**")
    if projects:
        for name, md_count, commit in projects:
            lines.append(f"• `{name}` — {md_count} file knowledge │ commit: `{commit}`")
    else:
        lines.append("• _Belum ada proyek_")

    return "\n".join(lines)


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


HELP_TEXT = (
    "🤖 **Asisten Linux** siap. Chat bebas untuk tanya/aksi; tools MCP aktif.\n\n"
    "📈 **Saham & Finansial:**\n"
    "/saham `<kode>` [pro] — Analisis teknikal + AI\n"
    "/sinyal — Screening saham\n"
    "/riset `<kode>` — Investment thesis (data lokal)\n"
    "/fundamental `<kode>` — Analisis fundamental\n"
    "/earnings [kode] — Earnings monitor\n"
    "/sentimen [kode] — Sentimen berita\n"
    "/insider [kode] — Transaksi insider\n"
    "/kalender [hari] — Kalender ekonomi\n"
    "/morning — Morning call manual\n"
    "/portfolio [tambah/jual/refresh] — Portfolio tracker\n"
    "/pantau [tambah/hapus/cek] — Watchlist alert\n"
    "/berita [ticker] — Berita pasar\n"
    "/update [ticker] — Refresh data on-demand\n\n"
    "🖥️ **Server:**\n"
    "/health — CPU/RAM/disk/suhu/uptime\n"
    "/docker [list|logs|start|stop|restart] — Docker\n"
    "/logs [unit] [baris] — Log analyzer\n"
    "/services [nama|all|action] — Service monitor\n"
    "/ssl [domain] — SSL monitor\n"
    "/uptime — Uptime + URL check\n"
    "/security [text] — Laporan keamanan\n\n"
    "💻 **Dev & Bot:**\n"
    "/clone /scan /status /whats_new /models /model /variant\n"
    "/bot_stats /prompt_on /prompt_off /reset /help"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    repos_dir = Path(CONFIG["paths"]["repos_dir"]).expanduser()
    knowledge_dir = Path(CONFIG["paths"]["knowledge_dir"]).expanduser()

    if context.args:
        name = context.args[0]
        project_path = repos_dir / name
        if not project_path.is_dir():
            await update.message.reply_text(f"❌ Proyek `{name}` tidak ditemukan di `{repos_dir}`")
            return
        msg = await update.message.reply_text(f"🔍 Memindai **{name}**...")
        result = await asyncio.to_thread(scan_project, name, project_path, knowledge_dir / name, CONFIG)
        try:
            await msg.edit_text(result)
        except Exception:
            await update.message.reply_text(result)
        return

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


async def _send_long(update: Update, text: str, status_msg=None):
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [""]
    for idx, chunk in enumerate(chunks):
        try:
            if idx == 0 and status_msg is not None:
                await status_msg.edit_text(chunk)
            else:
                await update.message.reply_text(chunk)
        except Exception:
            await update.message.reply_text(chunk)


async def chat_flow(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    status_msg = await update.message.reply_text("💬 Berpikir...")
    chat_id = update.effective_chat.id if update.effective_chat else OWNER_ID
    try:
        reply = await asyncio.to_thread(chat_mod.chat_reply, CONFIG, chat_id, text)
    except Exception as e:
        log_error("chat", e)
        reply = None
    if reply:
        await _send_long(update, reply, status_msg)
        log_message(update, task=text, response=reply)
        return
    try:
        await status_msg.edit_text("⏳ Memproses sebagai tugas...")
    except Exception:
        pass
    await process_and_reply(update, context, text)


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

    if not is_prompt_enabled():
        await update.message.reply_text(build_bot_stats())
        return

    await chat_flow(update, context, text)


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

    corrected = text
    if stt_cfg.get("correct_with_llm", True):
        await status_msg.edit_text("🔧 Mengoreksi transkripsi dengan LLM...")
        try:
            corrected = await asyncio.to_thread(correct_transcription, text, CONFIG)
        except Exception as e:
            log_error("correct_transcription", e)
            corrected = text

    if corrected != text:
        preview_orig = text[:120] + ("..." if len(text) > 120 else "")
        preview_corr = corrected[:200] + ("..." if len(corrected) > 200 else "")
        await status_msg.edit_text(
            f"🎙️ Asli: _{preview_orig}_\n\n✅ Dikoreksi:\n```\n{preview_corr}\n```"
        )
    else:
        await status_msg.edit_text(f"✅ Terdeteksi: _{text[:200]}{'...' if len(text) > 200 else ''}_")

    if not is_prompt_enabled():
        await update.message.reply_text(build_bot_stats())
        return

    await chat_flow(update, context, corrected)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Exception saat menangani update: %s", context.error, exc_info=context.error)
    log_error("global_handler", context.error)


async def cmd_prompt_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    set_prompt_state(True)
    await update.message.reply_text("🟢 **Prompt diaktifkan.**\nBot akan memproses pesan teks dan voice note.")


async def cmd_prompt_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    set_prompt_state(False)
    stats = build_bot_stats()
    await update.message.reply_text("🔴 **Prompt dinonaktifkan.**\n\n" + stats)


async def cmd_bot_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = build_bot_stats()
    await update.message.reply_text(stats)


async def cmd_whats_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("📡 Memeriksa perubahan...")
    results = await check_all_repos(CONFIG)
    if results:
        text = "📡 **Yang Baru:**\n\n" + "\n\n".join(results)
    else:
        text = "✅ Tidak ada perubahan di semua repositori."
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


def _split_variant(name: str) -> tuple[str, str]:
    """Pisahkan base family dan variant suffix."""
    for suffix in ["-flash", "-free", "-pro", "-code", "-plus", "-max", "-ultra"]:
        if name.endswith(suffix):
            return name[: -len(suffix)], suffix.lstrip("-")
    return name, ""


def _group_models(models: list[str]) -> list[tuple[str, list[str]]]:
    """Kelompokkan model berdasarkan family."""
    groups = defaultdict(list)
    for m in models:
        base, _variant = _split_variant(m)
        groups[base].append(m)
    result = []
    for base in sorted(groups):
        result.append((base, sorted(groups[base])))
    return result


async def cmd_models(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        result = subprocess.run(
            [_OPENCODE, "models"], capture_output=True, text=True, timeout=10,
        )
        models = [m.strip() for m in result.stdout.strip().split("\n") if m.strip()]
    except Exception:
        await update.message.reply_text("❌ Gagal mengambil daftar model.")
        return

    if not models:
        await update.message.reply_text("⚠️ Tidak ada model tersedia.")
        return

    current = CONFIG["llm"]["model"]
    lines = ["**Model Tersedia:**"]
    for base, variants in _group_models(models):
        short_name = base.split("/")[-1] if "/" in base else base
        if len(variants) == 1:
            m = variants[0]
            marker = " ⬅️" if m == current else ""
            lines.append(f"• `{short_name}`{marker}")
        else:
            active_variant = ""
            for v in sorted(variants):
                marker = " ⬅️" if v == current else ""
                variant_name = _split_variant(v)[1]
                if marker:
                    active_variant = variant_name
                lines.append(f"  - `{variant_name}`{marker}")
            header = f"• `{short_name}`"
            if active_variant:
                header += f" → `{active_variant}`"
            lines.insert(-len(variants), header)

    lines.append(f"\nGunakan `/model <nama>` untuk ganti.")
    lines.append(f"Contoh: `/model deepseek-v4-pro`")
    await update.message.reply_text("\n".join(lines))


def _match_model(user_input: str, models: list[str]) -> str | None:
    """Cocokkan input user (bisa partial) ke nama model lengkap."""
    inp = user_input.lower()
    for m in models:
        if m.lower() == inp:
            return m
    ends_with = [m for m in models if m.lower().endswith(inp)]
    if len(ends_with) == 1:
        return ends_with[0]
    if len(ends_with) > 1:
        paid = [m for m in ends_with if "opencode-go/" in m.lower()]
        if len(paid) == 1:
            return paid[0]
    contains = [m for m in models if inp in m.lower()]
    if len(contains) == 1:
        return contains[0]
    if len(contains) > 1:
        paid = [m for m in contains if "opencode-go/" in m.lower()]
        if len(paid) == 1:
            return paid[0]
    return None


async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    current = CONFIG["llm"]["model"]

    if not context.args:
        variant = CONFIG["llm"].get("variant") or "default"
        await update.message.reply_text(
            f"🔄 Model saat ini: `{current}`\n"
            f"🔧 Variant: `{variant}`\n\n"
            f"Gunakan `/model <nama>` untuk mengganti.\n"
            f"Bisa pakai nama pendek: `/model deepseek-v4-pro`\n"
            f"Lihat daftar model: `/models`"
        )
        return

    user_input = context.args[0]

    try:
        result = subprocess.run(
            [_OPENCODE, "models"], capture_output=True, text=True, timeout=10,
        )
        models = [m.strip() for m in result.stdout.strip().split("\n") if m.strip()]
    except Exception:
        await update.message.reply_text("❌ Gagal memvalidasi model.")
        return

    matched = _match_model(user_input, models)
    if not matched:
        await update.message.reply_text(
            f"❌ Model `{user_input}` tidak ditemukan.\n"
            f"Gunakan `/models` untuk lihat daftar."
        )
        return

    new_model = matched

    config_path = Path(__file__).parent / "config.yaml"
    try:
        content = config_path.read_text(encoding="utf-8")
        content = re.sub(r'^(  model: ).*$', f'  model: "{new_model}"', content, flags=re.MULTILINE)
        config_path.write_text(content, encoding="utf-8")
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal menyimpan config: {e}")
        return

    CONFIG["llm"]["model"] = new_model
    await update.message.reply_text(
        f"✅ Model diubah:\n`{current}` → `{new_model}`\n\n"
        f"Efektif untuk scan/thinker berikutnya."
    )


async def cmd_variant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    current = CONFIG["llm"].get("variant") or "default"

    if not context.args:
        await update.message.reply_text(
            f"🔧 Variant saat ini: `{current}`\n\n"
            f"Gunakan `/variant <level>` untuk mengganti.\n"
            f"Level: `default`, `low`, `medium`, `high`, `max`\n\n"
            f"Semakin tinggi, reasoning makin dalam (cost & latency bertambah)."
        )
        return

    level = context.args[0].lower()
    valid = {"default", "low", "medium", "high", "max"}
    if level not in valid:
        await update.message.reply_text(
            f"❌ Level `{level}` tidak valid.\n"
            f"Gunakan: `default`, `low`, `medium`, `high`, `max`"
        )
        return

    new_value = None if level == "default" else level
    config_path = Path(__file__).parent / "config.yaml"
    try:
        content = config_path.read_text(encoding="utf-8")
        if new_value:
            content = re.sub(r'^(  variant: ).*$', f'  variant: "{new_value}"', content, flags=re.MULTILINE)
        else:
            content = re.sub(r'^(  variant: ).*$', '  variant: null', content, flags=re.MULTILINE)
        config_path.write_text(content, encoding="utf-8")
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal menyimpan config: {e}")
        return

    CONFIG["llm"]["variant"] = new_value
    await update.message.reply_text(
        f"✅ Variant diubah:\n`{current}` → `{level}`\n\n"
        f"Efektif untuk scan/thinker berikutnya."
    )


async def cmd_saham(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "📊 *Analisis Saham*\n\n"
            "Gunakan: `/saham <kode> [pro]`\n"
            "Contoh:\n"
            "  `/saham BBCA` — Analisis cepat (flash)\n"
            "  `/saham BBCA pro` — Analisis mendalam (pro)\n"
            "  `/saham BBRI force` — Fetch data terbaru dulu"
        )
        return
    ticker = context.args[0].upper()
    use_pro = "pro" in context.args
    force = "force" in context.args

    status_msg = await update.message.reply_text(f"📊 Menganalisis *{ticker}*...")

    try:
        if force:
            feeder.update_ticker(CONFIG, ticker)
        analysis = await asyncio.to_thread(stock_analyzer.analyze_ticker, CONFIG, ticker)
        if not analysis:
            await status_msg.edit_text(f"❌ Data untuk saham `{ticker}` tidak tersedia.\nCoba `/saham {ticker} force` untuk fetch data.")
            return
        conn = stockdb.get_connection(CONFIG)
        try:
            company = stockdb.get_company(conn, ticker) or {}
        finally:
            conn.close()
        if company.get("name"):
            info = {
                "name": company["name"], "sector": company.get("sector") or "N/A",
                "industry": company.get("industry") or "N/A",
                "market_cap": company.get("market_cap"), "pe_ratio": company.get("pe_ratio"),
                "pb_ratio": company.get("pb_ratio"), "dividend_yield": company.get("dividend_yield"),
                "beta": company.get("beta"), "eps": company.get("eps"),
                "52w_high": company.get("high_52w"), "52w_low": company.get("low_52w"),
            }
        else:
            info = await asyncio.to_thread(feeder.fetch_info, ticker)
        news_list = await asyncio.to_thread(stocknews.find_ticker_news, CONFIG, ticker)
    except Exception as e:
        log_error("saham_fetch", e)
        await status_msg.edit_text(f"❌ Gagal fetch data: {e}")
        return

    indicator_text = stock_fmt.format_indicator(ticker, info, analysis["indicators"],
                                                 analysis["signals"], analysis["score"])
    await status_msg.edit_text(indicator_text)

    await update.message.reply_text("🤖 Meminta analisis AI...")
    try:
        ai_result = stock_ai.analyze_stock(
            ticker, analysis["indicators"], analysis["signals"],
            analysis["score"], info, news_list, use_pro=use_pro
        )
    except Exception as e:
        log_error("saham_ai", e)
        ai_result = None

    if ai_result:
        model_label = "Pro" if use_pro else "Flash"
        await update.message.reply_text(
            f"🤖 *AI Analysis \\({model_label}\\):*\n\n{ai_result[:4000]}"
        )
        stockdb.init_db(CONFIG)
        conn = stockdb.get_connection(CONFIG)
        try:
            stockdb.insert_signal(conn, ticker, analysis["indicators"]["date"],
                                  analysis["score"]["verdict"],
                                  analysis["indicators"], ai_result[:2000])
            conn.commit()
        finally:
            conn.close()
    else:
        await update.message.reply_text("⚠️ AI analysis tidak tersedia.")


async def cmd_sinyal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    use_pro = "pro" in context.args if context.args else False
    label = "Pro" if use_pro else "Flash"

    status_msg = await update.message.reply_text(f"🔍 Screening saham \\({label}\\)...")

    try:
        results = await asyncio.to_thread(stock_analyzer.screen_market, CONFIG, min_signals=2)
        if not results:
            await status_msg.edit_text("⚠️ Tidak ada sinyal trading terdeteksi. Update data dulu dengan `/saham <ticker> force`")
            return

        table = stock_fmt.format_screening(results, top_n=15)
        await status_msg.edit_text(table)

        await update.message.reply_text(f"🤖 AI screening \\({label}\\)...")
        ai_result = stock_ai.screen_with_ai(results[:20], use_pro=use_pro)
        if ai_result:
            await update.message.reply_text(f"🤖 *AI Pick:*\n\n{ai_result[:4000]}")
        else:
            await update.message.reply_text("⚠️ AI screening tidak tersedia.")
    except Exception as e:
        log_error("sinyal", e)
        await status_msg.edit_text(f"❌ Gagal screening: {e}")


async def cmd_pantau(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        try:
            data = await asyncio.to_thread(fin.watchlist_status, CONFIG)
            text = stock_fmt.format_watchlist(data["watchlist"], data["prices"])
            await update.message.reply_text(text)
        except Exception as e:
            log_error("pantau_view", e)
            await update.message.reply_text(f"❌ Gagal: {e}")
        return

    sub = context.args[0].lower()

    if sub == "cek":
        status_msg = await update.message.reply_text("🔔 Cek alert watchlist (refresh harga)...")
        try:
            data = await asyncio.to_thread(fin.watchlist_alerts, CONFIG, True)
            alerts = data["alerts"]
            if not alerts:
                await status_msg.edit_text("✅ Tidak ada alert watchlist.")
                return
            lines = ["🔔 *Watchlist Alerts:*"]
            for a in alerts:
                lines.append(
                    f"• *{a['ticker']}* {a['alert_type']} — Rp {a['current_price']:,.0f} "
                    f"(trigger {a['alert_price']:,.0f})"
                )
            await status_msg.edit_text("\n".join(lines))
        except Exception as e:
            log_error("pantau_cek", e)
            await status_msg.edit_text(f"❌ Gagal cek alert: {e}")
        return

    if sub == "tambah" and len(context.args) >= 2:
        ticker = context.args[1].upper()
        alert_high = None
        alert_low = None
        notes = None
        i = 2
        while i < len(context.args):
            if context.args[i].startswith("high="):
                try:
                    alert_high = float(context.args[i].split("=", 1)[1])
                except ValueError:
                    pass
            elif context.args[i].startswith("low="):
                try:
                    alert_low = float(context.args[i].split("=", 1)[1])
                except ValueError:
                    pass
            else:
                notes = context.args[i]
            i += 1
        try:
            conn = stockdb.get_connection(CONFIG)
            stockdb.add_watchlist(conn, ticker, alert_high, alert_low, notes)
            conn.commit()
            conn.close()
            await update.message.reply_text(
                f"⭐ *{ticker}* ditambahkan ke watchlist"
                + (f" \\(alert: >{alert_high:,.0f}\\)" if alert_high else "")
                + (f" \\(alert: <{alert_low:,.0f}\\)" if alert_low else "")
            )
        except Exception as e:
            log_error("pantau_tambah", e)
            await update.message.reply_text(f"❌ Gagal: {e}")

    elif sub == "hapus" and len(context.args) >= 2:
        ticker = context.args[1].upper()
        try:
            conn = stockdb.get_connection(CONFIG)
            stockdb.remove_watchlist(conn, ticker)
            conn.commit()
            conn.close()
            await update.message.reply_text(f"🗑️ *{ticker}* dihapus dari watchlist")
        except Exception as e:
            log_error("pantau_hapus", e)
            await update.message.reply_text(f"❌ Gagal: {e}")

    else:
        await update.message.reply_text(
            "⭐ *Watchlist*\n\n"
            "`/pantau` — Lihat watchlist + harga lokal\n"
            "`/pantau tambah <ticker> [high=X] [low=X]` — Tambah\n"
            "`/pantau hapus <ticker>` — Hapus\n"
            "`/pantau cek` — Refresh harga + cek alert\n\n"
            "Contoh: `/pantau tambah BBCA high=10000 low=9000`"
        )


async def cmd_berita(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ticker = None
    if context.args:
        ticker = context.args[0].upper()

    status_msg = await update.message.reply_text("📰 Mengambil berita...")

    try:
        if ticker:
            news_list = await asyncio.to_thread(stocknews.find_ticker_news, CONFIG, ticker)
        else:
            await asyncio.to_thread(stocknews.fetch_rss, CONFIG, limit_per_feed=5)
            news_list = await asyncio.to_thread(stocknews.find_market_news, CONFIG)
        text = stock_fmt.format_news(news_list, max_items=12)
        await status_msg.edit_text(text)
    except Exception as e:
        log_error("berita", e)
        await status_msg.edit_text(f"❌ Gagal fetch berita: {e}")


async def cmd_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Update data harga saham."""
    ticker = context.args[0].upper() if context.args else None

    if ticker:
        status_msg = await update.message.reply_text(f"📡 Refresh on-demand *{ticker}*...")
        try:
            res = await asyncio.to_thread(fin.refresh_ticker, CONFIG, ticker)
            await status_msg.edit_text(
                f"✅ *{ticker}*: {res.get('price_rows', 0)} baris harga, "
                f"profil {'ok' if res.get('profile') else 'skip'}, berita {res.get('news', 0)} artikel"
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ Gagal update {ticker}: {e}")
    else:
        status_msg = await update.message.reply_text("📡 Update data saham (batch 50)...")
        try:
            tickers = feeder.IDX_TICKERS[:50]
            updated = 0
            for t in tickers:
                count = feeder.update_ticker(CONFIG, t, period="1mo")
                if count:
                    updated += 1
            await status_msg.edit_text(f"✅ {updated}/{len(tickers)} saham diperbarui")
        except Exception as e:
            await status_msg.edit_text(f"❌ Gagal: {e}")


async def news_fetch_job(context: ContextTypes.DEFAULT_TYPE):
    stock_cfg = CONFIG.get("stock", {})
    if not stock_cfg.get("news_fetch", {}).get("enabled", True):
        return
    try:
        count = await asyncio.to_thread(stocknews.fetch_rss, CONFIG)
        logger.info("Auto news fetch: %d artikel", count)
    except Exception as e:
        log_error("news_fetch_job", e)


async def gc_job(context: ContextTypes.DEFAULT_TYPE):
    collected = gc.collect()
    if collected > 0:
        logger.info("GC: collected %d objects", collected)


async def morning_call_job(context: ContextTypes.DEFAULT_TYPE):
    stock_cfg = CONFIG.get("stock", {})
    if not stock_cfg.get("morning_call", {}).get("enabled", True):
        return
    try:
        data = await asyncio.to_thread(fin.morning_advice, CONFIG)
        text = data.get("text") or "⚠️ Morning call kosong."
        await context.bot.send_message(chat_id=OWNER_ID, text=text[:4000])
        logger.info("Morning call terkirim")
    except Exception as e:
        log_error("morning_call", e)


async def nightly_scrape_job(context: ContextTypes.DEFAULT_TYPE):
    global _NIGHTLY_RUNNING
    if _NIGHTLY_RUNNING:
        return
    nightly = CONFIG.get("stock", {}).get("nightly", {})
    if not nightly.get("enabled", True):
        return
    now = datetime.now(get_timezone(CONFIG))
    if not nightly_scraper.in_window(now, nightly.get("start", "23:00"), nightly.get("end", "04:00")):
        return
    _NIGHTLY_RUNNING = True
    try:
        res = await asyncio.to_thread(nightly_scraper.run_window, CONFIG, now)
        logger.info("Nightly scrape: %s", res)
    except Exception as e:
        log_error("nightly_scrape", e)
    finally:
        _NIGHTLY_RUNNING = False


async def alert_check_job(context: ContextTypes.DEFAULT_TYPE):
    alert_cfg = CONFIG.get("stock", {}).get("alert_check", {})
    if not alert_cfg.get("enabled", True):
        return
    try:
        data = await asyncio.to_thread(fin.watchlist_alerts, CONFIG, True)
        alerts = data.get("alerts", [])
        active = {f"{a['ticker']}:{a['alert_type']}" for a in alerts}
        try:
            previous = set(json.loads(ALERT_STATE_FILE.read_text())) if ALERT_STATE_FILE.exists() else set()
        except Exception:
            previous = set()
        new_alerts = [a for a in alerts if f"{a['ticker']}:{a['alert_type']}" not in previous]
        ALERT_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        ALERT_STATE_FILE.write_text(json.dumps(sorted(active)))
        if new_alerts:
            lines = ["🔔 *Watchlist Alert:*"]
            for a in new_alerts:
                lines.append(
                    f"• *{a['ticker']}* {a['alert_type']} — Rp {a['current_price']:,.0f} "
                    f"(trigger Rp {a['alert_price']:,.0f})"
                )
            await context.bot.send_message(chat_id=OWNER_ID, text="\n".join(lines))
    except Exception as e:
        log_error("alert_check", e)


async def weekly_security_job(context: ContextTypes.DEFAULT_TYPE):
    sec = CONFIG.get("security", {})
    if not sec.get("enabled", True):
        return
    now = datetime.now(get_timezone(CONFIG))
    day_map = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
               "friday": 4, "saturday": 5, "sunday": 6}
    target = day_map.get(str(sec.get("day", "sunday")).lower(), 6)
    if now.weekday() != target:
        return
    try:
        report = await asyncio.to_thread(security_report.build_report, CONFIG)
        try:
            png = await asyncio.to_thread(security_report.render_table_png, report)
            await context.bot.send_photo(
                chat_id=OWNER_ID, photo=png,
                caption=f"🔐 Laporan Keamanan Server — {report['hostname']} ({report['days']} hari)",
            )
        except Exception as render_err:
            logger.warning("render png gagal: %s", render_err)
            text = security_report.format_text(report)
            await context.bot.send_message(chat_id=OWNER_ID, text=f"```\n{text}\n```")
    except Exception as e:
        log_error("weekly_security", e)


async def cmd_corpact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    status_msg = await update.message.reply_text("🏢 Memantau corporate action terbaru...")
    try:
        announcements = await asyncio.to_thread(corpact.scrape_idx_announcements)
        corp_actions = corpact.filter_corp_actions(announcements)
        if not corp_actions:
            await status_msg.edit_text("📭 Tidak ada corporate action signifikan hari ini.")
            return

        lines = ["🏢 *Corporate Action Terbaru*", ""]
        for ca in corp_actions[:12]:
            ticker = ca.get("ticker") or "?"
            lines.append(f"• *{ticker}* \\[{ca['category']}\\] — {ca['title'][:80]}")
            if ca.get("url"):
                lines.append(f"  [Link]({ca['url']})")

        await status_msg.edit_text("\n".join(lines[:30]))

        if context.args and "ai" in context.args:
            await update.message.reply_text("🤖 Menganalisis corporate action...")
            for ca in corp_actions[:5]:
                if not ca.get("ticker"):
                    continue
                key_info = corpact.extract_key_info(ca["title"], ca["category"])
                prompt = corpact.CORP_ACT_PROMPT.format(
                    ticker=ca["ticker"], category=ca["category"],
                    title=ca["title"], key_info=key_info or "-",
                )
                result = stock_ai._run_opencode(prompt, model="opencode-go/deepseek-v4-flash", timeout=60)
                if result:
                    await update.message.reply_text(
                        f"🤖 *{ca['ticker']} \\[{ca['category']}\\]*\n\n{result[:1500]}"
                    )
                    await asyncio.sleep(1)
    except Exception as e:
        log_error("corpact", e)
        await status_msg.edit_text(f"❌ Gagal: {e}")


async def _edit_or_send(update: Update, status_msg, text: str):
    try:
        await status_msg.edit_text(text[:4000])
        if len(text) > 4000:
            for i in range(4000, len(text), 3900):
                await update.message.reply_text(text[i:i + 3900])
    except Exception:
        await _send_long(update, text)


async def cmd_health(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("🖥️ Cek kesehatan server...")
    try:
        data = await asyncio.to_thread(server_ops.server_health)
        await _edit_or_send(update, msg, server_ops.format_health(data))
    except Exception as e:
        log_error("health", e)
        await _edit_or_send(update, msg, f"❌ Gagal cek health: {e}")


async def cmd_docker(update: Update, context: ContextTypes.DEFAULT_TYPE):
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
        res = await asyncio.to_thread(server_ops.docker_manager, action, container, lines)
        await _edit_or_send(update, msg, server_ops.format_docker(res))
    except Exception as e:
        log_error("docker", e)
        await _edit_or_send(update, msg, f"❌ Docker error: {e}")


async def cmd_logs(update: Update, context: ContextTypes.DEFAULT_TYPE):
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
        res = await asyncio.to_thread(server_ops.log_analyzer, unit, lines, "1h", keyword, None)
        await _edit_or_send(update, msg, server_ops.format_logs(res))
    except Exception as e:
        log_error("logs", e)
        await _edit_or_send(update, msg, f"❌ Gagal analisis log: {e}")


async def cmd_services(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    action = args[0].lower() if args else ""
    if action in ("start", "stop", "restart", "reload") and len(args) >= 2:
        msg = await update.message.reply_text(f"⚙️ {action} {args[1]}...")
        try:
            res = await asyncio.to_thread(server_ops.service_action, args[1], action)
            text = f"✅ Service {action} `{args[1]}` berhasil." if res.get("ok") else f"❌ Gagal: {res.get('error')}"
            await _edit_or_send(update, msg, text)
        except Exception as e:
            log_error("service_action", e)
            await _edit_or_send(update, msg, f"❌ {e}")
        return
    list_all = action == "all"
    name = None if list_all or not args else args[0]
    msg = await update.message.reply_text("⚙️ Cek service...")
    try:
        res = await asyncio.to_thread(server_ops.service_monitor, name, list_all, CONFIG)
        await _edit_or_send(update, msg, server_ops.format_services(res))
    except Exception as e:
        log_error("services", e)
        await _edit_or_send(update, msg, f"❌ Gagal cek service: {e}")


async def cmd_ssl(update: Update, context: ContextTypes.DEFAULT_TYPE):
    domains = None
    if context.args:
        domains = [d.strip() for d in ",".join(context.args).split(",") if d.strip()]
    msg = await update.message.reply_text("🔒 Cek sertifikat SSL...")
    try:
        res = await asyncio.to_thread(server_ops.ssl_monitor, CONFIG, domains)
        await _edit_or_send(update, msg, server_ops.format_ssl(res))
    except Exception as e:
        log_error("ssl", e)
        await _edit_or_send(update, msg, f"❌ SSL error: {e}")


async def cmd_uptime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("⏱️ Cek uptime...")
    try:
        res = await asyncio.to_thread(server_ops.uptime_monitor, CONFIG)
        await _edit_or_send(update, msg, server_ops.format_uptime(res))
    except Exception as e:
        log_error("uptime", e)
        await _edit_or_send(update, msg, f"❌ Uptime error: {e}")


async def cmd_security(update: Update, context: ContextTypes.DEFAULT_TYPE):
    as_text = bool(context.args and context.args[0].lower() == "text")
    msg = await update.message.reply_text("🔐 Menyusun laporan keamanan...")
    try:
        report = await asyncio.to_thread(security_report.build_report, CONFIG)
        if not as_text:
            try:
                png = await asyncio.to_thread(security_report.render_table_png, report)
                await msg.edit_text("🔐 Laporan keamanan siap.")
                await update.message.reply_photo(
                    photo=png,
                    caption=f"🔐 Laporan Keamanan Server — {report['hostname']} ({report['days']} hari)",
                )
                return
            except Exception as render_err:
                logger.warning("render security png: %s", render_err)
        text = security_report.format_text(report)
        await _edit_or_send(update, msg, f"```\n{text}\n```")
    except Exception as e:
        log_error("security", e)
        await _edit_or_send(update, msg, f"❌ Gagal buat laporan: {e}")


async def cmd_riset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Penggunaan: `/riset <ticker>`")
        return
    ticker = context.args[0].upper()
    msg = await update.message.reply_text(f"🧠 Menyusun riset *{ticker}* dari data lokal...")
    try:
        data = await asyncio.to_thread(fin.investment_research, CONFIG, ticker)
        await _edit_or_send(update, msg, f"📄 *{ticker}*\n\n{data['analysis']}")
    except Exception as e:
        log_error("riset", e)
        await _edit_or_send(update, msg, f"❌ Gagal riset: {e}")


async def cmd_fundamental(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Penggunaan: `/fundamental <ticker>`")
        return
    ticker = context.args[0].upper()
    msg = await update.message.reply_text(f"🏢 Analisis fundamental *{ticker}*...")
    try:
        data = await asyncio.to_thread(fin.fundamental_analysis, CONFIG, ticker)
        await _edit_or_send(update, msg, fin.format_fundamental(data))
    except Exception as e:
        log_error("fundamental", e)
        await _edit_or_send(update, msg, f"❌ Gagal fundamental: {e}")


async def cmd_earnings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("📈 Cek earnings...")
    try:
        data = await asyncio.to_thread(fin.earnings_monitor, CONFIG, ticker)
        await _edit_or_send(update, msg, fin.format_earnings(data))
    except Exception as e:
        log_error("earnings", e)
        await _edit_or_send(update, msg, f"❌ Gagal earnings: {e}")


async def cmd_sentimen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("📰 Analisis sentimen...")
    try:
        data = await asyncio.to_thread(fin.news_sentiment, CONFIG, ticker)
        await _edit_or_send(update, msg, fin.format_sentiment(data))
    except Exception as e:
        log_error("sentimen", e)
        await _edit_or_send(update, msg, f"❌ Gagal sentimen: {e}")


async def cmd_insider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("🕵️ Cek insider activity...")
    try:
        data = await asyncio.to_thread(fin.insider_activity, CONFIG, ticker)
        await _edit_or_send(update, msg, fin.format_insider(data))
    except Exception as e:
        log_error("insider", e)
        await _edit_or_send(update, msg, f"❌ Gagal insider: {e}")


async def cmd_kalender(update: Update, context: ContextTypes.DEFAULT_TYPE):
    days = 7
    if context.args and context.args[0].isdigit():
        days = int(context.args[0])
    msg = await update.message.reply_text("📅 Cek kalender ekonomi...")
    try:
        data = await asyncio.to_thread(fin.economic_calendar, CONFIG, days)
        await _edit_or_send(update, msg, fin.format_calendar(data))
    except Exception as e:
        log_error("kalender", e)
        await _edit_or_send(update, msg, f"❌ Gagal kalender: {e}")


async def cmd_morning(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("🌅 Menyusun morning call dari data lokal...")
    try:
        data = await asyncio.to_thread(fin.morning_advice, CONFIG)
        await _edit_or_send(update, msg, data.get("text") or "Tidak ada data.")
    except Exception as e:
        log_error("morning_cmd", e)
        await _edit_or_send(update, msg, f"❌ Gagal morning call: {e}")


async def cmd_portfolio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    sub = args[0].lower() if args else "lihat"

    if sub in ("tambah", "beli") and len(args) >= 4:
        try:
            ticker = args[1].upper()
            price = float(args[2])
            qty = int(args[3])
            buy_date = args[4] if len(args) > 4 else None
            pos_id = await asyncio.to_thread(stock_portfolio.add_buy, CONFIG, ticker, price, qty, buy_date)
            await update.message.reply_text(f"✅ Posisi #{pos_id}: {ticker} {qty} @ Rp {price:,.0f}")
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal tambah posisi: {e}")
        return

    if sub in ("jual", "close") and len(args) >= 3:
        try:
            pos_id = int(args[1])
            price = float(args[2])
            sell_date = args[3] if len(args) > 3 else None
            res = await asyncio.to_thread(stock_portfolio.close_sell, CONFIG, pos_id, price, sell_date)
            if not res:
                await update.message.reply_text(f"❌ Posisi #{pos_id} tidak ditemukan.")
            elif res.get("error"):
                await update.message.reply_text(f"❌ {res['error']}")
            else:
                await update.message.reply_text(
                    f"✅ Posisi #{pos_id} ditutup: P/L Rp {res['profit']:+,.0f} ({res['profit_pct']:+.1f}%)"
                )
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal jual posisi: {e}")
        return

    if sub not in ("lihat", "refresh"):
        await update.message.reply_text(
            "💰 *Portfolio Tracker*\n\n"
            "`/portfolio` — Ringkasan (harga lokal)\n"
            "`/portfolio refresh` — Refresh harga dulu\n"
            "`/portfolio tambah <ticker> <harga> <qty> [tanggal]`\n"
            "`/portfolio jual <id> <harga> [tanggal]`"
        )
        return

    msg = await update.message.reply_text("💰 Menghitung portfolio...")
    try:
        summary = await asyncio.to_thread(fin.portfolio_tracker, CONFIG, sub == "refresh")
        await _edit_or_send(update, msg, stock_fmt.format_portfolio(summary))
    except Exception as e:
        log_error("portfolio", e)
        await _edit_or_send(update, msg, f"❌ Gagal portfolio: {e}")


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id if update.effective_chat else OWNER_ID
    chat_mod.reset_history(CONFIG, chat_id)
    await update.message.reply_text("🧹 Riwayat chat direset.")


async def git_poll_job(context: ContextTypes.DEFAULT_TYPE):
    """Job periodik: periksa perubahan git (hanya log, tidak kirim ke Telegram)."""
    try:
        results = await check_all_repos(CONFIG)
        if results:
            for line in results:
                logger.info("Git poll: %s", line)
    except Exception as e:
        log_error("git_poll", e)


def build_application() -> Application:
    """Bangun dan konfigurasi aplikasi Telegram bot."""
    app = Application.builder().token(TOKEN).build()

    commands = {
        "start": start, "help": help_cmd, "clone": cmd_clone, "scan": cmd_scan,
        "status": cmd_status, "whats_new": cmd_whats_new, "models": cmd_models,
        "model": cmd_model, "variant": cmd_variant, "prompt_on": cmd_prompt_on,
        "prompt_off": cmd_prompt_off, "bot_stats": cmd_bot_stats, "saham": cmd_saham,
        "sinyal": cmd_sinyal, "pantau": cmd_pantau, "berita": cmd_berita,
        "update": cmd_update, "corpact": cmd_corpact,
        # Financial Intelligence Agent
        "riset": cmd_riset, "fundamental": cmd_fundamental, "earnings": cmd_earnings,
        "sentimen": cmd_sentimen, "insider": cmd_insider, "kalender": cmd_kalender,
        "morning": cmd_morning, "portfolio": cmd_portfolio, "reset": cmd_reset,
        # Server ops
        "health": cmd_health, "docker": cmd_docker, "logs": cmd_logs,
        "services": cmd_services, "ssl": cmd_ssl, "uptime": cmd_uptime,
        "security": cmd_security,
    }
    for name, handler in commands.items():
        app.add_handler(CommandHandler(name, handler, filters=owner_filter))

    app.add_handler(MessageHandler(filters.TEXT & owner_filter & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.VOICE & owner_filter, handle_voice))
    app.add_error_handler(error_handler)

    interval = CONFIG["git"]["poll_interval_minutes"] * 60
    app.job_queue.run_repeating(git_poll_job, interval=interval, first=30)
    app.job_queue.run_repeating(gc_job, interval=600, first=300)

    tz = get_timezone(CONFIG)

    morning_cfg = CONFIG.get("stock", {}).get("morning_call", {})
    if morning_cfg.get("enabled", True):
        app.job_queue.run_daily(
            morning_call_job,
            time=time(int(morning_cfg.get("hour", 8)), int(morning_cfg.get("minute", 0)), tzinfo=tz),
        )

    nightly_cfg = CONFIG.get("stock", {}).get("nightly", {})
    if nightly_cfg.get("enabled", True):
        app.job_queue.run_repeating(nightly_scrape_job, interval=900, first=20)

    alert_cfg = CONFIG.get("stock", {}).get("alert_check", {})
    if alert_cfg.get("enabled", True):
        app.job_queue.run_repeating(
            alert_check_job, interval=int(alert_cfg.get("interval_minutes", 60)) * 60, first=120,
        )

    sec_cfg = CONFIG.get("security", {})
    if sec_cfg.get("enabled", True):
        app.job_queue.run_daily(
            weekly_security_job,
            time=time(int(sec_cfg.get("hour", 7)), int(sec_cfg.get("minute", 0)), tzinfo=tz),
        )

    return app
