"""Akses aman ke resource host saat bot berjalan di dalam Docker.

Di container, host root di-mount read-only di /host (env HOST_ROOT) sehingga
monitoring tetap melihat server tempat assistant di-install, bukan container.
"""

import os
import socket
from pathlib import Path


def host_root() -> Path:
    configured = Path(os.getenv("HOST_ROOT", "/host"))
    return configured if configured.exists() else Path("/")


def host_path(*parts: str) -> Path:
    root = host_root()
    return root.joinpath(*parts) if root != Path("/") else Path("/").joinpath(*parts)


def host_proc() -> Path:
    configured = os.getenv("HOST_PROC")
    path = Path(configured) if configured else host_path("proc")
    return path if path.exists() else Path("/proc")


def host_sys() -> Path:
    configured = os.getenv("HOST_SYS")
    path = Path(configured) if configured else host_path("sys")
    return path if path.exists() else Path("/sys")


def host_log_dir() -> Path:
    candidate = host_path("var", "log")
    return candidate if candidate.exists() else Path("/var/log")


def host_hostname() -> str:
    try:
        name = host_path("etc", "hostname").read_text().strip()
        if name:
            return name
    except OSError:
        pass
    return socket.gethostname()
