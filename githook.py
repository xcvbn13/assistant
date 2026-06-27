"""GitHook: clone, polling, dan auto-detect repo di repos/."""

import asyncio
import logging
import os
import re
from pathlib import Path

from scanner import scan_project

logger = logging.getLogger(__name__)


async def _ssh_cmd() -> str:
    """Bangun GIT_SSH_COMMAND dengan identity file eksplisit."""
    identity = Path.home() / ".ssh" / "id_ed25519"
    return f"ssh -i {identity} -o StrictHostKeyChecking=accept-new"


async def _run_git(repo_path: Path, *args: str, timeout: int = 60) -> tuple[int, str, str]:
    """Jalankan perintah git di repo_path, balikkan (returncode, stdout, stderr)."""
    git_ssh = await _ssh_cmd()
    env = {**os.environ, "GIT_SSH_COMMAND": git_ssh}
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", *args,
            cwd=str(repo_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return proc.returncode or 0, stdout.decode().strip(), stderr.decode().strip()
    except asyncio.TimeoutError:
        logger.warning("Timeout git %s di %s", args[0], repo_path.name)
        return -1, "", "timeout"
    except FileNotFoundError:
        return -1, "", "git tidak ditemukan"
    except Exception as e:
        return -1, "", str(e)


async def _test_ssh(host: str) -> str:
    """Coba koneksi SSH ke host, balikkan debug output (stdout+stderr)."""
    identity = Path.home() / ".ssh" / "id_ed25519"
    try:
        proc = await asyncio.create_subprocess_exec(
            "ssh", "-vT", "-i", str(identity),
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "BatchMode=yes",
            f"git@{host}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        return out.decode("utf-8", errors="replace").strip()
    except asyncio.TimeoutError:
        return "timeout"
    except Exception as e:
        return str(e)


def _is_ssh_url(url: str) -> bool:
    """Deteksi apakah URL berupa SSH (git@host:org/repo.git)."""
    return url.startswith("git@") or url.startswith("ssh://")


def _extract_repo_name(url: str) -> str:
    """Ekstrak nama repo dari URL git (GitHub/GitLab/dll)."""
    name = url.rstrip("/").split("/")[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return name


def extract_branch_from_message(text: str) -> str | None:
    """Ekstrak nama branch dari pesan clone. Cari argumen setelah URL atau keyword 'branch'."""
    url = extract_url_from_message(text)
    if not url:
        return None

    remaining = text.replace(url, "", 1).strip()

    branch = re.search(r'(?:--branch|-b|branch)\s+(\S+)', remaining, re.IGNORECASE)
    if branch:
        return branch.group(1)

    SKIP_WORDS = {"clone", "repo", "dari", "untuk", "link", "project", "proyek", "di", "dengan", "ke"}

    words = [w for w in remaining.split()]
    candidates = [w.strip(".,;:!?\"'") for w in words
                  if not w.startswith("http")
                  and w.strip(".,;:!?\"'").lower() not in SKIP_WORDS]
    return candidates[0] if candidates else None


async def _ensure_ssh_key() -> str | None:
    """Generate SSH key jika belum ada. Balikkan isi public key atau None."""
    key_path = Path.home() / ".ssh" / "id_ed25519"
    pub_path = key_path.with_suffix(".pub")

    if key_path.exists() and pub_path.exists():
        return pub_path.read_text(encoding="utf-8").strip()

    key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    proc = await asyncio.create_subprocess_exec(
        "ssh-keygen", "-t", "ed25519",
        "-f", str(key_path), "-N", "", "-q",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    rc = await asyncio.wait_for(proc.wait(), timeout=15)
    if rc != 0:
        return None

    if key_path.exists():
        key_path.chmod(0o600)

    if pub_path.exists():
        pub = pub_path.read_text(encoding="utf-8").strip()
        return pub

    return None


async def clone_repo(url: str, config: dict, target_branch: str | None = None) -> str:
    """
    Clone repo dari URL ke repos/, setup bot branch, lalu scan otomatis.

    Args:
        url: URL git repo
        config: config global
        target_branch: branch yang akan di-track (default: config.git.target_branch)

    Returns: pesan hasil untuk kirim ke Telegram.
    """
    repos_dir = Path(config["paths"]["repos_dir"]).expanduser()
    try:
        repos_dir.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        return (
            f"❌ Tidak bisa menulis ke `{repos_dir}`.\n\n"
            f"Akses ditolak untuk user `{os.environ.get('USER', 'unknown')}`.\n\n"
            f"Jalankan di RPi:\n"
            f"```\nsudo chown -R $(whoami):$(whoami) {repos_dir.parent}\n```"
        )

    name = _extract_repo_name(url)
    target_path = repos_dir / name

    if target_path.exists():
        return f"⚠️  **{name}** sudah ada di repos/. Gunakan /scan untuk memindai ulang."

    host = url.split("@")[-1].split(":")[0] if _is_ssh_url(url) else None

    if _is_ssh_url(url):
        pubkey = await _ensure_ssh_key()
        if pubkey:
            logger.info("SSH key tersedia: %.50s...", pubkey)

    logger.info("Clone %s → %s", url, target_path)
    rc, _, err = await _run_git(repos_dir, "clone", "--filter=blob:none", url, name, timeout=300)
    if rc != 0:
        if "Permission denied" in err or "could not read" in err.lower() or "Host key verification" in err:
            pubkey = await _ensure_ssh_key()
            parts = [
                f"❌ Gagal clone **{name}** — RPi tidak punya akses ke repositori.\n",
                f"```\n{err[:300]}\n```\n",
                f"**Cek SSH key terdaftar:**\n",
                f"```\n{pubkey}\n```\n",
            ]
            if host:
                debug_out = await _test_ssh(host)
                parts.append("**Debug SSH:**\n")
                parts.append(f"```\n{debug_out[:400]}\n```\n")
            parts.append(
                "**Kemungkinan:**\n"
                "1. Key di atas belum terdaftar di GitHub/GitLab\n"
                "2. Key didaftarkan ke repo yang salah\n"
                "3. Key tidak punya izin read\n\n"
                f"Setelah dicek, ulangi: `/clone {url}`"
            )
            return "\n".join(parts)
        return f"❌ Gagal clone **{name}**:\n```\n{err[-400:]}\n```"

    target = target_branch or config["git"]["target_branch"]
    bot = config["git"]["bot_branch"]

    await _run_git(target_path, "fetch", "origin", timeout=60)

    rc, _, _ = await _run_git(target_path, "checkout", bot, timeout=30)
    if rc != 0:
        logger.info("Branch %s belum ada di %s, membuat dari origin/%s", bot, name, target)
        rc, _, err = await _run_git(target_path, "checkout", "-B", bot, f"origin/{target}", timeout=30)
        if rc != 0:
            rc, _, err = await _run_git(target_path, "checkout", "-b", bot, timeout=30)
            if rc != 0:
                return f"⚠️  Clone berhasil tapi gagal membuat branch `{bot}`:\n```\n{err}\n```"

    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser() / name
    scan_result = await asyncio.to_thread(scan_project, name, target_path, knowledge_dir, config)

    return (
        f"✅ **{name}** — clone berhasil.\n"
        f"🔀 Tracking `{target}` → `{bot}`\n"
        f"📝 {scan_result}"
    )


async def _check_repo(repo_path: Path, config: dict) -> str | None:
    """Periksa satu repo. Update bot branch via fast-forward, trigger scan."""
    target = config["git"]["target_branch"]
    bot = config["git"]["bot_branch"]

    rc, _, err = await _run_git(repo_path, "fetch", "origin")
    if rc != 0:
        return f"❌ {repo_path.name}: gagal fetch — {err}"

    rc, _, _ = await _run_git(repo_path, "merge-base", "--is-ancestor", bot, f"origin/{target}")
    if rc != 0:
        return None

    logger.info("Perubahan di %s — %s lebih baru dari %s", repo_path.name, target, bot)

    rc, _, err = await _run_git(
        repo_path, "fetch", ".",
        f"origin/{target}:refs/heads/{bot}",
        timeout=120,
    )
    if rc != 0:
        return f"❌ {repo_path.name}: gagal update `{bot}` — {err}"

    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser() / repo_path.name
    scan_result = await asyncio.to_thread(scan_project, repo_path.name, repo_path, knowledge_dir, config)

    return (
        f"🔄 **{repo_path.name}**: `{target}` baru → `{bot}` diperbarui.\n"
        f"📝 Knowledge: {scan_result}"
    )


async def _setup_new_repo(repo_path: Path, config: dict) -> str | None:
    """Setup repo yang baru muncul: buat bot branch + scan awal. Return pesan hasil."""
    name = repo_path.name
    target = config["git"]["target_branch"]
    bot = config["git"]["bot_branch"]

    await _run_git(repo_path, "fetch", "origin", timeout=60)

    rc, _, _ = await _run_git(repo_path, "checkout", bot, timeout=10)
    if rc == 0:
        return None

    rc, _, err = await _run_git(repo_path, "checkout", "-b", bot, f"origin/{target}", timeout=30)
    if rc != 0:
        rc, _, err = await _run_git(repo_path, "checkout", "-b", bot, timeout=30)
        if rc != 0:
            return f"❌ {name}: gagal membuat branch `{bot}` — {err}"

    logger.info("Repo baru terdeteksi: %s — dibuat branch %s", name, bot)

    knowledge_dir = Path(config["paths"]["knowledge_dir"]).expanduser() / name
    scan_result = await asyncio.to_thread(scan_project, name, repo_path, knowledge_dir, config)

    return (
        f"🆕 **{name}** — repo baru terdeteksi.\n"
        f"🔀 Branch `{bot}` dibuat dari `{target}`.\n"
        f"📝 Knowledge: {scan_result}"
    )


async def check_all_repos(config: dict) -> list[str]:
    """Periksa semua repo: setup repo baru, polling perubahan, trigger scan."""
    repos_dir = Path(config["paths"]["repos_dir"]).expanduser()
    if not repos_dir.exists():
        return []

    results: list[str] = []

    for entry in sorted(repos_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / ".git").exists():
            continue

        try:
            new_msg = await _setup_new_repo(entry, config)
            if new_msg:
                results.append(new_msg)
                continue

            msg = await _check_repo(entry, config)
            if msg:
                results.append(msg)
        except Exception as e:
            logger.error("Gagal periksa repo %s: %s", entry.name, e)
            results.append(f"❌ {entry.name}: error — {e}")

    return results


def extract_url_from_message(text: str) -> str | None:
    """Ekstrak URL git dari pesan Telegram. Return URL atau None."""
    url_match = re.search(r"(https?://[^\s]+)", text)
    if not url_match:
        return None

    url = url_match.group(1).rstrip(".")
    if any(host in url for host in ["github.com", "gitlab.com", "bitbucket.org"]):
        return url

    if url.endswith(".git"):
        return url

    return None


def is_clone_request(text: str) -> bool:
    """Deteksi apakah pesan adalah permintaan clone repo."""
    lower = text.lower().strip()
    if lower.startswith("/clone"):
        return True
    keywords = ["clone repo", "clone dari", "clone proyek", "clone project", "kloning repo"]
    return any(kw in lower for kw in keywords) and extract_url_from_message(text) is not None
