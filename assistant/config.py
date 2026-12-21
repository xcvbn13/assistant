"""Pemuat konfigurasi dari .env dan config.yaml."""

import os
from pathlib import Path

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # fallback minimal jika python-dotenv belum terinstal
    def load_dotenv(path):
        p = Path(path)
        if not p.exists():
            return
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "ya")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_csv(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return list(default)
    return [x.strip() for x in raw.split(",") if x.strip()]


def _parse_hhmm(raw: str, default: str) -> tuple[int, int]:
    try:
        hour, minute = str(raw).strip().split(":")[:2]
        return int(hour), int(minute)
    except (ValueError, AttributeError):
        hour, minute = default.split(":")
        return int(hour), int(minute)


def load_config() -> dict:
    load_dotenv(BASE_DIR / ".env")

    with open(BASE_DIR / "config.yaml", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    config.setdefault("paths", {})
    config.setdefault("bot", {})
    config.setdefault("stock", {})
    config.setdefault("scanner", {})
    config.setdefault("git", {})
    config.setdefault("llm", {})
    config.setdefault("stt", {})

    # Override path lewat env (dipakai Docker: /data/...).
    for env_name, key in (
        ("ASSISTANT_BASE_DIR", "base_dir"),
        ("ASSISTANT_REPOS_DIR", "repos_dir"),
        ("ASSISTANT_KNOWLEDGE_DIR", "knowledge_dir"),
        ("ASSISTANT_PLANS_DIR", "plans_dir"),
        ("ASSISTANT_LOGS_DIR", "logs_dir"),
    ):
        value = os.getenv(env_name)
        if value:
            config["paths"][key] = value

    config["bot"]["token"] = os.getenv("TELEGRAM_BOT_TOKEN", "")
    owner_raw = os.getenv("TELEGRAM_OWNER_ID", str(config["bot"].get("owner_id", 0) or 0))
    try:
        config["bot"]["owner_id"] = int(owner_raw or 0)
    except ValueError:
        config["bot"]["owner_id"] = 0

    config["llm"]["model"] = os.getenv("LLM_MODEL", config["llm"].get("model", ""))
    config["llm"]["cost_limit"] = float(os.getenv("LLM_COST_LIMIT", config["llm"].get("cost_limit", 5.0)))
    config["llm"]["timeout_seconds"] = _env_int("LLM_TIMEOUT_SECONDS", config["llm"].get("timeout_seconds", 900))

    config["stock"]["flash_model"] = os.getenv("STOCK_FLASH_MODEL", config["llm"]["model"])
    config["stock"]["pro_model"] = os.getenv("STOCK_PRO_MODEL", config["llm"]["model"])
    config["stock"]["db_path"] = os.getenv("STOCK_DB_PATH", config["stock"].get("db_path", "~/assistant/stock.db"))

    assistant_cfg = config.setdefault("assistant", {})
    assistant_cfg["timezone"] = os.getenv("TIMEZONE", assistant_cfg.get("timezone", "Asia/Jakarta"))

    # Nightly emiten scraper: default 23:00 - 04:00 waktu lokal.
    nightly = config["stock"].setdefault("nightly", {})
    nightly["enabled"] = _env_bool("NIGHTLY_SCRAPE_ENABLED", nightly.get("enabled", True))
    nightly["start"] = os.getenv("NIGHTLY_SCRAPE_START", nightly.get("start", "23:00"))
    nightly["end"] = os.getenv("NIGHTLY_SCRAPE_END", nightly.get("end", "04:00"))
    nightly["batch_size"] = _env_int("NIGHTLY_BATCH_SIZE", nightly.get("batch_size", 8))
    nightly["ai_clean"] = _env_bool("NIGHTLY_AI_CLEAN", nightly.get("ai_clean", True))
    nightly["ai_clean_batch"] = _env_int("NIGHTLY_AI_CLEAN_BATCH", nightly.get("ai_clean_batch", 15))

    # Morning call (saran teknikal + sentimen).
    morning = config["stock"].setdefault("morning_call", {})
    morning["enabled"] = _env_bool("MORNING_CALL_ENABLED", morning.get("enabled", True))
    morning["hour"] = _env_int("MORNING_CALL_HOUR", morning.get("hour", 8))
    morning["minute"] = _env_int("MORNING_CALL_MINUTE", morning.get("minute", 0))

    alert = config["stock"].setdefault("alert_check", {})
    alert["enabled"] = _env_bool("ALERT_CHECK_ENABLED", alert.get("enabled", True))
    alert["interval_minutes"] = _env_int("ALERT_CHECK_INTERVAL_MINUTES", alert.get("interval_minutes", 60))

    # Laporan keamanan server mingguan.
    security = config.setdefault("security", {})
    security["enabled"] = _env_bool("SECURITY_REPORT_ENABLED", security.get("enabled", True))
    security["day"] = os.getenv("SECURITY_REPORT_DAY", security.get("day", "sunday")).lower()
    security["hour"] = _env_int("SECURITY_REPORT_HOUR", security.get("hour", 7))
    security["minute"] = _env_int("SECURITY_REPORT_MINUTE", security.get("minute", 0))
    security["days"] = _env_int("SECURITY_LOG_DAYS", security.get("days", 7))

    # Monitoring server (dipakai MCP + bot).
    server = config.setdefault("server", {})
    server["ssl_domains"] = _env_csv("SSL_DOMAINS", server.get("ssl_domains", []))
    server["monitor_services"] = _env_csv(
        "MONITOR_SERVICES", server.get("monitor_services", ["assistant", "ssh", "ssh.service", "docker"])
    )
    server["uptime_urls"] = _env_csv("UPTIME_URLS", server.get("uptime_urls", []))
    server["docker_enabled"] = _env_bool("DOCKER_ENABLED", server.get("docker_enabled", True))

    return config


def get_timezone(config: dict):
    from zoneinfo import ZoneInfo
    tz_name = config.get("assistant", {}).get("timezone", "Asia/Jakarta")
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("UTC")
