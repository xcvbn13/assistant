"""Fungsi operasional Linux: health, Docker, log, service, SSL, uptime."""

import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[A-Za-z0-9@_.:-]+$")
_DOCKER_ACTIONS = {"list", "start", "stop", "restart", "logs", "inspect"}
_SERVICE_ACTIONS = {"start", "stop", "restart", "reload"}


def _run(cmd: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} tidak ditemukan"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]} timeout setelah {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def _valid_name(value: str, what: str = "nama") -> str:
    if not value or not _NAME_RE.match(value):
        raise ValueError(f"{what} tidak valid: {value!r}")
    return value


# ── Server health ─────────────────────────────────────────────────────────────

_PSEUDO_FS = {
    "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2",
    "pstore", "securityfs", "debugfs", "tracefs", "configfs", "fusectl",
    "mqueue", "hugetlbfs", "autofs", "nsfs", "squashfs", "ramfs", "rpc_pipefs",
    "binfmt_misc", "efivarfs", "bpf", "overlay",
}


def _host_disks(root: Path, proc: Path) -> list[dict]:
    disks: list[dict] = []
    seen_devices: set[str] = set()
    # PID 1 di /host/proc = host init (menunjukkan mount namespace host, bukan container).
    mounts_file = proc / "1/mounts"
    if not mounts_file.exists():
        mounts_file = proc / "mounts"
    try:
        lines = mounts_file.read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mountpoint, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype in _PSEUDO_FS or not device.startswith("/dev/"):
            continue
        if mountpoint.startswith(("/snap/", "/var/lib/docker/", "/run/")):
            continue
        if device in seen_devices:
            continue
        mapped = root if mountpoint == "/" else root / mountpoint.lstrip("/")
        if not mapped.is_dir():
            continue
        try:
            st = os.statvfs(mapped)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total <= 0:
            continue
        free = st.f_bavail * st.f_frsize
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        denom = used + free
        seen_devices.add(device)
        disks.append({
            "mount": mountpoint, "device": device, "fstype": fstype,
            "total": total, "used": used, "free": free,
            "percent": round(used / denom * 100, 1) if denom else None,
        })
    if not disks:
        try:
            usage = shutil.disk_usage(root)
            disks.append({
                "mount": "/", "device": "/", "fstype": "root",
                "total": usage.total, "used": usage.used, "free": usage.free,
                "percent": round(usage.used / usage.total * 100, 1) if usage.total else None,
            })
        except OSError:
            pass
    return disks[:20]


def _read_meminfo(proc: Path) -> dict:
    meminfo = {}
    try:
        for line in (proc / "meminfo").read_text().splitlines():
            key, val = line.split(":", 1)
            meminfo[key] = int(val.strip().split()[0]) * 1024
    except Exception:
        pass
    return meminfo


def server_health() -> dict:
    from assistant.ops.host import host_hostname, host_proc, host_root, host_sys

    root, proc, sys_dir = host_root(), host_proc(), host_sys()
    data: dict = {
        "hostname": host_hostname(),
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(),
        "source": "host" if root != Path("/") else "local",
    }
    try:
        import psutil
        if (proc / "stat").exists():
            psutil.PROCFS_PATH = str(proc)
        data["cpu_percent"] = psutil.cpu_percent(interval=0.2)
        data["cpu_count"] = psutil.cpu_count(logical=True)
        mem = psutil.virtual_memory()
        data["memory"] = {
            "total": mem.total, "used": mem.used, "available": mem.available,
            "percent": mem.percent,
        }
        swap = psutil.swap_memory()
        data["swap"] = {"total": swap.total, "used": swap.used, "percent": swap.percent}
        data["disks"] = _host_disks(root, proc)
        boot_ts = psutil.boot_time()
        data["uptime_seconds"] = max(0, time.time() - boot_ts)
        data["boot_time"] = datetime.fromtimestamp(boot_ts, timezone.utc).astimezone().isoformat()
        data["process_count"] = len(psutil.pids())
    except ImportError:
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
        data["load_avg"] = list(load)
        data["cpu_count"] = os.cpu_count() or 1
        data["cpu_percent"] = round(min(100.0, load[0] / data["cpu_count"] * 100), 1) if hasattr(os, "getloadavg") else None
        meminfo = _read_meminfo(proc)
        total = meminfo.get("MemTotal", 0)
        avail = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        data["memory"] = {
            "total": total, "used": total - avail, "available": avail,
            "percent": round((total - avail) / total * 100, 1) if total else None,
        }
        data["disks"] = _host_disks(root, proc)
        try:
            data["uptime_seconds"] = float((proc / "uptime").read_text().split()[0])
        except Exception:
            pass

    try:
        data["load_avg"] = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        data["load_avg"] = None

    temps = []
    for zone in sorted((sys_dir / "class/thermal").glob("thermal_zone*/temp")):
        try:
            temps.append(round(int(zone.read_text().strip()) / 1000.0, 1))
        except (OSError, ValueError):
            continue
    if temps:
        data["temperature_c"] = temps
    return data


