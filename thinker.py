"""Thinker: memanggil opencode untuk berpikir dan menghasilkan rencana implementasi."""

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_OPENCODE = shutil.which("opencode") or "opencode"

PROMPT_TEMPLATE = """Anda adalah asisten pemrograman pribadi yang sangat ahli.
Tugas Anda adalah menganalisis permintaan pengguna dan membuat rencana implementasi yang detail dan siap eksekusi.

## PENGETAHUAN PROYEK:
{knowledge_context}

## TUGAS DARI PENGGUNA:
{task}

## INSTRUKSI:
Buat rencana implementasi lengkap dalam bahasa MARKDOWN.
Jawab HANYA dengan teks markdown, tanpa pembuka atau penutup.
JANGAN gunakan tools apa pun — cukup tulis teks saja.

Format markdown HARUS mengikuti struktur berikut (jangan ubah nama section):

# [Judul Rencana — deskripsi singkat tugas]

## Analisis
- Pemahaman tentang tugas yang diberikan (2-3 kalimat)
- Dampak perubahan terhadap sistem yang ada

## Langkah Implementasi

### Langkah 1: [Nama Langkah]
- **File**: `path/ke/file`
- **Tujuan**: apa yang ingin dicapai
- **Perubahan**: deskripsi perubahan yang dilakukan
- **Kode**:
```[bahasa]
kode yang diperlukan (jika ada)
```

### Langkah 2: [Nama Langkah]
(dst. untuk setiap langkah)

## File Terdampak
| File | Jenis Perubahan | Deskripsi |
|------|----------------|-----------|
| `path/file_a` | Ubah | deskripsi perubahan |
| `path/file_b` | Baru | file baru dibuat |

## Catatan
- Hal yang perlu diperhatikan
- Potensi masalah dan mitigasinya

## ATURAN BAHASA:
- Deskripsi dan penjelasan → **Bahasa Indonesia**
- Nama file, class, fungsi, variabel, route, endpoint → **TULIS APA ADANYA** (jangan diterjemahkan)
- Istilah teknis (middleware, migration, dependency injection, dll.) → boleh bahasa Inggris (sesuai kebiasaan developer)
- Kode → tulis apa adanya
"""


def load_knowledge(config: dict) -> str:
    """Muat semua file knowledge menjadi satu string context."""
    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser()
    if not knowledge_dir.exists():
        return "_Belum ada knowledge proyek. Jalankan scanner terlebih dahulu._"

    parts: list[str] = []
    for md_file in sorted(knowledge_dir.rglob("*.md")):
        try:
            content = md_file.read_text(encoding="utf-8")
            rel = md_file.relative_to(knowledge_dir)
            parts.append(f"## {rel}\n\n{content}")
        except Exception:
            continue

    if not parts:
        return "_Tidak ada file knowledge ditemukan._"

    return "\n\n---\n\n".join(parts)


def slugify(text: str) -> str:
    """Konversi teks menjadi slug untuk nama file."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[-\s]+", "-", text)
    return text[:80]


def extract_plan(stdout: str) -> str:
    """Ekstrak teks rencana dari output NDJSON opencode run --format json."""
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

        if event.get("type") == "assistant":
            msg = event.get("message", {})
            content = msg.get("content", "")
            thinking = msg.get("thinking", False)
            if content and not thinking:
                plan_parts.append(content)

    return "\n".join(plan_parts).strip()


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


def think(task: str, config: dict) -> tuple[str, Optional[Path]]:
    """
    Proses tugas, hasilkan rencana.

    Returns:
        (ringkasan_untuk_telegram, path_file_rencana | None)
    """
    knowledge_context = load_knowledge(config)
    prompt = PROMPT_TEMPLATE.format(knowledge_context=knowledge_context, task=task)

    try:
        result = subprocess.run(
            [
                _OPENCODE,
                "run",
                "-m",
                config["llm"]["model"],
                "--format",
                "json",
                prompt,
            ],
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
