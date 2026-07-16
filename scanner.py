"""Scanner: menganalisis proyek di repos/ dan menghasilkan knowledge markdown."""

import json
import logging
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

_OPENCODE = (
    shutil.which("opencode")
    or shutil.which("opencode", path=str(Path("~/.opencode/bin").expanduser()))
    or "opencode"
)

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


def _is_source_path(project_path: Path, rel_path: str) -> bool:
    parts = tuple(Path(rel_path).parts)
    if _should_skip(parts):
        return False
    fname = Path(rel_path).name
    if fname in ALWAYS_INCLUDE:
        return True
    ext = Path(rel_path).suffix.lower()
    if ext in INCLUDE_EXTS:
        return True
    return any(fname.endswith(e) for e in [".blade.php", ".service.ts", ".module.ts"])


def _git_commit(project_path: Path) -> str | None:
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                           timeout=10, cwd=str(project_path))
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _git_diff_names(project_path: Path, prev_commit: str) -> list[str]:
    try:
        r = subprocess.run(["git", "diff", "--name-only", prev_commit, "HEAD"],
                           capture_output=True, text=True, timeout=30, cwd=str(project_path))
        if r.returncode != 0:
            return []
        return [f.strip() for f in r.stdout.split("\n") if f.strip()]
    except Exception:
        return []


def _scan_state_path(knowledge_dir: Path) -> Path:
    return knowledge_dir / ".scan_state.json"


def _load_scan_state(knowledge_dir: Path) -> dict:
    try:
        return json.loads(_scan_state_path(knowledge_dir).read_text())
    except Exception:
        return {}


def _save_scan_state(knowledge_dir: Path, commit: str):
    _scan_state_path(knowledge_dir).write_text(json.dumps({"commit": commit}))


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
    limit = config["llm"].get("cost_limit", 0)
    if limit <= 0:
        return True, ""

    current = get_total_cost()
    if current is None:
        return True, ""

    today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    logs_dir = Path(config["paths"]["logs_dir"]).expanduser()
    state_file = logs_dir / ".budget_state.json"

    try:
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
    except Exception:
        state = {}

    if state.get("date") != today:
        state = {"date": today, "start_cost": current}
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state))

    start_cost = state.get("start_cost", current)
    used_today = current - start_cost
    remaining = limit - used_today

    if remaining <= 0:
        return False, f"💰 Budget hari ini habis: ${used_today:.2f} / ${limit:.2f}"

    return True, f"💰 Budget hari ini: ${used_today:.2f} / ${limit:.2f} (sisa ${remaining:.2f})"


def build_scan_prompt(
    project_name: str, project_path: Path, groups: dict[str, list[str]], knowledge_dir: Path
) -> str:
    tree_lines: list[str] = []
    for module, files in sorted(groups.items()):
        tree_lines.append(f"### {module}/")
        for f in sorted(files):
            tree_lines.append(f"  - {f}")
    file_tree = "\n".join(tree_lines)

    return f"""ANDA ADALAH KNOWLEDGE ENGINE untuk "{project_name}".
Path proyek: {project_path}
Output: {knowledge_dir}/

## STRUKTUR FILE SUMBER:
{file_tree}

## TUGAS:
1. **Baca** file-file di atas (prioritas: config, entry point, route, model, controller, view)
2. **Analisis**: fitur/modul bisnis, alur data, tech stack, pola arsitektur
3. **Tulis knowledge files** di {knowledge_dir}/:

**overview.md** — Judul, deskripsi, tech stack, struktur direktori kode, daftar fitur + deskripsi 1-2 kalimat

**<nama-fitur>.md** — Per fitur: deskripsi (Bahasa Indonesia), daftar file terkait, fungsi tiap file (1-2 kalimat), relasi antar file, endpoint API (jika ada)

## ATURAN:
- Deskripsi: **Bahasa Indonesia**. Nama file/class/function/endpoint: **TULIS APA ADANYA**
- Fokus pada **kode bisnis**, bukan boilerplate
- Jangan tulis ulang kode, jelaskan fungsinya
- Hanya tulis file di {knowledge_dir}/
- Proyek kecil (1-2 fitur): cukup overview.md saja
"""