# ── Docker manager ────────────────────────────────────────────────────────────

def docker_manager(action: str = "list", container: Optional[str] = None,
                   lines: int = 50) -> dict:
    action = (action or "list").lower()
    if action not in _DOCKER_ACTIONS:
        return {"ok": False, "error": f"action tidak didukung: {action}", "available": shutil.which("docker") is not None}
    if not shutil.which("docker"):
        return {"ok": False, "error": "docker CLI tidak ditemukan", "available": False}

    if action == "list":
        rc, out, err = _run(["docker", "ps", "-a", "--format", "{{json .}}"])
        if rc != 0:
            return {"ok": False, "error": err or "gagal list container", "available": True}
        import json
        containers = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            containers.append({
                "name": item.get("Names"), "image": item.get("Image"),
                "state": item.get("State"), "status": item.get("Status"),
                "ports": item.get("Ports"),
            })
        return {"ok": True, "available": True, "containers": containers}

    if not container:
        return {"ok": False, "error": f"container wajib untuk action {action}", "available": True}
    try:
        container = _valid_name(container, "container")
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "available": True}

    if action == "logs":
        lines = max(1, min(int(lines), 500))
        rc, out, err = _run(["docker", "logs", "--tail", str(lines), container])
        # docker logs menulis stderr untuk log container
        return {"ok": rc == 0, "available": True, "container": container,
                "logs": (out + ("\n" + err if err else "")).strip() if rc == 0 else (err or out), "error": None if rc == 0 else err}
    if action == "inspect":
        rc, out, err = _run(["docker", "inspect", container])
        return {"ok": rc == 0, "available": True, "container": container,
                "output": out[:4000] if rc == 0 else None, "error": None if rc == 0 else err}

    rc, out, err = _run(["docker", action, container], timeout=30)
    return {"ok": rc == 0, "available": True, "container": container,
            "action": action, "output": out or None, "error": None if rc == 0 else err}




# ── Service monitor ───────────────────────────────────────────────────────────

def service_monitor(name: Optional[str] = None, list_all: bool = False,
                    config: Optional[dict] = None) -> dict:
    if not shutil.which("systemctl"):
        return {"ok": False, "error": "systemctl tidak tersedia"}

    if list_all:
        rc, out, err = _run(["systemctl", "list-units", "--type=service", "--state=running,failed", "--no-legend", "--plain"])
        if rc != 0:
            return {"ok": False, "error": err or "gagal list service"}
        services = []
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 4:
                services.append({
                    "unit": parts[0].lstrip("●"), "load": parts[1],
                    "active": parts[2], "sub": parts[3],
                    "description": parts[4] if len(parts) > 4 else "",
                })
        return {"ok": True, "services": services}

    names = []
    if name:
        names = [x.strip() for x in name.split(",") if x.strip()]
    else:
        configured = (config or {}).get("server", {}).get("monitor_services", [])
        names = [x.strip() for x in configured if x.strip()] or ["ssh", "docker"]

    results = []
    for unit in names:
        try:
            _valid_name(unit, "unit")
        except ValueError as exc:
            results.append({"unit": unit, "active": "invalid", "error": str(exc)})
            continue
        rc, out, err = _run([
            "systemctl", "show", unit, "--no-pager",
            "--property=Id,ActiveState,SubState,MainPID,ExecMainStatus,ActiveEnterTimestamp,UnitFileState",
        ])
        props = {}
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k] = v
        state = props.get("ActiveState") or ("missing" if rc != 0 else "unknown")
        results.append({
            "unit": unit,
            "id": props.get("Id", unit),
            "active": state,
            "sub": props.get("SubState", ""),
            "pid": props.get("MainPID", ""),
            "exit_code": props.get("ExecMainStatus", ""),
            "since": props.get("ActiveEnterTimestamp", ""),
            "enabled": props.get("UnitFileState", ""),
            "error": err if rc != 0 else None,
        })
    return {"ok": True, "services": results}


