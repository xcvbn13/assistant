"""Wrapper tipis untuk OpenCode CLI: chat, tool MCP, dan pemanggilan AI biasa."""

import json
import logging
import os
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


def build_model(model: str, variant: Optional[str] = None) -> str:
    """OpenCode v2: variant digabung ke model dengan format provider/model#variant."""
    if variant and str(variant).lower() != "default" and "#" not in model:
        return f"{model}#{variant}"
    return model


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


def extract_error(stdout: str, stderr: str) -> str:
    """Ambil pesan error dari event JSON stdout OpenCode atau stderr."""
    messages: list[str] = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "error":
            err = event.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("name") or str(err)
            else:
                msg = str(err)
            if msg and msg not in messages:
                messages.append(msg)
    if messages:
        return "; ".join(messages)
    return (stderr or "").strip()[-500:] or "OpenCode gagal tanpa pesan error"


def run_opencode_detail(
    prompt: str,
    model: str,
    timeout: int = 120,
    session: Optional[str] = None,
    auto: bool = False,
    cwd: Optional[Path] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Jalankan `opencode run`; return (text, error)."""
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
        return None, f"OpenCode timeout ({timeout}s)"
    except FileNotFoundError:
        return None, "OpenCode CLI tidak ditemukan"

    if result.returncode != 0:
        err = extract_error(result.stdout, result.stderr)
        logger.error("OpenCode error: %s", err)
        return None, err

    text = parse_events(result.stdout)
    if not text:
        err = extract_error(result.stdout, result.stderr)
        logger.error("OpenCode tanpa jawaban: %s", err)
        return None, err
    return text, None


def run_opencode(
    prompt: str,
    model: str,
    timeout: int = 120,
    session: Optional[str] = None,
    auto: bool = False,
    cwd: Optional[Path] = None,
) -> Optional[str]:
    """Jalankan `opencode run`; return teks atau None (error dicatat di log)."""
    text, error = run_opencode_detail(
        prompt, model=model, timeout=timeout, session=session, auto=auto, cwd=cwd,
    )
    if error:
        return None
    return text


def resolve_llm_model(config: Optional[dict] = None) -> str:
    if config:
        model = config.get("llm", {}).get("model")
        if model:
            return model
    return os.getenv("LLM_MODEL", "my-9router/tier-desil-5")
