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

def server_health() -> dict:
    data: dict = {"hostname": socket.gethostname(), "timestamp": datetime.now(timezone.utc).astimezone().isoformat()}
    try:
        import psutil
        data["cpu_percent"] = psutil.cpu_percent(interval=0.2)
        data["cpu_count"] = psutil.cpu_count(logical=True)
        mem = psutil.virtual_memory()
        data["memory"] = {
            "total": mem.total, "used": mem.used, "available": mem.available,
            "percent": mem.percent,
        }
        swap = psutil.swap_memory()
        data["swap"] = {"total": swap.total, "used": swap.used, "percent": swap.percent}
        disks = []
        for part in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(part.mountpoint)
                disks.append({
                    "mount": part.mountpoint, "device": part.device, "fstype": part.fstype,
                    "total": usage.total, "used": usage.used, "free": usage.free,
                    "percent": usage.percent,
                })
            except OSError:
                continue
        data["disks"] = disks
        data["uptime_seconds"] = max(0, time.time() - psutil.boot_time())
        data["boot_time"] = datetime.fromtimestamp(psutil.boot_time(), timezone.utc).astimezone().isoformat()
        data["process_count"] = len(psutil.pids())
    except ImportError:
        # Fallback stdlib tanpa psutil.
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
        data["load_avg"] = list(load)
        data["cpu_count"] = os.cpu_count() or 1
        data["cpu_percent"] = round(min(100.0, load[0] / data["cpu_count"] * 100), 1) if hasattr(os, "getloadavg") else None
        meminfo = {}
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                key, val = line.split(":", 1)
                meminfo[key] = int(val.strip().split()[0]) * 1024
        except Exception:
            pass
        total = meminfo.get("MemTotal", 0)
        avail = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        data["memory"] = {
            "total": total, "used": total - avail, "available": avail,
            "percent": round((total - avail) / total * 100, 1) if total else None,
        }
        try:
            usage = shutil.disk_usage("/")
            data["disks"] = [{
                "mount": "/", "device": "/", "fstype": "root",
                "total": usage.total, "used": usage.used, "free": usage.free,
                "percent": round(usage.used / usage.total * 100, 1) if usage.total else None,
            }]
        except OSError:
            data["disks"] = []
        try:
            stat = Path("/proc/uptime").read_text().split()[0]
            data["uptime_seconds"] = float(stat)
        except Exception:
            pass

    try:
        loads = os.getloadavg()
        data["load_avg"] = [round(x, 2) for x in loads]
    except (OSError, AttributeError):
        data["load_avg"] = None

    temps = []
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            temps.append(round(int(zone.read_text().strip()) / 1000.0, 1))
        except (OSError, ValueError):
            continue
    if temps:
        data["temperature_c"] = temps
    return data


def _fmt_bytes(value: Optional[float]) -> str:
    if value is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.1f}{unit}"
        value /= 1024.0
    return str(value)


def _fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    return f"{days}h {hours}j {minutes}m"


def format_health(data: dict) -> str:
    mem = data.get("memory", {})
    lines = [
        f"🖥️ *Server Health — {data.get('hostname', '?')}*",
        f"🕒 Uptime: {_fmt_duration(data.get('uptime_seconds'))}",
        f"⚙️ CPU: {data.get('cpu_percent', '?')}% ({data.get('cpu_count', '?')} core) │ load: {data.get('load_avg')}",
        f"🧠 RAM: {mem.get('percent', '?')}% — {_fmt_bytes(mem.get('used'))} / {_fmt_bytes(mem.get('total'))}",
    ]
    swap = data.get("swap") or {}
    if swap.get("total"):
        lines.append(f"💾 Swap: {swap.get('percent', '?')}% — {_fmt_bytes(swap.get('used'))} / {_fmt_bytes(swap.get('total'))}")
    for d in data.get("disks", []):
        lines.append(
            f"📀 Disk `{d['mount']}`: {d.get('percent', '?')}% — "
            f"{_fmt_bytes(d.get('used'))} / {_fmt_bytes(d.get('total'))}"
        )
    if data.get("temperature_c"):
        lines.append(f"🌡️ Suhu: {', '.join(str(x) + '°C' for x in data['temperature_c'])}")
    if data.get("process_count"):
        lines.append(f"📦 Proses: {data['process_count']}")
    return "\n".join(lines)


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