def service_action(name: str, action: str) -> dict:
    action = (action or "").lower()
    if action not in _SERVICE_ACTIONS:
        return {"ok": False, "error": f"action tidak didukung: {action} (pakai: {', '.join(sorted(_SERVICE_ACTIONS))})"}
    try:
        name = _valid_name(name, "service")
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not shutil.which("systemctl"):
        return {"ok": False, "error": "systemctl tidak tersedia"}
    rc, out, err = _run(["systemctl", action, name], timeout=30)
    return {"ok": rc == 0, "service": name, "action": action,
            "output": out or None, "error": None if rc == 0 else (err or out)}




# ── Log analyzer ──────────────────────────────────────────────────────────────

def _normalize_log_line(line: str) -> str:
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?\S*\b", "<ts>", line)
    text = re.sub(r"\b[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\b", "<ts>", text)
    text = re.sub(r"\b\d+\b", "<n>", text)
    text = re.sub(r"\b[0-9a-f]{8,}\b", "<hex>", text, flags=re.I)
    return text.strip()[:220]


def log_analyzer(unit: Optional[str] = None, lines: int = 100, since: str = "1h",
                 keyword: Optional[str] = None, file: Optional[str] = None) -> dict:
    lines = max(1, min(int(lines or 100), 1000))
    raw_lines: list[str] = []
    source = ""

    if file:
        path = Path(file).expanduser().resolve()
        if ".." in str(file) or not (str(path).startswith("/var/log/") or str(path).startswith("/tmp/opencode")):
            return {"ok": False, "error": "path log hanya diizinkan di /var/log/"}
        if not path.exists():
            return {"ok": False, "error": f"file tidak ditemukan: {path}"}
        try:
            raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-lines:]
            source = str(path)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
    elif shutil.which("journalctl"):
        cmd = ["journalctl", "--no-pager", "-n", str(lines), "--since", since or "1h"]
        if unit:
            try:
                unit = _valid_name(unit, "unit")
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            cmd += ["-u", unit]
        rc, out, err = _run(cmd, timeout=20)
        if rc != 0:
            return {"ok": False, "error": err or "journalctl gagal"}
        raw_lines = out.splitlines()
        source = f"journalctl:{unit or 'all'}"
    else:
        return {"ok": False, "error": "journalctl tidak tersedia"}

    if keyword:
        kw = keyword.lower()
        raw_lines = [ln for ln in raw_lines if kw in ln.lower()]

    counts = {"error": 0, "warning": 0, "other": 0}
    freq: dict[str, int] = {}
    for ln in raw_lines:
        low = ln.lower()
        if "error" in low or "fatal" in low or "exception" in low or "failed" in low:
            counts["error"] += 1
        elif "warn" in low:
            counts["warning"] += 1
        else:
            counts["other"] += 1
        key = _normalize_log_line(ln)
        freq[key] = freq.get(key, 0) + 1

    top = sorted(freq.items(), key=lambda x: x[1], reverse=True)[:5]
    return {
        "ok": True, "source": source, "counts": counts, "total": len(raw_lines),
        "top_patterns": [{"pattern": p, "count": c} for p, c in top],
        "lines": raw_lines[-30:],
    }




# ── SSL monitor ───────────────────────────────────────────────────────────────

