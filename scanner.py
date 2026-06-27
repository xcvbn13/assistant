"""Scanner: menganalisis proyek di repos/ dan menghasilkan knowledge markdown."""

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

_OPENCODE = shutil.which("opencode") or "opencode"

SKIP_DIRS = {
    "node_modules",
    "vendor",
    ".git",
    "dist",
    "build",
    ".venv",
    "__pycache__",
    ".next",
    "target",
    "storage/framework",
    "public/build",
    ".cache",
    "coverage",
    "tmp",
    "temp",
    "bower_components",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".turbo",
    ".nx",
    ".angular",
}

INCLUDE_EXTS = {
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".jsx",
    ".tsx",
    ".php",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".kts",
    ".swift",
    ".rb",
    ".yaml",
    ".yml",
    ".toml",
    ".cfg",
    ".ini",
    ".css",
    ".scss",
    ".less",
    ".html",
    ".twig",
    ".hbs",
    ".edge",
    ".sql",
    ".graphql",
    ".gql",
}

ALWAYS_INCLUDE = {
    "Dockerfile",
    "Makefile",
    "docker-compose.yml",
    "docker-compose.yaml",
    ".env.example",
    "Cargo.toml",
    "go.mod",
    "go.sum",
    "Gemfile",
    "pyproject.toml",
}


def _should_skip(parts: tuple) -> bool:
    return any(p in SKIP_DIRS for p in parts)


def list_source_files(project_path: Path) -> dict[str, list[str]]:
    """Walk project dan kelompokkan file sumber berdasarkan modul (direktori level-1)."""
    groups: dict[str, list[str]] = {}

    for fpath in sorted(project_path.rglob("*")):
        try:
            rel = fpath.relative_to(project_path)
        except ValueError:
            continue

        parts = rel.parts

        if _should_skip(parts):
            continue

        if not fpath.is_file():
            continue

        if fpath.name in ALWAYS_INCLUDE:
            include = True
        else:
            ext = fpath.suffix.lower()
            include = ext in INCLUDE_EXTS
            if not include:
                name = fpath.name.lower()
                include = any(name.endswith(e) for e in [".blade.php", ".service.ts", ".module.ts"])

        if not include:
            continue

        module = parts[0] if len(parts) > 1 else "_root"
        groups.setdefault(module, []).append(str(rel))

    return groups


