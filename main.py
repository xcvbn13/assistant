#!/usr/bin/env python3
"""Entry point: menjalankan Telegram bot + Git poller 24/7."""

import asyncio
import logging
import sys

from bot import build_application
from config_loader import load_config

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

    logger.info("Memulai Asisten Pribadi...")
    logger.info("Owner ID: %d", config["bot"]["owner_id"])
    logger.info("Model LLM: %s", config["llm"]["model"])
    logger.info("Poll interval: %d menit", config["git"]["poll_interval_minutes"])

    app = build_application()
    logger.info("Bot Telegram siap. Menunggu pesan...")
    app.run_polling(poll_interval=1.0, timeout=config["bot"]["polling_timeout"])


if __name__ == "__main__":
    main()
