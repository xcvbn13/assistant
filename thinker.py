"""Thinker: memanggil opencode untuk berpikir dan menghasilkan rencana implementasi."""

import json
import re
import shutil
import subprocess
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_OPENCODE = (
    shutil.which("opencode")
    or shutil.which("opencode", path=str(Path("~/.opencode/bin").expanduser()))
    or "opencode"
)

PROMPT_TEMPLATE = """Anda adalah asisten pemrograman ahli.
Analisis permintaan pengguna dan buat rencana implementasi siap eksekusi.

## PENGETAHUAN PROYEK:
{knowledge_context}

## TUGAS:
{task}

## INSTRUKSI:
Buat rencana MARKDOWN (hanya teks, tanpa tools). Struktur:

# [Judul rencana]

## Analisis
- Pemahaman tugas (2-3 kalimat)
- Dampak terhadap sistem

## Langkah Implementasi
### Langkah 1: [Nama]
- **File**: `path/ke/file`
- **Tujuan**: apa yang dicapai
- **Perubahan**: deskripsi
  ```[bahasa]
  kode (jika ada)
  ```

(dst.)

## File Terdampak
| File | Jenis Perubahan | Deskripsi |
|------|----------------|-----------|

## Catatan
- Hal penting dan potensi masalah

## ATURAN BAHASA:
- Deskripsi: **Bahasa Indonesia**
- Nama file/class/function/variabel/route: **TULIS APA ADANYA**
- Istilah teknis: boleh bahasa Inggris
"""


def _load_overview(proj_dir: Path) -> str | None:
    overview = proj_dir / "overview.md"
    if overview.exists():
        return overview.read_text(encoding="utf-8")
    return None


def load_knowledge(config: dict, task: str = "") -> str:
    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser()
    if not knowledge_dir.exists():
        return "_Belum ada knowledge proyek._"

    task_lower = task.lower()
    task_words = set(task_lower.split())

    projects: list[tuple[int, str, Path]] = []
    for proj_dir in sorted(knowledge_dir.iterdir()):
        if not proj_dir.is_dir() or proj_dir.name.startswith("."):
            continue
        overview = _load_overview(proj_dir)
        if not overview:
            continue
        score = 0
        proj_lower = proj_dir.name.lower().replace("-", " ").replace("_", " ")
        for word in task_words:
            if len(word) >= 3 and word in proj_lower:
                score += 5
        if any(w in proj_lower for w in task_lower.split()):
            score += 3
        ov_lower = overview.lower()
        for word in task_words:
            if len(word) >= 4 and word in ov_lower:
                score += 1
        projects.append((score, proj_dir.name, proj_dir))

    projects.sort(key=lambda x: x[0], reverse=True)

    parts: list[str] = []
    relevant_count = sum(1 for s, _, _ in projects if s > 0)
    include_details = relevant_count <= 2

    for score, proj_name, proj_dir in projects:
        overview = _load_overview(proj_dir)
        if not overview:
            continue
        section = f"## Proyek: {proj_name}\n\n{overview}"

        if include_details and score > 0:
            for feature_file in sorted(proj_dir.glob("*.md")):
                if feature_file.name == "overview.md":
                    continue
                try:
                    content = feature_file.read_text(encoding="utf-8")
                    section += f"\n\n### {feature_file.stem}\n\n{content}"
                except Exception:
                    continue

        parts.append(section)

    if not parts:
        return "_Tidak ada knowledge ditemukan._"

    return "\n\n---\n\n".join(parts)


def slugify(text: str) -> str:
    """Konversi teks menjadi slug untuk nama file."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[-\s]+", "-", text)
    return text[:80]


def extract_plan(stdout: str) -> str:
    lines = stdout.strip().split("\n")
    plan_parts: list[str] = []

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue

        etype = event.get("type", "")

        if etype == "text":
            part = event.get("part", {})
            if part.get("type") == "text":
                plan_parts.append(part.get("text", ""))

        elif etype == "assistant":
            msg = event.get("message", {})
            content = msg.get("content", "")
            thinking = msg.get("thinking", False)
            if content and not thinking:
                plan_parts.append(content)

    return "".join(plan_parts).strip()


def extract_summary(plan: str, max_chars: int = 300) -> str:
    """Ekstrak ringkasan dari awal rencana untuk dikirim ke Telegram."""
    lines = plan.strip().split("\n")
    heading = ""
    body_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and not heading:
            heading = stripped.lstrip("# ").strip()
        elif stripped.startswith("## ") or stripped.startswith("### "):
            if body_lines:
                break
        else:
            if stripped and not stripped.startswith("|"):
                body_lines.append(stripped)
            if len("\n".join(body_lines)) > max_chars:
                break

    result = f"📋 **{heading}**\n\n" if heading else ""
    result += "\n".join(body_lines)
    if len(result) > max_chars + 50:
        result = result[:max_chars] + "..."
    return result or plan[:max_chars] + "..."


CORRECT_PROMPT = """Koreksi teks transkripsi suara Bahasa Indonesia berikut.
Perbaiki kesalahan kata yang salah didengar oleh speech-to-text.
JANGAN ubah maksud atau instruksi. JANGAN tambahkan informasi baru.
JANGAN beri penjelasan atau komentar apapun.
Balas HANYA dengan teks yang sudah dikoreksi.

Teks asli: {text}"""


def correct_transcription(text: str, config: dict) -> str:
    cmd = [
        _OPENCODE,
        "run",
        "-m",
        config["llm"]["model"],
    ]
    if config["llm"].get("variant"):
        cmd += ["--variant", config["llm"]["variant"]]
    cmd.append(CORRECT_PROMPT.format(text=text))
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return text
    corrected = result.stdout.strip()
    return corrected if len(corrected) >= len(text) * 0.3 else text


def think(task: str, config: dict) -> tuple[str, Optional[Path]]:
    knowledge_context = load_knowledge(config, task)

    from scanner import check_budget
    budget_ok, budget_msg = check_budget(config)
    if not budget_ok:
        return (f"⏭️  {budget_msg}", None)

    prompt = PROMPT_TEMPLATE.format(knowledge_context=knowledge_context, task=task)

    try:
        cmd = [
            _OPENCODE,
            "run",
            "-m",
            config["llm"]["model"],
            "--format",
            "json",
        ]
        if config["llm"].get("variant"):
            cmd += ["--variant", config["llm"]["variant"]]
        cmd.append(prompt)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=config["llm"]["timeout_seconds"],
        )
    except subprocess.TimeoutExpired:
        return (
            f"⏰ Timeout — opencode melebihi batas {config['llm']['timeout_seconds']} detik.",
            None,
        )
    except FileNotFoundError:
        return ("❌ opencode CLI tidak ditemukan. Pastikan opencode sudah terinstal.", None)

    if result.returncode != 0:
        err = result.stderr[-500:] if result.stderr else "Unknown error"
        return (f"❌ Error opencode:\n```\n{err}\n```", None)

    plan = extract_plan(result.stdout)
    if not plan:
        return ("⚠️  Tidak ada rencana yang dihasilkan oleh opencode.", None)

    now = datetime.now(timezone.utc).astimezone()
    slug = slugify(task)
    plan_dir = Path(config["paths"]["plans_dir"]).expanduser()
    plan_dir.mkdir(parents=True, exist_ok=True)
    plan_path = plan_dir / f"{now:%Y-%m-%d}-{slug}.md"
    plan_path.write_text(plan, encoding="utf-8")

    summary = extract_summary(plan)
    return summary, plan_path
