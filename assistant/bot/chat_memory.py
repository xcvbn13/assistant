"""Chat interaktif Telegram dengan memori percakapan + akses tools MCP."""

import json
import logging
from pathlib import Path

from assistant.ai import resolve_llm_model, run_opencode_detail

logger = logging.getLogger(__name__)

MAX_TURNS = 8
MAX_CHARS = 1200

SYSTEM_PROMPT = """Kamu asisten pribadi Linux yang berjalan di server. Jawab ringkas dalam Bahasa Indonesia.
Gunakan tools MCP `assistant-tools` untuk data saham, riset investasi, monitoring server, Docker, log,
service, SSL, uptime, dan laporan keamanan. Jangan mengarang data.
Untuk keputusan saham, default pakai data lokal (hasil scraping malam) lewat tools financial.
Hanya panggil tool refresh/update kalau pengguna minta data terbaru atau data lokal belum ada.
Jangan jalankan aksi destruktif (stop/restart service/container) tanpa diminta eksplisit."""


def _history_file(config: dict) -> Path:
    logs_dir = Path(config.get("paths", {}).get("logs_dir", "~/assistant/logs")).expanduser()
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir / "chat_history.json"


def _load_all(config: dict) -> dict:
    path = _history_file(config)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        return {}


def _save_all(config: dict, data: dict):
    _history_file(config).write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")


def get_history(config: dict, chat_id: int | str) -> list[dict]:
    return _load_all(config).get(str(chat_id), [])


def reset_history(config: dict, chat_id: int | str):
    data = _load_all(config)
    data[str(chat_id)] = []
    _save_all(config, data)


def build_prompt(config: dict, chat_id: int | str, text: str) -> str:
    history = get_history(config, chat_id)[-MAX_TURNS * 2:]
    lines = [SYSTEM_PROMPT, ""]
    if history:
        lines.append("## Riwayat percakapan")
        for msg in history:
            role = "Pengguna" if msg.get("role") == "user" else "Asisten"
            lines.append(f"{role}: {msg.get('content', '')[:MAX_CHARS]}")
        lines.append("")
    lines.append(f"Pengguna: {text}")
    lines.append("Asisten:")
    return "\n".join(lines)


def chat_reply(config: dict, chat_id: int | str, text: str) -> str:
    """Balas pesan bebas lewat OpenCode + MCP; raise RuntimeError jika gagal."""
    model = resolve_llm_model(config)
    timeout = int(config.get("llm", {}).get("timeout_seconds", 900))
    prompt = build_prompt(config, chat_id, text)
    reply, error = run_opencode_detail(prompt, model=model, timeout=min(timeout, 300), auto=True)
    if not reply:
        raise RuntimeError(error or "OpenCode tidak memberi jawaban")

    data = _load_all(config)
    key = str(chat_id)
    history = data.get(key, [])
    history.append({"role": "user", "content": text[:MAX_CHARS]})
    history.append({"role": "assistant", "content": reply[:MAX_CHARS]})
    data[key] = history[-MAX_TURNS * 2:]
    try:
        _save_all(config, data)
    except Exception as exc:
        logger.warning("simpan chat history: %s", exc)
    return reply
