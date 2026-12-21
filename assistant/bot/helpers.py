"""Shared utilities for Telegram bot: auth filter, state paths, logging, formatting helpers."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from telegram import Update
from telegram.ext import filters

from assistant.dev.scanner import get_total_cost

logger = logging.getLogger(__name__)


class OwnerFilter(filters.UpdateFilter):
    """Filter: hanya pemilik bot yang bisa berinteraksi."""

    def __init__(self, owner_id: int):
        super().__init__()
        self.owner_id = owner_id

    def filter(self, update: Update) -> bool:
        if update.effective_user is None:
            return False
        return update.effective_user.id == self.owner_id


def get_config(context) -> dict:
    return context.bot_data["config"]


def _logs_dir(config: dict) -> Path:
    path = Path(config["paths"]["logs_dir"]).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def messages_log_dir(config: dict) -> Path:
    return _logs_dir(config) / "messages"


def errors_log_dir(config: dict) -> Path:
    return _logs_dir(config) / "errors"


def prompt_state_file(config: dict) -> Path:
    return _logs_dir(config) / ".prompt_state.json"


def startup_file(config: dict) -> Path:
    return _logs_dir(config) / ".startup.json"


def alert_state_file(config: dict) -> Path:
    return _logs_dir(config) / ".alert_state.json"


def is_prompt_enabled(config: dict) -> bool:
    try:
        path = prompt_state_file(config)
        if path.exists():
            return json.loads(path.read_text()).get("enabled", True)
        return True
    except Exception:
        return True


def set_prompt_state(config: dict, enabled: bool):
    prompt_state_file(config).write_text(json.dumps({"enabled": enabled}))


def get_uptime(config: dict) -> str:
    try:
        state = json.loads(startup_file(config).read_text())
        started = datetime.fromisoformat(state["started_at"])
        delta = datetime.now(timezone.utc).astimezone() - started
        h, rem = divmod(int(delta.total_seconds()), 3600)
        m = rem // 60
        return f"{h}j {m}m"
    except Exception:
        return "?"


def build_bot_stats(config: dict) -> str:
    limit = config["llm"]["cost_limit"]
    current = get_total_cost()

    budget_file = _logs_dir(config) / ".budget_state.json"
    try:
        bstate = json.loads(budget_file.read_text()) if budget_file.exists() else {}
    except Exception:
        bstate = {}
    start_cost = bstate.get("start_cost", current or 0)
    used_today = (current - start_cost) if current else 0

    repos_dir = Path(config["paths"]["repos_dir"]).expanduser()
    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser()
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

    prompt_status = "🟢 AKTIF" if is_prompt_enabled(config) else "🔴 NONAKTIF"
    uptime = get_uptime(config)

    lines = [
        "📊 **BOT STATISTICS**",
        "",
        "🤖 **Status**",
        f"• Prompt   : {prompt_status}",
        f"• Uptime   : {uptime}",
        f"• Poll     : setiap {config['git']['poll_interval_minutes']} menit",
        f"• Model    : `{config['llm']['model']}`",
        f"• Variant  : `{config['llm'].get('variant') or 'default'}`",
        f"• STT      : {config['stt']['engine']} ({config['stt']['model_size']})",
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


def log_message(config: dict, update: Update, task: str | None = None,
                response: str | None = None, plan_path: str | None = None):
    """Catat pesan masuk ke JSON log."""
    log_dir = messages_log_dir(config)
    log_dir.mkdir(parents=True, exist_ok=True)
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

    log_file = log_dir / f"{now:%Y-%m-%d}.jsonl"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_error(config: dict, context: str, error: Exception):
    """Catat error ke log."""
    log_dir = errors_log_dir(config)
    log_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).astimezone()

    entry = {
        "timestamp": now.isoformat(),
        "context": context,
        "error": str(error),
        "type": type(error).__name__,
    }

    log_file = log_dir / f"{now:%Y-%m-%d}.jsonl"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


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


async def _edit_or_send(update: Update, status_msg, text: str):
    try:
        await status_msg.edit_text(text[:4000])
        if len(text) > 4000:
            for i in range(4000, len(text), 3900):
                await update.message.reply_text(text[i:i + 3900])
    except Exception:
        await _send_long(update, text)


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
    "/update [ticker] — Refresh data on-demand\n"
    "/emiten [tambah/hapus] <kode> — Registry emiten IDX\n\n"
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
