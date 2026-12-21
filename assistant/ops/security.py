"""Laporan keamanan server mingguan (SSH auth log, btmp) + render tabel PNG."""

import gzip
import io
import logging
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from assistant.ops.host import host_hostname, host_log_dir

logger = logging.getLogger(__name__)

IP_RE = r"(\d{1,3}(?:\.\d{1,3}){3})"
RE_FAILED = re.compile(rf"Failed password for (?:invalid user )?(\S+) from {IP_RE}")
RE_INVALID = re.compile(rf"Invalid user (\S+) from {IP_RE}")
RE_ACCEPTED = re.compile(
    rf"Accepted (publickey|password) for (\S+) from {IP_RE}(?: port \d+)?(?:\s+ssh2:?\s*(.*))?$"
)
RE_KEY = re.compile(r"(RSA|ED25519|ECDSA|DSA)?\s*(SHA256:[A-Za-z0-9+/=]+)")
RE_ISO_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
RE_SYS_DATE = re.compile(r"^([A-Z][a-z]{2}\s+\d{1,2})")


def _day_key(line: str, now: datetime) -> str:
    m = RE_ISO_DATE.match(line)
    if m:
        return m.group(1)
    m = RE_SYS_DATE.match(line)
    if m:
        return f"{now.year} {m.group(1)}"
    return "unknown"


def _iter_log_lines(days: int, now: datetime, warnings: list[str]):
    """Baca auth.log/secure (termasuk rotasi .gz); fallback journalctl."""
    candidates: list[Path] = []
    log_dir = host_log_dir()
    for name in ("auth.log", "secure"):
        p = log_dir / name
        if p.exists():
            candidates.append(p)
        for rotated in sorted(log_dir.glob(p.name + "*")):
            if rotated not in candidates and rotated.is_file():
                candidates.append(rotated)
    cutoff = now - timedelta(days=days)
    read_any = False

    for path in candidates:
        try:
            if path.suffix == ".gz":
                opener = gzip.open
            else:
                opener = open
            with opener(path, "rt", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            read_any = True
            # filter tanggal ISO bila ada; syslog klasik tetap dipakai
            iso_dates = [RE_ISO_DATE.match(ln) for ln in lines[:20]]
            if iso_dates and all(iso_dates):
                for ln in lines:
                    m = RE_ISO_DATE.match(ln)
                    if m:
                        try:
                            d = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=now.tzinfo)
                            if d >= cutoff:
                                yield ln
                        except ValueError:
                            yield ln
            else:
                yield from lines
        except (OSError, PermissionError, EOFError) as exc:
            warnings.append(f"{path}: {exc}")

    if not read_any and shutil.which("journalctl"):
        try:
            res = subprocess.run(
                ["journalctl", "--no-pager", "-u", "ssh", "-u", "sshd",
                 "--since", f"{days} days ago"],
                capture_output=True, text=True, timeout=30,
            )
            if res.returncode == 0 and res.stdout:
                yield from res.stdout.splitlines(keepends=True)
        except Exception as exc:
            warnings.append(f"journalctl: {exc}")