def get_total_cost() -> float | None:
    """Ambil total biaya dari `opencode stats`. Kembalikan float USD, atau None jika gagal."""
    try:
        result = subprocess.run(
            [_OPENCODE, "stats"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        logger.warning("Gagal menjalankan opencode stats")
        return None

    if result.returncode != 0:
        logger.warning("opencode stats gagal: %s", result.stderr[:200])
        return None

    match = re.search(r"Total Cost\s+\$(\d+\.\d+)", result.stdout)
    if not match:
        logger.warning("Tidak dapat membaca Total Cost dari opencode stats")
        return None

    return float(match.group(1))


def check_budget(config: dict) -> tuple[bool, str]:
    """
    Periksa budget tersisa. Return (ok, message).
    - ok=True  → budget masih cukup
    - ok=False → budget habis
    """
    limit = config["llm"].get("cost_limit", 0)
    if limit <= 0:
        return True, ""

    current = get_total_cost()
    if current is None:
        return True, ""  # jika gagal baca, izinkan (anggaplah belum habis)

    if current >= limit:
        return False, f"💰 Budget habis: ${current:.2f} / ${limit:.2f}"

    remaining = limit - current
    return True, f"💰 Budget: ${current:.2f} / ${limit:.2f} (sisa ${remaining:.2f})"


def build_scan_prompt(
    project_name: str, project_path: Path, groups: dict[str, list[str]], knowledge_dir: Path
) -> str:
    """Bangun prompt untuk opencode menganalisis proyek dan menulis knowledge files."""

    tree_lines: list[str] = []
    for module, files in sorted(groups.items()):
        tree_lines.append(f"### {module}/")
        for f in sorted(files):
            tree_lines.append(f"  - {f}")

    file_tree = "\n".join(tree_lines)

    return f"""ANDA ADALAH KNOWLEDGE ENGINE untuk proyek "{project_name}".

Path proyek: {project_path}
Direktori output knowledge: {knowledge_dir}

## POHON STRUKTUR PROYEK (hanya file kode sumber):

{file_tree}

## TUGAS ANALISIS:

### Langkah 1 — Baca File Sumber
Baca setiap file di atas menggunakan tool Read. Prioritaskan membaca:
- File konfigurasi utama (package.json, composer.json, Cargo.toml, go.mod, pyproject.toml, dll.)
- File entry point (index, main, app, bootstrap)
- File routing/route
- Model / Database schema / Migration
- Controller / Handler
- View / Template / Component

### Langkah 2 — Analisis & Klasifikasi
Setelah membaca file-file, tentukan:
- Apa saja fitur/modul bisnis yang ada di proyek ini?
- Bagaimana alur data (route → controller → service → model → view)?
- Tech stack apa yang digunakan (framework, database, library utama)?
- Pola arsitektur apa yang diterapkan (MVC, hexagonal, service-repository, dll.)?

### Langkah 3 — Tulis Knowledge Files
Buat file-file markdown berikut di {knowledge_dir}/:

**overview.md** — Ringkasan proyek
- Judul dan deskripsi proyek
- Tech stack (framework, database, library penting)
- Struktur direktori kode (hanya direktori utama, tanpa dependensi)
- Daftar semua fitur/modul bisnis beserta deskripsi 1-2 kalimat

**<nama-fitur>.md** — Detail per fitur/modul bisnis

Untuk SETIAP fitur yang kamu temukan, buat satu file:
- Deskripsi fitur (dalam Bahasa Indonesia)
- Daftar file terkait dengan path relatif dari root proyek
- Penjelasan singkat fungsi setiap file (1-2 kalimat)
- Relasi antar file (contoh: `KapalController` → `KapalService` → `Kapal` model)
- Jika ada API endpoint dalam fitur tersebut, tulis daftar endpoint-nya

## ATURAN PENTING:
1. Gunakan **Bahasa Indonesia** untuk SEMUA deskripsi dan penjelasan
2. Nama file, class, function, route, API endpoint, nama kolom database: **TULIS APA ADANYA** (jangan diterjemahkan)
3. Fokus pada **KODE BISNIS**, bukan boilerplate framework atau file konfigurasi standar
4. **JANGAN** menulis ulang kode, cukup jelaskan APA fungsinya
5. Hanya buat file di {knowledge_dir}/, jangan buat file di tempat lain
6. Jika proyek kecil dan hanya punya 1-2 fitur, buat overview.md saja
"""


def scan_project(project_name: str, project_path: Path, knowledge_dir: Path, config: dict) -> str:
    """Scan satu proyek dan hasilkan knowledge files via opencode."""

    if not project_path.exists():
        return f"❌ Direktori proyek tidak ditemukan: {project_path}"

    knowledge_dir.mkdir(parents=True, exist_ok=True)

    groups = list_source_files(project_path)
    if not groups:
        return f"⚠️  Tidak ada file sumber di {project_name}"

    total_files = sum(len(files) for files in groups.values())
    logger.info("Memindai %s — %d file sumber dalam %d modul", project_name, total_files, len(groups))

    budget_ok, budget_msg = check_budget(config)
    if not budget_ok:
        return f"⏭️  {project_name} dilewati — {budget_msg}"

    prompt = build_scan_prompt(project_name, project_path, groups, knowledge_dir)

    try:
        result = subprocess.run(
            [
                _OPENCODE,
                "run",
                "-m",
                config["llm"]["model"],
                "--format",
                "json",
                "--dangerously-skip-permissions",
                "--dir",
                str(project_path),
                prompt,
            ],
            capture_output=True,
            text=True,
            timeout=config["llm"]["timeout_seconds"],
        )
    except subprocess.TimeoutExpired:
        return f"⏰ Timeout saat memindai {project_name} (>{config['llm']['timeout_seconds']} detik)"
    except FileNotFoundError:
        return "❌ opencode CLI tidak ditemukan. Pastikan opencode sudah terinstal."

    if result.returncode != 0:
        return f"❌ Error opencode untuk {project_name}:\n{result.stderr[-500:]}"

    generated_files = sorted(knowledge_dir.glob("*.md"))
    if not generated_files:
        return f"⚠️  Pemindaian {project_name} selesai tetapi tidak ada file knowledge yang dihasilkan."

    file_names = ", ".join(f.name for f in generated_files)
    prefix = f"{budget_msg} → " if budget_msg else ""
    return f"{prefix}✅ {project_name} — {len(generated_files)} file: {file_names}"


def scan_all_projects(config: dict) -> list[str]:
    """Scan semua proyek di repos/, mulai dari yang terkecil. Hentikan jika budget habis."""
    repos_dir = Path(config["paths"]["repos_dir"]).expanduser()
    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser()

    if not repos_dir.exists():
        return ["ℹ️  Direktori repos/ belum ada. Clone proyek ke direktori tersebut terlebih dahulu."]

    projects: list[tuple[int, Path]] = []
    for entry in repos_dir.iterdir():
        if entry.is_dir() and not entry.name.startswith("."):
            groups = list_source_files(entry)
            file_count = sum(len(v) for v in groups.values())
            projects.append((file_count, entry))

    projects.sort(key=lambda x: x[0])

    results: list[str] = []
    budget_exhausted = False

    for _, project_path in projects:
        name = project_path.name

        if budget_exhausted:
            results.append(f"⏭️  {name} — dilewati karena budget sudah habis")
            continue

        result = scan_project(name, project_path, knowledge_dir / name, config)
        results.append(result)

        if "💰 Budget habis" in result:
            budget_exhausted = True

    if not results:
        results.append("ℹ️  Tidak ada proyek di repos/.")

    return results
