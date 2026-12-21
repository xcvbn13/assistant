"""SQLite database schema dan utility functions untuk data saham."""

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

logger = logging.getLogger(__name__)

DEFAULT_DB_DIR = "/mnt/koleksi-si-laki-laki/stock-data"
DEFAULT_DB_PATH = f"{DEFAULT_DB_DIR}/stock.db"
_INITIALIZED: set[str] = set()
_INIT_LOCK = threading.Lock()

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
    sentiment_score REAL,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tickers (
    ticker      TEXT PRIMARY KEY,
    name        TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    source      TEXT,
    added_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
    ticker          TEXT PRIMARY KEY,
    name            TEXT,
    sector          TEXT,
    industry        TEXT,
    profile         TEXT,
    market_cap      REAL,
    pe_ratio        REAL,
    pb_ratio        REAL,
    eps             REAL,
    dividend_yield  REAL,
    beta            REAL,
    high_52w        REAL,
    low_52w         REAL,
    currency        TEXT DEFAULT 'IDR',
    source          TEXT,
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS fundamentals (
    ticker              TEXT NOT NULL,
    period              TEXT NOT NULL,
    report_date         TEXT,
    period_type         TEXT,
    revenue             REAL,
    net_income          REAL,
    eps                 REAL,
    equity              REAL,
    total_debt          REAL,
    total_assets        REAL,
    operating_cashflow  REAL,
    growth_yoy          REAL,
    source              TEXT,
    raw                 TEXT,
    updated_at          TEXT,
    PRIMARY KEY (ticker, period)
);

CREATE TABLE IF NOT EXISTS earnings (
    ticker              TEXT NOT NULL,
    period              TEXT NOT NULL,
    report_date         TEXT,
    eps_actual          REAL,
    eps_estimate        REAL,
    surprise_pct        REAL,
    revenue_actual      REAL,
    revenue_estimate    REAL,
    source              TEXT,
    updated_at          TEXT,
    PRIMARY KEY (ticker, period)
);

CREATE TABLE IF NOT EXISTS insider_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT,
    txn_date        TEXT,
    insider         TEXT,
    role            TEXT,
    txn_type        TEXT,
    shares          REAL,
    value           REAL,
    source          TEXT,
    raw             TEXT,
    updated_at      TEXT,
    UNIQUE(ticker, txn_date, insider, txn_type, shares)
);

CREATE TABLE IF NOT EXISTS economic_calendar (
    event_key   TEXT PRIMARY KEY,
    event_date  TEXT,
    event_time  TEXT,
    country     TEXT,
    event       TEXT,
    impact      TEXT,
    actual      TEXT,
    forecast    TEXT,
    previous    TEXT,
    source      TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS raw_scrape (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT,
    kind        TEXT,
    ticker      TEXT,
    title       TEXT,
    url         TEXT,
    content     TEXT,
    scraped_at  TEXT NOT NULL,
    cleaned_at  TEXT,
    clean_result TEXT,
    UNIQUE(source, url, title)
);

CREATE TABLE IF NOT EXISTS scrape_state (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_prices_ticker ON prices(ticker);
CREATE INDEX IF NOT EXISTS idx_prices_date ON prices(trade_date);
CREATE INDEX IF NOT EXISTS idx_signals_ticker ON signals(ticker);
CREATE INDEX IF NOT EXISTS idx_signals_date ON signals(trade_date);
CREATE INDEX IF NOT EXISTS idx_news_fetched ON news_cache(fetched_at);
CREATE INDEX IF NOT EXISTS idx_raw_clean ON raw_scrape(cleaned_at);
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
    db_key = str(get_db_path(config))
    if db_key in _INITIALIZED:
        return
    with _INIT_LOCK:
        if db_key in _INITIALIZED:
            return
        conn = get_connection(config)
        try:
            conn.executescript(SCHEMA_SQL)
            # Migrasi ringan untuk DB lama yang belum punya kolom sentiment_score.
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(news_cache)")}
            if "sentiment_score" not in cols:
                conn.execute("ALTER TABLE news_cache ADD COLUMN sentiment_score REAL")
            conn.commit()
            _INITIALIZED.add(db_key)
        finally:
            conn.close()


@contextmanager
def session(config: dict) -> Iterator[sqlite3.Connection]:
    """Koneksi transaksional: init schema sekali, commit/rollback otomatis."""
    init_db(config)
    conn = get_connection(config)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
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


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def upsert_company(conn: sqlite3.Connection, ticker: str, **fields):
    allowed = [
        "name", "sector", "industry", "profile", "market_cap", "pe_ratio",
        "pb_ratio", "eps", "dividend_yield", "beta", "high_52w", "low_52w",
        "currency", "source",
    ]
    data = {k: fields.get(k) for k in allowed if k in fields}
    data.update(ticker=ticker.upper(), updated_at=_now_iso())
    cols = list(data.keys())
    placeholders = ", ".join("?" for _ in cols)
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "ticker")
    conn.execute(
        f"INSERT INTO companies ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(ticker) DO UPDATE SET {updates}",
        [data[c] for c in cols],
    )


def get_company(conn: sqlite3.Connection, ticker: str) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM companies WHERE ticker = ?", (ticker.upper(),)
    ).fetchone()
    return dict(row) if row else None


