"""SQLite database schema dan utility functions untuk data saham."""

import json
import logging
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_DB_DIR = "/mnt/koleksi-si-laki-laki/stock-data"
DEFAULT_DB_PATH = f"{DEFAULT_DB_DIR}/stock.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS prices (
    ticker      TEXT NOT NULL,
    trade_date  TEXT NOT NULL,
    open        REAL,
    high        REAL,
    low         REAL,
    close       REAL,
    volume      INTEGER,
    PRIMARY KEY (ticker, trade_date)
);

CREATE TABLE IF NOT EXISTS portfolio (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker      TEXT NOT NULL,
    buy_date    TEXT NOT NULL,
    buy_price   REAL NOT NULL,
    qty         INTEGER NOT NULL CHECK(qty > 0),
    sell_date   TEXT,
    sell_price  REAL,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS watchlist (
    ticker          TEXT PRIMARY KEY,
    added_at        TEXT NOT NULL,
    alert_high      REAL,
    alert_low       REAL,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS signals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker      TEXT NOT NULL,
    trade_date  TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    indicators  TEXT,
    ai_summary  TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS news_cache (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    ticker      TEXT,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL UNIQUE,
    published   TEXT,
    summary     TEXT,
    sentiment   TEXT,
    fetched_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_prices_ticker ON prices(ticker);
CREATE INDEX IF NOT EXISTS idx_prices_date ON prices(trade_date);
CREATE INDEX IF NOT EXISTS idx_signals_ticker ON signals(ticker);
CREATE INDEX IF NOT EXISTS idx_signals_date ON signals(trade_date);
CREATE INDEX IF NOT EXISTS idx_news_fetched ON news_cache(fetched_at);
"""


def get_db_path(config: dict) -> Path:
    db_path = config.get("stock", {}).get("db_path", DEFAULT_DB_PATH)
    p = Path(db_path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def get_connection(config: dict) -> sqlite3.Connection:
    db_path = get_db_path(config)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(config: dict):
    conn = get_connection(config)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def insert_price(conn: sqlite3.Connection, ticker: str, trade_date: str,
                 open_: float, high: float, low: float, close: float, volume: int):
    conn.execute(
        """INSERT OR REPLACE INTO prices (ticker, trade_date, open, high, low, close, volume)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (ticker.upper(), trade_date, open_, high, low, close, volume),
    )


def get_prices(conn: sqlite3.Connection, ticker: str, days: int = 365) -> list[dict]:
    cursor = conn.execute(
        """SELECT * FROM prices WHERE ticker = ?
           ORDER BY trade_date DESC LIMIT ?""",
        (ticker.upper(), days),
    )
    return [dict(row) for row in cursor.fetchall()]


def get_latest_price(conn: sqlite3.Connection, ticker: str) -> Optional[dict]:
    cursor = conn.execute(
        """SELECT * FROM prices WHERE ticker = ?
           ORDER BY trade_date DESC LIMIT 1""",
        (ticker.upper(),),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def get_all_tickers(conn: sqlite3.Connection) -> list[str]:
    cursor = conn.execute("SELECT DISTINCT ticker FROM prices ORDER BY ticker")
    return [row["ticker"] for row in cursor.fetchall()]


def last_price_date(conn: sqlite3.Connection, ticker: str) -> Optional[str]:
    cursor = conn.execute(
        "SELECT MAX(trade_date) FROM prices WHERE ticker = ?",
        (ticker.upper(),),
    )
    row = cursor.fetchone()
    return row[0] if row and row[0] else None


def insert_signal(conn: sqlite3.Connection, ticker: str, trade_date: str,
                  signal_type: str, indicators: dict, ai_summary: Optional[str] = None):
    now = datetime.now(timezone.utc).astimezone().isoformat()
    conn.execute(
        """INSERT INTO signals (ticker, trade_date, signal_type, indicators, ai_summary, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (ticker.upper(), trade_date, signal_type, json.dumps(indicators, ensure_ascii=False),
         ai_summary, now),
    )


def get_recent_signals(conn: sqlite3.Connection, hours: int = 24) -> list[dict]:
    cursor = conn.execute(
        """SELECT * FROM signals
           WHERE created_at >= datetime('now', ? || ' hours', 'localtime')
           ORDER BY created_at DESC""",
        (f"-{hours}",),
    )
    return [dict(row) for row in cursor.fetchall()]


def insert_news(conn: sqlite3.Connection, source: str, ticker: Optional[str],
                title: str, url: str, published: Optional[str],
                summary: Optional[str], sentiment: Optional[str]):
    now = datetime.now(timezone.utc).astimezone().isoformat()
    conn.execute(
        """INSERT OR IGNORE INTO news_cache (source, ticker, title, url, published, summary, sentiment, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (source, ticker, title, url, published, summary, sentiment, now),
    )


def get_recent_news(conn: sqlite3.Connection, ticker: Optional[str] = None,
                    limit: int = 20) -> list[dict]:
    if ticker:
        cursor = conn.execute(
            """SELECT * FROM news_cache
               WHERE ticker = ? AND fetched_at >= datetime('now', '-3 days', 'localtime')
               ORDER BY fetched_at DESC LIMIT ?""",
            (ticker.upper(), limit),
        )
    else:
        cursor = conn.execute(
            """SELECT * FROM news_cache
               WHERE fetched_at >= datetime('now', '-3 days', 'localtime')
               ORDER BY fetched_at DESC LIMIT ?""",
            (limit,),
        )
    return [dict(row) for row in cursor.fetchall()]


def add_watchlist(conn: sqlite3.Connection, ticker: str, alert_high: Optional[float] = None,
                  alert_low: Optional[float] = None, notes: Optional[str] = None):
    now = datetime.now(timezone.utc).astimezone().isoformat()
    conn.execute(
        """INSERT OR REPLACE INTO watchlist (ticker, added_at, alert_high, alert_low, notes)
           VALUES (?, ?, ?, ?, ?)""",
        (ticker.upper(), now, alert_high, alert_low, notes),
    )


def remove_watchlist(conn: sqlite3.Connection, ticker: str):
    conn.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker.upper(),))


def get_watchlist(conn: sqlite3.Connection) -> list[dict]:
    cursor = conn.execute("SELECT * FROM watchlist ORDER BY ticker")
    return [dict(row) for row in cursor.fetchall()]


def add_position(conn: sqlite3.Connection, ticker: str, buy_date: str,
                 buy_price: float, qty: int, notes: Optional[str] = None) -> int:
    cursor = conn.execute(
        """INSERT INTO portfolio (ticker, buy_date, buy_price, qty, notes)
           VALUES (?, ?, ?, ?, ?)""",
        (ticker.upper(), buy_date, buy_price, qty, notes),
    )
    return cursor.lastrowid


def close_position(conn: sqlite3.Connection, position_id: int,
                   sell_date: str, sell_price: float):
    conn.execute(
        """UPDATE portfolio SET sell_date = ?, sell_price = ?
           WHERE id = ? AND sell_date IS NULL""",
        (sell_date, sell_price, position_id),
    )


def get_portfolio(conn: sqlite3.Connection, only_open: bool = False) -> list[dict]:
    if only_open:
        cursor = conn.execute(
            "SELECT * FROM portfolio WHERE sell_date IS NULL ORDER BY buy_date DESC"
        )
    else:
        cursor = conn.execute(
            "SELECT * FROM portfolio ORDER BY buy_date DESC"
        )
    return [dict(row) for row in cursor.fetchall()]


def get_position(conn: sqlite3.Connection, position_id: int) -> Optional[dict]:
    cursor = conn.execute("SELECT * FROM portfolio WHERE id = ?", (position_id,))
    row = cursor.fetchone()
    return dict(row) if row else None
