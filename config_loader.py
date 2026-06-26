"""Pemuat konfigurasi dari .env dan config.yaml."""

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.resolve()


def load_config() -> dict:
    load_dotenv(BASE_DIR / ".env")

    with open(BASE_DIR / "config.yaml", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    config["bot"]["token"] = os.getenv("TELEGRAM_BOT_TOKEN", "")
    config["bot"]["owner_id"] = int(os.getenv("TELEGRAM_OWNER_ID", "0"))

    return config