def upsert_fundamental(conn: sqlite3.Connection, ticker: str, period: str, **fields):
    allowed = [
        "report_date", "period_type", "revenue", "net_income", "eps", "equity",
        "total_debt", "total_assets", "operating_cashflow", "growth_yoy",
        "source", "raw",
    ]
    data = {k: fields.get(k) for k in allowed if k in fields}
    data.update(ticker=ticker.upper(), period=str(period), updated_at=_now_iso())
    cols = list(data.keys())
    placeholders = ", ".join("?" for _ in cols)
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in ("ticker", "period"))
    conn.execute(
        f"INSERT INTO fundamentals ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(ticker, period) DO UPDATE SET {updates}",
        [data[c] for c in cols],
    )


def get_fundamentals(conn: sqlite3.Connection, ticker: str, limit: int = 12) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM fundamentals WHERE ticker = ? ORDER BY period DESC LIMIT ?",
        (ticker.upper(), limit),
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_earning(conn: sqlite3.Connection, ticker: str, period: str, **fields):
    allowed = [
        "report_date", "eps_actual", "eps_estimate", "surprise_pct",
        "revenue_actual", "revenue_estimate", "source",
    ]
    data = {k: fields.get(k) for k in allowed if k in fields}
    data.update(ticker=ticker.upper(), period=str(period), updated_at=_now_iso())
    cols = list(data.keys())
    placeholders = ", ".join("?" for _ in cols)
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in ("ticker", "period"))
    conn.execute(
        f"INSERT INTO earnings ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(ticker, period) DO UPDATE SET {updates}",
        [data[c] for c in cols],
    )


