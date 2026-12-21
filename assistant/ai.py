"""Wrapper tipis untuk OpenCode CLI: chat bersesi, tool MCP, dan pemanggilan AI biasa."""

import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
OPENCODE = (
    shutil.which("opencode")
    or shutil.which("opencode", path=str(Path("~/.opencode/bin").expanduser()))
    or "opencode"
)


def parse_events(stdout: str) -> str:
    """Ambil teks jawaban dari output --format json OpenCode."""
    parts: list[str] = []
    saw_json = False
    for line in stdout.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        saw_json = True
        etype = event.get("type", "")
        if etype == "text":
            part = event.get("part", {})
            if part.get("type") == "text" and part.get("text"):
                parts.append(part["text"])
        elif etype == "assistant":
            msg = event.get("message", {})
            if not msg.get("thinking", False) and msg.get("content"):
                parts.append(msg["content"])
        elif etype == "result" and event.get("result"):
            parts.append(str(event["result"]))
    if not parts and not saw_json:
        return stdout.strip()
    return "".join(parts).strip()


def run_opencode(
    prompt: str,
    model: str,
    timeout: int = 120,
    session: Optional[str] = None,
    auto: bool = False,
    cwd: Optional[Path] = None,
) -> Optional[str]:
    """Jalankan `opencode run`; session dipakai untuk chat interaktif."""
    cmd = [OPENCODE, "run", "-m", model, "--format", "json"]
    if session:
        cmd += ["--session", session]
    if auto:
        cmd.append("--auto")
    cmd.append(prompt)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(cwd or BASE_DIR),
        )
    except subprocess.TimeoutExpired:
        logger.error("OpenCode timeout (%ds)", timeout)
        return None
    except FileNotFoundError:
        logger.error("OpenCode CLI tidak ditemukan")
        return None

    if result.returncode != 0:
        err = result.stderr[-300:] if result.stderr else "Unknown"
        logger.error("OpenCode error: %s", err)
        return None

    text = parse_events(result.stdout)
    return text or None
