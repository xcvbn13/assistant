"""Nightly emiten scraper + AI cleaning.

Jalan default 23:00–04:00 (config .env). Data mentah disimpan di `raw_scrape`,
lalu dibersihkan menjadi kategori + sentimen oleh agentic AI (fallback heuristik).
"""

import hashlib
import json
import logging
import re
import time
import urllib.request
from datetime import datetime, timezone
from typing import Optional
from xml.etree import ElementTree

import stock_db as db
import stock_feeder as feeder
import stock_news as stocknews
from config_loader import get_timezone

logger = logging.getLogger(__name__)

POSITIVE_WORDS = {
    "laba", "untung", "naik", "tumbuh", "growth", "profit", "dividen", "buyback",
    "akuisisi", "ekspansi", "rekor", "positif", "bullish", "upgrade", "outperform",
    "surprise", "beat", "kenaikan", "melonjak", "meningkat", "strong",
}
NEGATIVE_WORDS = {
    "rugi", "turun", "turun", "penurunan", "gagal", "default", "phk", "sanksi",
    "negatif", "bearish", "downgrade", "underperform", "miss", "anjlok", "melemah",
    "tekanan", "rights issue", "delisting", "suspend", "loss", "lemah",
}
CATEGORY_WORDS = {
    "dividend": ["dividen", "dividend"],
    "earnings": ["laba", "rugi", "earnings", "kinerja keuangan", "pendapatan", "revenue"],
    "insider": ["insider", "direksi", "komisaris", "transaksi saham"],
    "corp_action": ["rights issue", "stock split", "reverse split", "merger", "akuisisi", "tender offer", "ipo", "buyback", "rups"],
    "macro": ["inflasi", "suku bunga", "bi rate", "fed", "gdp", "pdb", "pengangguran", "pmi"],
}
TICKER_RE = re.compile(r"\b([A-Z]{4})\b")


def heuristic_sentiment(text: str) -> tuple[str, float]:
    low = (text or "").lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in low)
    neg = sum(1 for w in NEGATIVE_WORDS if w in low)
    total = pos + neg
    if total == 0:
        return "neutral", 0.0
    score = (pos - neg) / total
    if score > 0.15:
        return "positive", round(score, 2)
    if score < -0.15:
        return "negative", round(score, 2)
    return "neutral", round(score, 2)


def _heuristic_category(text: str) -> str:
    low = (text or "").lower()
    for category, words in CATEGORY_WORDS.items():
        if any(w in low for w in words):
            return category
    return "news"


def parse_window(config: dict) -> tuple[int, int, int, int]:
    nightly = config.get("stock", {}).get("nightly", {})
    def _hm(raw, default):
        try:
            h, m = str(raw).split(":")[:2]
            return int(h), int(m)
        except Exception:
            return default
    sh, sm = _hm(nightly.get("start", "23:00"), (23, 0))
    eh, em = _hm(nightly.get("end", "04:00"), (4, 0))
    return sh, sm, eh, em


def in_window(now: datetime, start: str, end: str) -> bool:
    def _minutes(raw: str, default: int) -> int:
        try:
            h, m = str(raw).split(":")[:2]
            return int(h) * 60 + int(m)
        except Exception:
            return default
    cur = now.hour * 60 + now.minute
    s = _minutes(start, 23 * 60)
    e = _minutes(end, 4 * 60)
    if s == e:
        return True
    if s < e:
        return s <= cur < e
    return cur >= s or cur < e


def _safe_float(value) -> Optional[float]:
    try:
        if value is None:
            return None
        f = float(value)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def _find_row(df, names: list[str]):
    if df is None or getattr(df, "empty", True):
        return None
    for idx in df.index:
        label = str(idx).strip().lower()
        for name in names:
            if label == name.lower():
                return idx
    for idx in df.index:
        label = str(idx).strip().lower()
        for name in names:
            if name.lower() in label:
                return idx
    return None