def build_incremental_prompt(
    project_name: str, project_path: Path, changed_files: list[str], knowledge_dir: Path
) -> str:
    changed_list = "\n".join(f"  - {f}" for f in changed_files[:80])
    trunc_note = f"\n  ... dan {len(changed_files) - 80} file lainnya" if len(changed_files) > 80 else ""

    return f"""ANDA ADALAH KNOWLEDGE ENGINE untuk "{project_name}".
Path proyek: {project_path}
Output: {knowledge_dir}/

## FILE YANG BERUBAH:
{changed_list}{trunc_note}

## TUGAS (INCREMENTAL UPDATE):
1. **Baca** hanya file-file yang berubah di atas (Read tool)
2. **Baca** file knowledge yang sudah ada di {knowledge_dir}/*.md
3. **Update** knowledge: tambah fitur baru, perbarui yang berubah, hapus yang sudah tidak relevan
4. Jika ada fitur baru, buat `<nama-fitur>.md` baru
5. Perbarui `overview.md` jika struktur/tech stack/fitur berubah

## ATURAN:
- Deskripsi: **Bahasa Indonesia**. Nama file/class/function/endpoint: **TULIS APA ADANYA**
- Fokus pada **kode bisnis**, bukan boilerplate
- Jangan tulis ulang kode, jelaskan fungsinya
- Hanya tulis file di {knowledge_dir}/
"""


def scan_project(project_name: str, project_path: Path, knowledge_dir: Path, config: dict, force_full: bool = False) -> str:
    if not project_path.exists():
        return f"❌ Direktori proyek tidak ditemukan: {project_path}"

    knowledge_dir.mkdir(parents=True, exist_ok=True)

    groups = list_source_files(project_path)
    if not groups:
        return f"⚠️  Tidak ada file sumber di {project_name}"

    total_files = sum(len(files) for files in groups.values())
    current_commit = _git_commit(project_path)

    if current_commit and not force_full:
        state = _load_scan_state(knowledge_dir)
        prev_commit = state.get("commit")
        if prev_commit == current_commit:
            return f"✅ {project_name} — tidak ada perubahan sejak scan terakhir ({current_commit[:8]})"

        if prev_commit:
            diff_files = _git_diff_names(project_path, prev_commit)
            source_changed = [f for f in diff_files if _is_source_path(project_path, f)]
            if not source_changed:
                _save_scan_state(knowledge_dir, current_commit)
                return f"✅ {project_name} — tidak ada perubahan file sumber ({current_commit[:8]})"

            logger.info("Memindai %s — %d file berubah dari %d total", project_name, len(source_changed), total_files)
            budget_ok, budget_msg = check_budget(config)
            if not budget_ok:
                return f"⏭️  {project_name} dilewati — {budget_msg}"
            prompt = build_incremental_prompt(project_name, project_path, source_changed, knowledge_dir)
        else:
            logger.info("Memindai %s — scan penuh pertama, %d file", project_name, total_files)
            budget_ok, budget_msg = check_budget(config)
            if not budget_ok:
                return f"⏭️  {project_name} dilewati — {budget_msg}"
            prompt = build_scan_prompt(project_name, project_path, groups, knowledge_dir)
    else:
        logger.info("Memindai %s — scan penuh, %d file", project_name, total_files)
        budget_ok, budget_msg = check_budget(config)
        if not budget_ok:
            return f"⏭️  {project_name} dilewati — {budget_msg}"
        prompt = build_scan_prompt(project_name, project_path, groups, knowledge_dir)

    try:
        cmd = [_OPENCODE, "run", "-m", config["llm"]["model"],
               "--format", "json", "--dangerously-skip-permissions",
               "--dir", str(project_path)]
        if config["llm"].get("variant"):
            cmd += ["--variant", config["llm"]["variant"]]
        cmd.append(prompt)
        result = subprocess.run(
            cmd,
            capture_output=True, text=True,
            timeout=config["llm"]["timeout_seconds"],
        )
    except subprocess.TimeoutExpired:
        return f"⏰ Timeout saat memindai {project_name} (>{config['llm']['timeout_seconds']} detik)"
    except FileNotFoundError:
        return "❌ opencode CLI tidak ditemukan. Pastikan opencode sudah terinstal."

    if result.returncode != 0:
        return f"❌ Error opencode untuk {project_name}:\n{result.stderr[-500:]}"

    if current_commit:
        _save_scan_state(knowledge_dir, current_commit)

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
