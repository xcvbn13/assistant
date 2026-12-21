"""Formatter output Telegram untuk operasional server."""

from typing import Optional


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