def _scrape_financials(conn, stock, ticker: str, attr: str, period_type: str) -> int:
    try:
        df = getattr(stock, attr)
    except Exception:
        return 0
    if df is None or getattr(df, "empty", True):
        return 0

    row_map = {
        "revenue": ["Total Revenue", "Operating Revenue"],
        "net_income": ["Net Income", "Net Income Common Stockholders"],
        "eps": ["Diluted EPS", "Basic EPS"],
        "equity": ["Stockholders Equity", "Total Equity Gross Minority Interest"],
        "total_debt": ["Total Debt"],
        "total_assets": ["Total Assets"],
        "operating_cashflow": ["Operating Cash Flow", "Total Cash From Operating Activities"],
    }
    rows = {key: _find_row(df, names) for key, names in row_map.items()}
    count = 0
    for col in df.columns:
        try:
            dt = col.to_pydatetime() if hasattr(col, "to_pydatetime") else col
            report_date = dt.strftime("%Y-%m-%d")
            if period_type == "annual":
                period = f"FY{dt.year}"
            else:
                period = f"{dt.year}-Q{(dt.month - 1) // 3 + 1}"
        except Exception:
            period = str(col)[:10]
            report_date = None
        values = {}
        for key, row_idx in rows.items():
            if row_idx is not None:
                values[key] = _safe_float(df.loc[row_idx, col])
        if not any(v is not None for v in values.values()):
            continue
        db.upsert_fundamental(
            conn, ticker, period, report_date=report_date, period_type=period_type,
            source="yfinance", **values,
        )
        count += 1
    return count


def scrape_company(config: dict, ticker: str) -> dict:
    """Scrape profil, fundamental, earnings, insider untuk satu emiten (yfinance)."""
    ticker = ticker.upper()
    result = {"ticker": ticker, "profile": False, "fundamentals": 0, "earnings": 0, "insider": 0}
    try:
        import yfinance as yf
    except ImportError:
        result["skipped"] = "yfinance belum terinstal"
        return result

    db.init_db(config)
    conn = db.get_connection(config)
    try:
        try:
            stock = yf.Ticker(f"{ticker}.JK")
            info = stock.info or {}
            if info:
                db.upsert_company(
                    conn, ticker,
                    name=info.get("shortName") or info.get("longName"),
                    sector=info.get("sector"), industry=info.get("industry"),
                    profile=info.get("longBusinessSummary"),
                    market_cap=_safe_float(info.get("marketCap")),
                    pe_ratio=_safe_float(info.get("trailingPE")),
                    pb_ratio=_safe_float(info.get("priceToBook")),
                    eps=_safe_float(info.get("trailingEps")),
                    dividend_yield=_safe_float(info.get("dividendYield")),
                    beta=_safe_float(info.get("beta")),
                    high_52w=_safe_float(info.get("fiftyTwoWeekHigh")),
                    low_52w=_safe_float(info.get("fiftyTwoWeekLow")),
                    currency=info.get("currency", "IDR"), source="yfinance",
                )
                result["profile"] = True
        except Exception as exc:
            logger.warning("scrape profile %s: %s", ticker, exc)

        try:
            result["fundamentals"] += _scrape_financials(conn, stock, ticker, "financials", "annual")
            result["fundamentals"] += _scrape_financials(conn, stock, ticker, "quarterly_financials", "quarterly")
        except Exception as exc:
            logger.warning("scrape fundamentals %s: %s", ticker, exc)
            stock = None

        if stock is not None:
            try:
                ed = stock.earnings_dates
                if ed is not None and not ed.empty:
                    for idx, row in ed.head(12).iterrows():
                        rdate = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
                        eps_actual = None
                        eps_est = None
                        surprise = None
                        for col in ed.columns:
                            low = str(col).lower()
                            val = _safe_float(row[col])
                            if "reported" in low or low == "eps actual":
                                eps_actual = val
                            elif "estimate" in low:
                                eps_est = val
                            elif "surprise" in low:
                                surprise = val
                        db.upsert_earning(
                            conn, ticker, period=rdate, report_date=rdate,
                            eps_actual=eps_actual, eps_estimate=eps_est,
                            surprise_pct=surprise, source="yfinance",
                        )
                        result["earnings"] += 1
            except Exception as exc:
                logger.warning("scrape earnings %s: %s", ticker, exc)

            try:
                it = stock.insider_transactions
                if it is not None and not it.empty:
                    col_low = {str(c).lower(): c for c in it.columns}
                    def _col(*names):
                        for n in names:
                            if n in col_low:
                                return col_low[n]
                        return None
                    c_date = _col("start date", "date")
                    c_insider = _col("insider", "name")
                    c_role = _col("position", "title")
                    c_txn = _col("transaction", "type")
                    c_shares = _col("shares")
                    c_value = _col("value")
                    for _, row in it.head(20).iterrows():
                        raw_date = row[c_date] if c_date else None
                        txn_date = raw_date.strftime("%Y-%m-%d") if hasattr(raw_date, "strftime") else str(raw_date)[:10]
                        db.insert_insider(
                            conn, ticker, txn_date,
                            str(row[c_insider]) if c_insider else None,
                            str(row[c_role]) if c_role else None,
                            str(row[c_txn]) if c_txn else None,
                            _safe_float(row[c_shares]) if c_shares else None,
                            _safe_float(row[c_value]) if c_value else None,
                            "yfinance", json.dumps({"row": str(row.to_dict())[:400]}),
                        )
                        result["insider"] += 1
            except Exception as exc:
                logger.warning("scrape insider %s: %s", ticker, exc)
        conn.commit()
    finally:
        conn.close()
    return result


