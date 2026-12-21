#!/usr/bin/env python3
"""Entry point: menjalankan Telegram bot + Git poller 24/7."""

import atexit
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from assistant.bot.app import build_application
from assistant.config import load_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("assistant")


def main():
    config = load_config()

    if not config["bot"]["token"]:
        logger.error("TELEGRAM_BOT_TOKEN tidak ditemukan di .env")
        sys.exit(1)

    if not config["bot"]["owner_id"]:
        logger.error("TELEGRAM_OWNER_ID tidak ditemukan di .env")
        sys.exit(1)

    pid_file = Path(config["paths"]["logs_dir"]).expanduser() / ".bot.pid"
    pid_file.parent.mkdir(parents=True, exist_ok=True)

    if pid_file.exists():
        try:
            old_pid = int(pid_file.read_text().strip())
            try:
                os.kill(old_pid, 0)
            except (ProcessLookupError, PermissionError):
                pid_file.unlink(missing_ok=True)
            else:
                logger.warning("Ditemukan instance lama (PID %d), menghentikan...", old_pid)
                os.kill(old_pid, signal.SIGTERM)
                for _ in range(15):
                    try:
                        os.kill(old_pid, 0)
                        time.sleep(1)
                    except (ProcessLookupError, PermissionError):
                        break
                else:
                    logger.warning("SIGTERM tidak berhasil, mengirim SIGKILL ke PID %d", old_pid)
                    os.kill(old_pid, signal.SIGKILL)
                    time.sleep(1)
                pid_file.unlink(missing_ok=True)
        except (ValueError, OSError):
            pid_file.unlink(missing_ok=True)

    pid_file.write_text(str(os.getpid()))

    def cleanup_pid():
        try:
            pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    atexit.register(cleanup_pid)
    signal.signal(signal.SIGTERM, lambda *_: cleanup_pid() or sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: cleanup_pid() or sys.exit(0))

    logger.info("Memulai Asisten Pribadi...")
    logger.info("Owner ID: %d", config["bot"]["owner_id"])
    logger.info("Model LLM: %s", config["llm"]["model"])
    logger.info("Poll interval: %d menit", config["git"]["poll_interval_minutes"])
    logger.info("Timezone: %s", config.get("assistant", {}).get("timezone", "Asia/Jakarta"))

    from assistant import db
    from assistant.finance.tickers import seed_default_tickers
    db.init_db(config)
    seeded = seed_default_tickers(config)
    if seeded:
        logger.info("Seed emiten IDX: %d ticker ditambahkan", seeded)

    app = build_application(config)

    startup_file = Path(config["paths"]["logs_dir"]).expanduser() / ".startup.json"
    startup_file.parent.mkdir(parents=True, exist_ok=True)
    startup_file.write_text(json.dumps({
        "started_at": datetime.now(timezone.utc).astimezone().isoformat()
    }))

    logger.info("Bot Telegram siap. Menunggu pesan...")
    app.run_polling(poll_interval=1.0, timeout=config["bot"]["polling_timeout"])


if __name__ == "__main__":
    main()