def get_earnings(conn: sqlite3.Connection, ticker: Optional[str] = None, limit: int = 30) -> list[dict]:
    if ticker:
        rows = conn.execute(
            "SELECT * FROM earnings WHERE ticker = ? ORDER BY report_date DESC, period DESC LIMIT ?",
            (ticker.upper(), limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM earnings ORDER BY report_date DESC, period DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def insert_insider(conn: sqlite3.Connection, ticker: Optional[str], txn_date: Optional[str],
                   insider: Optional[str], role: Optional[str], transaction: Optional[str],
                   shares: Optional[float], value: Optional[float],
                   source: Optional[str], raw: Optional[str] = None):
    conn.execute(
        """INSERT OR IGNORE INTO insider_transactions
           (ticker, txn_date, insider, role, txn_type, shares, value, source, raw, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ((ticker or "").upper(), txn_date, insider, role, transaction, shares, value,
         source, raw, _now_iso()),
    )


def get_insider(conn: sqlite3.Connection, ticker: Optional[str] = None, limit: int = 30) -> list[dict]:
    if ticker:
        rows = conn.execute(
            "SELECT * FROM insider_transactions WHERE ticker = ? ORDER BY txn_date DESC LIMIT ?",
            (ticker.upper(), limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM insider_transactions ORDER BY txn_date DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_calendar_event(conn: sqlite3.Connection, event_key: str, event_date: str,
                          event_time: Optional[str], country: Optional[str], event: str,
                          impact: Optional[str], actual: Optional[str],
                          forecast: Optional[str], previous: Optional[str], source: Optional[str]):
    conn.execute(
        """INSERT INTO economic_calendar
           (event_key, event_date, event_time, country, event, impact, actual, forecast, previous, source, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(event_key) DO UPDATE SET
             event_date=excluded.event_date, event_time=excluded.event_time,
             actual=excluded.actual, forecast=excluded.forecast,
             previous=excluded.previous, updated_at=excluded.updated_at""",
        (event_key, event_date, event_time, country, event, impact, actual,
         forecast, previous, source, _now_iso()),
    )


def get_calendar_events(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    from datetime import date
    start = date.today().isoformat()
    end = date.fromordinal(date.today().toordinal() + days).isoformat()
    rows = conn.execute(
        """SELECT * FROM economic_calendar
           WHERE event_date >= ? AND event_date <= ?
           ORDER BY event_date, event_time""",
        (start, end),
    ).fetchall()
    return [dict(r) for r in rows]


def insert_raw_scrape(conn: sqlite3.Connection, source: str, kind: str,
                      ticker: Optional[str], title: str, url: Optional[str],
                      content: Optional[str]) -> bool:
    cur = conn.execute(
        """INSERT OR IGNORE INTO raw_scrape
           (source, kind, ticker, title, url, content, scraped_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (source, kind, (ticker or "").upper() or None, title, url or "", content, _now_iso()),
    )
    return cur.rowcount > 0


def get_uncleaned_raw(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM raw_scrape WHERE cleaned_at IS NULL ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def mark_raw_cleaned(conn: sqlite3.Connection, raw_id: int, result: dict):
    conn.execute(
        "UPDATE raw_scrape SET cleaned_at = ?, clean_result = ? WHERE id = ?",
        (_now_iso(), json.dumps(result, ensure_ascii=False), raw_id),
    )


def set_scrape_state(conn: sqlite3.Connection, key: str, value: str):
    conn.execute(
        """INSERT INTO scrape_state (key, value, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
        (key, value, _now_iso()),
    )


def get_scrape_state(conn: sqlite3.Connection, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM scrape_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_news_sentiment(conn: sqlite3.Connection, url: str, sentiment: str, score: Optional[float] = None):
    if url:
        conn.execute(
            "UPDATE news_cache SET sentiment = ?, sentiment_score = ? WHERE url = ?",
            (sentiment, score, url),
        )
    else:
        conn.execute("UPDATE news_cache SET sentiment = ? WHERE sentiment IS NULL", (sentiment,))


def seed_tickers(conn: sqlite3.Connection, tickers: list[str], source: str = "seed") -> int:
    now = _now_iso()
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO tickers (ticker, name, active, source, added_at) VALUES (?, NULL, 1, ?, ?)",
        [(t.upper(), source, now) for t in tickers],
    )
    return conn.total_changes - before


def upsert_ticker(conn: sqlite3.Connection, ticker: str, name: Optional[str] = None,
                  source: str = "manual", active: bool = True):
    conn.execute(
        """INSERT INTO tickers (ticker, name, active, source, added_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(ticker) DO UPDATE SET
             name = COALESCE(excluded.name, tickers.name),
             active = excluded.active,
             source = excluded.source""",
        (ticker.upper(), name, 1 if active else 0, source, _now_iso()),
    )


def get_tickers(conn: sqlite3.Connection, active_only: bool = True) -> list[dict]:
    if active_only:
        rows = conn.execute("SELECT * FROM tickers WHERE active = 1 ORDER BY ticker").fetchall()
    else:
        rows = conn.execute("SELECT * FROM tickers ORDER BY ticker").fetchall()
    return [dict(r) for r in rows]


def count_tickers(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM tickers WHERE active = 1").fetchone()
    return int(row[0]) if row else 0


def delete_ticker(conn: sqlite3.Connection, ticker: str) -> bool:
    cur = conn.execute("DELETE FROM tickers WHERE ticker = ?", (ticker.upper(),))
    return cur.rowcount > 0