def scrape_economic_calendar(config: dict, conn=None) -> int:
    url = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
    req = urllib.request.Request(url, headers={"User-Agent": "assistant/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        root = ElementTree.fromstring(data)
    except Exception as exc:
        logger.warning("calendar fetch: %s", exc)
        return 0

    own = conn is None
    if own:
        db.init_db(config)
        conn = db.get_connection(config)
    count = 0
    try:
        for ev in root.findall(".//event"):
            def _t(tag):
                node = ev.find(tag)
                return node.text.strip() if node is not None and node.text else ""
            title = _t("title")
            raw_date = _t("date")
            if not title:
                continue
            event_date = raw_date
            try:
                event_date = datetime.strptime(raw_date, "%m-%d-%Y").strftime("%Y-%m-%d")
            except ValueError:
                pass
            country = _t("country")
            event_time = _t("time")
            key = hashlib.md5(f"{event_date}|{event_time}|{country}|{title}".encode()).hexdigest()
            db.upsert_calendar_event(
                conn, key, event_date, event_time, country, title,
                _t("impact"), _t("actual"), _t("forecast"), _t("previous"), "forexfactory",
            )
            count += 1
        conn.commit()
    finally:
        if own:
            conn.close()
    return count


def scrape_news(config: dict, conn=None) -> int:
    try:
        fetched = stocknews.fetch_rss(config, limit_per_feed=10)
    except Exception as exc:
        logger.warning("news fetch: %s", exc)
        fetched = 0
    try:
        stocknews.fetch_idx_announcements(config) if hasattr(stocknews, "fetch_idx_announcements") else 0
    except Exception as exc:
        logger.warning("idx ann: %s", exc)

    own = conn is None
    if own:
        db.init_db(config)
        conn = db.get_connection(config)
    inserted = 0
    try:
        rows = conn.execute(
            """SELECT * FROM news_cache WHERE sentiment IS NULL ORDER BY fetched_at DESC LIMIT 100"""
        ).fetchall()
        for r in rows:
            if db.insert_raw_scrape(
                conn, r["source"] or "news", "announcement" if (r["source"] or "").lower() == "idx" else "news",
                r["ticker"] or "", r["title"] or "", r["url"] or "", r["summary"] or "",
            ):
                inserted += 1
        conn.commit()
    finally:
        if own:
            conn.close()
    return inserted


CLEAN_PROMPT = """Anda pembersih data keuangan. Untuk setiap item, tentukan ticker IDX (4 huruf besar atau null),
kategori (dividend/earnings/insider/corp_action/macro/news), sentimen (positive/negative/neutral),
sentiment_score (-1..1), dan ringkasan 1 kalimat.
Balas HANYA JSON array tanpa teks lain:
[{{"id":1,"ticker":"BBCA","category":"dividend","sentiment":"positive","sentiment_score":0.6,"summary":"..."}}]

Item:
{items}"""


def _clean_with_ai(rows: list[dict], timeout: int = 120) -> Optional[dict[int, dict]]:
    import stock_ai
    lines = []
    for r in rows[:30]:
        content = (r.get("content") or "")[:260].replace("\n", " ")
        lines.append(f'id={r["id"]} | ticker={r.get("ticker") or ""} | {r.get("title")} | {content}')
    prompt = CLEAN_PROMPT.format(items="\n".join(lines))
    raw = stock_ai._run_opencode(prompt, timeout=timeout)
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    result = {}
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict) and "id" in item:
                try:
                    result[int(item["id"])] = item
                except (TypeError, ValueError):
                    continue
    return result or None


def clean_raw_batch(config: dict, limit: int = 15) -> dict:
    db.init_db(config)
    conn = db.get_connection(config)
    summary = {"cleaned": 0, "ai": 0, "heuristic": 0, "mode": "heuristic"}
    try:
        rows = db.get_uncleaned_raw(conn, limit=limit)
        if not rows:
            return summary
        ai_results = None
        use_ai = config.get("stock", {}).get("nightly", {}).get("ai_clean", True)
        if use_ai and rows:
            try:
                ai_results = _clean_with_ai(rows)
            except Exception as exc:
                logger.warning("AI clean gagal: %s", exc)
            if ai_results:
                summary["mode"] = "ai+heuristic"

        for row in rows:
            item = (ai_results or {}).get(row["id"])
            if item:
                summary["ai"] += 1
            else:
                text = (row.get("title") or "") + " " + (row.get("content") or "")
                sentiment, score = heuristic_sentiment(text)
                ticker = row.get("ticker") or None
                if not ticker:
                    m = TICKER_RE.search(row.get("title") or "")
                    ticker = m.group(1) if m else None
                item = {
                    "id": row["id"], "ticker": ticker,
                    "category": _heuristic_category(text),
                    "sentiment": sentiment, "sentiment_score": score,
                    "summary": (row.get("title") or "")[:180],
                }
                summary["heuristic"] += 1

            sentiment = str(item.get("sentiment") or "neutral").lower()
            if sentiment not in ("positive", "negative", "neutral"):
                sentiment = "neutral"
            score = _safe_float(item.get("sentiment_score")) or 0.0
            clean = {
                "ticker": item.get("ticker"), "category": item.get("category"),
                "sentiment": sentiment, "sentiment_score": score,
                "summary": item.get("summary") or "",
            }
            db.mark_raw_cleaned(conn, row["id"], clean)
            if row.get("url"):
                db.set_news_sentiment(conn, row["url"], sentiment, score)
            summary["cleaned"] += 1
        conn.commit()
    finally:
        conn.close()
    return summary


def scrape_universe_batch(config: dict, batch_size: int = 8, conn=None) -> dict:
    own = conn is None
    if own:
        db.init_db(config)
        conn = db.get_connection(config)
    result = {"batch": [], "profiles": 0, "fundamentals": 0, "earnings": 0, "insider": 0, "price_rows": 0}
    try:
        tickers = feeder.IDX_TICKERS
        if not tickers:
            return result
        cursor = int(db.get_scrape_state(conn, "nightly_cursor", "0") or 0) % len(tickers)
        batch = [tickers[(cursor + i) % len(tickers)] for i in range(min(batch_size, len(tickers)))]
        db.set_scrape_state(conn, "nightly_cursor", str((cursor + len(batch)) % len(tickers)))
        conn.commit()
        for ticker in batch:
            try:
                info = scrape_company(config, ticker)
                if info.get("profile"):
                    result["profiles"] += 1
                result["fundamentals"] += info.get("fundamentals", 0)
                result["earnings"] += info.get("earnings", 0)
                result["insider"] += info.get("insider", 0)
            except Exception as exc:
                logger.warning("nightly company %s: %s", ticker, exc)
            try:
                result["price_rows"] += feeder.update_ticker(config, ticker, period="6mo") or 0
            except Exception as exc:
                logger.warning("nightly price %s: %s", ticker, exc)
            time.sleep(0.2)
        result["batch"] = batch
    finally:
        if own:
            conn.close()
    return result


def run_window(config: dict, now: Optional[datetime] = None, force: bool = False) -> dict:
    """Satu siklus kerja nightly; aman dipanggil berulang selama window."""
    nightly = config.get("stock", {}).get("nightly", {})
    tz = get_timezone(config)
    now = now or datetime.now(tz)
    if now.tzinfo is None:
        now = now.replace(tzinfo=tz)

    if not nightly.get("enabled", True) and not force:
        return {"ran": False, "reason": "nightly disabled"}
    if not force and not in_window(now, nightly.get("start", "23:00"), nightly.get("end", "04:00")):
        return {"ran": False, "reason": "di luar window"}

    db.init_db(config)
    conn = db.get_connection(config)
    try:
        today = now.strftime("%Y-%m-%d")
        once_per_night = db.get_scrape_state(conn, "nightly_daily_date") != today
        calendar_count = news_inserted = 0
        if once_per_night:
            if config.get("stock", {}).get("nightly_daily_calendar", True):
                try:
                    calendar_count = scrape_economic_calendar(config, conn)
                except Exception as exc:
                    logger.warning("nightly calendar: %s", exc)
            try:
                news_inserted = scrape_news(config, conn)
            except Exception as exc:
                logger.warning("nightly news: %s", exc)
            db.set_scrape_state(conn, "nightly_daily_date", today)
            conn.commit()
    finally:
        conn.close()

    batch = scrape_universe_batch(config, batch_size=int(nightly.get("batch_size", 8)))
    cleaning = clean_raw_batch(config, limit=int(nightly.get("ai_clean_batch", 15)))
    return {
        "ran": True, "time": now.isoformat(), "calendar": calendar_count,
        "news_inserted": news_inserted, "batch": batch, "cleaning": cleaning,
    }


if __name__ == "__main__":
    import sys
    from config_loader import load_config
    cfg = load_config()
    res = run_window(cfg, force="--force" in sys.argv or "--once" in sys.argv)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