def format_docker(result: dict) -> str:
    if not result.get("ok"):
        return f"❌ Docker: {result.get('error', 'gagal')}"
    if "containers" in result:
        if not result["containers"]:
            return "🐳 Docker: tidak ada container."
        lines = ["🐳 *Docker Container:*", "| Nama | State | Image |", "|---|---|---|"]
        for c in result["containers"]:
            lines.append(f"| {c['name']} | {c['state']} | {str(c['image'])[:40]} |")
        return "\n".join(lines)
    if "logs" in result:
        return f"📜 *Log {result['container']}:*\n```\n{result['logs'][-3500:]}\n```"
    if "output" in result:
        return f"🔎 *Inspect {result['container']}:*\n```\n{result['output'][-3500:]}\n```"
    return f"✅ Docker {result.get('action')} `{result.get('container')}` berhasil."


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


def format_services(result: dict) -> str:
    if not result.get("ok"):
        return f"❌ Service: {result.get('error', 'gagal')}"
    services = result.get("services", [])
    if not services:
        return "⚙️ Tidak ada data service."
    lines = ["⚙️ *Service Monitor:*", "| Unit | State | Sub | Enabled |", "|---|---|---|---|"]
    for s in services:
        icon = "🟢" if s.get("active") == "active" else ("🔴" if s.get("active") in ("failed", "inactive", "missing") else "⚪")
        lines.append(f"| {icon} {s.get('unit')} | {s.get('active')} | {s.get('sub', '')} | {s.get('enabled', '')} |")
    return "\n".join(lines)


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


def format_logs(result: dict) -> str:
    if not result.get("ok"):
        return f"❌ Log analyzer: {result.get('error', 'gagal')}"
    c = result["counts"]
    lines = [
        f"📜 *Log Analyzer — {result['source']}*",
        f"Total: {result['total']} │ error: {c['error']} │ warning: {c['warning']}",
        "",
        "*Pola tersering:*",
    ]
    for item in result.get("top_patterns", []):
        lines.append(f"• {item['count']}x `{item['pattern'][:120]}`")
    if result.get("lines"):
        lines.append("\n*Baris terakhir:*")
        lines.append("```\n" + "\n".join(result["lines"])[-2500:] + "\n```")
    return "\n".join(lines)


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


def format_ssl(result: dict) -> str:
    if not result.get("results"):
        return f"🔒 SSL Monitor: {result.get('note') or 'tidak ada domain.'}"
    lines = ["🔒 *SSL Monitor:*", "| Domain | Status | Sisa hari |", "|---|---|---|"]
    for r in result["results"]:
        if r.get("days_left") is not None:
            icon = "🟢" if r["days_left"] > 14 else ("🟡" if r["days_left"] > 0 else "🔴")
            lines.append(f"| {r['domain']} | {icon} {r.get('status')} | {r['days_left']} |")
        else:
            lines.append(f"| {r['domain']} | 🔴 error | - |")
            if r.get("error") or r.get("verify_error"):
                lines.append(f"  └ {r.get('error') or r.get('verify_error')}"[:120])
    return "\n".join(lines)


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


def format_uptime(result: dict) -> str:
    lines = [
        "⏱️ *Uptime Monitor*",
        f"Uptime host: {_fmt_duration(result.get('uptime_seconds'))}",
        f"Boot: {result.get('boot_time') or '?'}",
    ]
    for c in result.get("urls", []):
        if c.get("ok"):
            lines.append(f"🟢 {c['url']} — HTTP {c['status']} ({c['latency_ms']}ms)")
        else:
            lines.append(f"🔴 {c['url']} — {c.get('error') or c.get('status')} ({c.get('latency_ms', '?')}ms)")
    if not result.get("urls"):
        lines.append("_UPTIME_URLS belum diatur di .env_")
    return "\n".join(lines)