def _openssl_cert_info(domain: str, port: int) -> dict:
    try:
        connect = subprocess.run(
            ["openssl", "s_client", "-servername", domain, "-connect", f"{domain}:{port}"],
            input="", capture_output=True, text=True, timeout=10,
        )
        parsed = subprocess.run(
            ["openssl", "x509", "-noout", "-subject", "-issuer", "-dates"],
            input=connect.stdout, capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {"error": str(exc)}
    if parsed.returncode != 0 or not parsed.stdout:
        return {"error": parsed.stderr.strip() or "openssl gagal"}
    info = {}
    for line in parsed.stdout.splitlines():
        if line.startswith("subject="):
            info["subject"] = line.split("=", 1)[1].strip()
        elif line.startswith("issuer="):
            info["issuer"] = line.split("=", 1)[1].strip()
        elif line.startswith("notAfter="):
            info["not_after"] = line.split("=", 1)[1].strip()
        elif line.startswith("notBefore="):
            info["not_before"] = line.split("=", 1)[1].strip()
    return info


def check_ssl(domain: str, port: int = 443, timeout: int = 8) -> dict:
    domain = domain.strip().replace("https://", "").replace("http://", "").split("/")[0]
    if not re.match(r"^[A-Za-z0-9.-]+$", domain):
        return {"domain": domain, "ok": False, "error": "domain tidak valid"}
    result: dict = {"domain": domain, "port": port, "ok": False}
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((domain, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert()
        not_after = cert.get("notAfter", "")
        expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        days_left = (expires - datetime.now(timezone.utc)).days
        issuer = ", ".join(f"{k}={v}" for part in cert.get("issuer", []) for k, v in part)
        result.update({
            "ok": days_left > 0, "valid": True, "issuer": issuer,
            "not_after": expires.isoformat(), "days_left": days_left,
            "status": "expired" if days_left <= 0 else ("warning" if days_left <= 14 else "ok"),
        })
        return result
    except ssl.SSLCertVerificationError as exc:
        result["verify_error"] = str(exc)
    except Exception as exc:
        result["error"] = str(exc)

    # Tetap coba baca tanggal cert via openssl (mis. expired/self-signed).
    if shutil.which("openssl"):
        info = _openssl_cert_info(domain, port)
        if "not_after" in info:
            try:
                expires = datetime.strptime(info["not_after"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                days_left = (expires - datetime.now(timezone.utc)).days
                result.update({
                    "ok": days_left > 0, "valid": False, "issuer": info.get("issuer"),
                    "not_after": expires.isoformat(), "days_left": days_left,
                    "status": "expired" if days_left <= 0 else "warning",
                })
                return result
            except ValueError:
                pass
    result["status"] = "error"
    return result


def ssl_monitor(config: Optional[dict] = None, domains: Optional[list[str]] = None) -> dict:
    targets = domains or (config or {}).get("server", {}).get("ssl_domains", [])
    if isinstance(targets, str):
        targets = [x.strip() for x in targets.split(",") if x.strip()]
    if not targets:
        return {"ok": True, "results": [], "note": "SSL_DOMAINS belum diatur di .env"}
    results = [check_ssl(d) for d in targets]
    return {"ok": True, "results": results}




# ── Uptime monitor ────────────────────────────────────────────────────────────

def uptime_monitor(config: Optional[dict] = None) -> dict:
    try:
        seconds = float(Path("/proc/uptime").read_text().split()[0])
    except Exception:
        seconds = None
    boot = None
    if seconds is not None:
        boot = (datetime.fromtimestamp(time.time() - seconds, timezone.utc)
                .astimezone().isoformat())
    urls = (config or {}).get("server", {}).get("uptime_urls", [])
    checks = []
    for url in urls:
        started = time.monotonic()
        entry = {"url": url, "ok": False}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "assistant-uptime/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                entry.update({"ok": 200 <= resp.status < 400, "status": resp.status,
                              "latency_ms": round((time.monotonic() - started) * 1000, 1)})
        except Exception as exc:
            entry.update({"error": str(exc)[:160], "latency_ms": round((time.monotonic() - started) * 1000, 1)})
        checks.append(entry)
    return {"ok": True, "uptime_seconds": seconds, "boot_time": boot, "urls": checks}