def _count_btmp(warnings: list[str]) -> tuple[int, list[str]]:
    log_dir = host_log_dir()
    paths = [log_dir / "btmp"]
    paths += sorted(log_dir.glob("btmp.*"))
    total = 0
    details = []
    for path in paths:
        if not path.exists():
            continue
        count = 0
        try:
            if path.suffix == ".gz":
                info = gzip.open(path, "rt", errors="ignore").read()
                count = len(info.splitlines())
            elif shutil.which("lastb"):
                res = subprocess.run(
                    ["lastb", "-f", str(path)], capture_output=True, text=True, timeout=20,
                )
                if res.returncode == 0:
                    count = sum(
                        1 for ln in res.stdout.splitlines()
                        if ln.strip() and "begins" not in ln.lower()
                    )
                else:
                    warnings.append(f"lastb {path}: {res.stderr.strip()[:120]}")
            else:
                count = max(0, (path.stat().st_size - 1) // 384)
        except (OSError, PermissionError) as exc:
            warnings.append(f"{path}: {exc}")
            continue
        if count:
            total += count
            details.append((path.name, count))
    return total, details


def parse_security(days: int = 7, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now().astimezone()
    warnings: list[str] = []
    attempts = failed = invalid = 0
    attacker_ips: set[str] = set()
    failed_by_day: dict[str, int] = {}
    success_pubkey = success_password = 0
    keys: list[str] = []
    logins: list[dict] = []

    for line in _iter_log_lines(days, now, warnings):
        m_fail = RE_FAILED.search(line)
        if m_fail:
            failed += 1
            attempts += 1
            attacker_ips.add(m_fail.group(2))
            day = _day_key(line, now)
            failed_by_day[day] = failed_by_day.get(day, 0) + 1
            if "invalid user" in line.lower():
                invalid += 1
            continue
        m_inv = RE_INVALID.search(line)
        if m_inv:
            invalid += 1
            attempts += 1
            attacker_ips.add(m_inv.group(2))
            continue
        m_ok = RE_ACCEPTED.search(line.strip())
        if m_ok:
            method, user, ip, extra = m_ok.groups()
            key = ""
            if method == "publickey":
                success_pubkey += 1
                km = RE_KEY.search(extra or "")
                if km:
                    key = f"{km.group(1) + ' ' if km.group(1) else ''}{km.group(2)}"
                    if key not in keys:
                        keys.append(key)
            else:
                success_password += 1
            logins.append({"user": user, "ip": ip, "method": method, "key": key})

    peak_day, peak_count = ("-", 0)
    if failed_by_day:
        peak_day, peak_count = max(failed_by_day.items(), key=lambda x: x[1])

    btmp_total, btmp_details = _count_btmp(warnings)
    unique_ips = len(attacker_ips)
    return {
        "generated_at": now.isoformat(),
        "days": days,
        "hostname": host_hostname(),
        "ssh_attempts": attempts,
        "failed_password": failed,
        "invalid_user": invalid,
        "unique_attacker_ips": unique_ips,
        "peak_day": peak_day,
        "peak_failed": peak_count,
        "success_total": success_pubkey + success_password,
        "success_publickey": success_pubkey,
        "success_password": success_password,
        "keys": keys,
        "logins": logins[:20],
        "btmp_total": btmp_total,
        "btmp_details": btmp_details,
        "warnings": warnings,
    }


def report_rows(report: dict) -> list[dict]:
    keys_text = ", ".join(report["keys"][:2]) or "-"
    if len(report["keys"]) > 2:
        keys_text += f" (+{len(report['keys']) - 2})"
    if report["success_publickey"]:
        success_value = f"{report['success_total']:,} — publickey ({keys_text})"
    else:
        success_value = f"{report['success_total']:,}"
    btmp_value = f"~{report['btmp_total']:,}"
    if report["btmp_details"]:
        btmp_value += " (" + " + ".join(f"{n:,} di {name}" for name, n in report["btmp_details"][:2]) + ")"
    peak_value = f"{report['peak_failed']:,} failed password/hari"
    if report["peak_day"] != "-":
        peak_value += f" ({report['peak_day']})"
    return [
        {"label": "Baris serangan/percobaan SSH", "value": f"{report['ssh_attempts']:,}", "color": "orange"},
        {"label": "Failed password", "value": f"{report['failed_password']:,}", "color": "orange"},
        {"label": "Invalid user", "value": f"~{report['invalid_user']:,}", "color": "orange"},
        {"label": "Unique IP penyerang", "value": f"{report['unique_attacker_ips']:,}", "color": "orange"},
        {"label": "Puncak", "value": peak_value, "color": "orange"},
        {"label": "Login sukses", "value": success_value, "color": "green"},
        {"label": "Login sukses via password", "value": f"{report['success_password']:,}", "color": "orange"},
        {"label": "Record gagal di btmp", "value": btmp_value, "color": "orange"},
    ]


def format_text(report: dict) -> str:
    rows = report_rows(report)
    width = max(len(r["label"]) for r in rows) + 2
    lines = [
        f"Laporan Keamanan Server — {report['hostname']}",
        f"Periode: {report['days']} hari terakhir ({report['generated_at'][:10]})",
        "",
        f"{'Metrik'.ljust(width)} | Jumlah",
        f"{'-' * width}-+{'-' * 30}",
    ]
    for r in rows:
        lines.append(f"{r['label'].ljust(width)} | {r['value']}")
    if report["warnings"]:
        lines.append("")
        lines.append("Catatan: " + "; ".join(report["warnings"][:3]))
    return "\n".join(lines)


def _load_font(size: int):
    from PIL import ImageFont
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_table_png(report: dict) -> bytes:
    """Render tabel 2 kolom mirip laporan HTML; return bytes PNG."""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("Pillow belum terinstal") from exc

    rows = report_rows(report)
    font = _load_font(15)
    header_font = _load_font(15)
    title_font = _load_font(17)
    pad = 14
    row_h = 40
    label_col_w = 280
    value_widths = [font.getlength(r["value"]) for r in rows]
    value_col_w = int(max(420, min(760, max(value_widths) + pad * 2)))
    width = label_col_w + value_col_w
    top = 48
    height = top + row_h * (len(rows) + 2) + 28

    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    colors = {
        "orange": (194, 102, 18),
        "green": (26, 133, 62),
        "dark": (30, 34, 38),
        "muted": (100, 108, 118),
        "grid": (210, 214, 220),
    }
    draw.text((pad, 14), f"Laporan Keamanan Server — {report['hostname']} ({report['days']} hari)", fill=colors["dark"], font=title_font)

    # header
    y = top
    draw.rectangle([0, y, width - 1, y + row_h], outline=colors["grid"], fill=(250, 250, 250))
    draw.line([label_col_w, y, label_col_w, height - 28], fill=colors["grid"], width=1)
    draw.text((pad, y + 10), "Metrik", fill=colors["orange"], font=header_font)
    draw.text((label_col_w + pad, y + 10), "Jumlah", fill=colors["orange"], font=header_font)
    y += row_h

    for r in rows:
        draw.rectangle([0, y, width - 1, y + row_h], outline=colors["grid"])
        draw.text((pad, y + 10), r["label"], fill=colors["dark"], font=font)
        draw.text((label_col_w + pad, y + 10), r["value"], fill=colors[r["color"]], font=font)
        y += row_h

    draw.line([0, y, width - 1, y], fill=colors["grid"], width=1)
    note = f"Dibuat: {report['generated_at'][:19]}"
    draw.text((pad, y + 8), note, fill=colors["muted"], font=_load_font(12))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_report(config: Optional[dict] = None, days: Optional[int] = None) -> dict:
    if days is None:
        days = int((config or {}).get("security", {}).get("days", 7))
    return parse_security(days=days)
