"""Data feed: ambil data saham dari Yahoo Finance dan IDX scraper."""

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from assistant import db
from assistant.finance import tickers as ticker_store

logger = logging.getLogger(__name__)



def _with_suffix(ticker: str) -> str:
    return f"{ticker.upper()}.JK"


def fetch_price_history(ticker: str, period: str = "1y") -> Optional[list[dict]]:
    try:
        import yfinance as yf
        stock = yf.Ticker(_with_suffix(ticker))
        df = stock.history(period=period)
        if df.empty:
            logger.warning("Data kosong untuk %s", ticker)
            return None
        records = []
        for idx, row in df.iterrows():
            trade_date = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
            records.append({
                "ticker": ticker.upper(),
                "trade_date": trade_date,
                "open": float(row["Open"]),
                "high": float(row["High"]),
                "low": float(row["Low"]),
                "close": float(row["Close"]),
                "volume": int(row["Volume"]) if row["Volume"] else 0,
            })
        return records
    except Exception as e:
        logger.error("Gagal fetch %s: %s", ticker, e)
        return None


def fetch_current_price(ticker: str) -> Optional[float]:
    try:
        import yfinance as yf
        stock = yf.Ticker(_with_suffix(ticker))
        info = stock.fast_info
        price = info.get("lastPrice") or info.get("regularMarketPrice")
        if price:
            return float(price)
        df = stock.history(period="5d")
        if not df.empty:
            return float(df["Close"].iloc[-1])
        return None
    except Exception as e:
        logger.error("Gagal fetch current price %s: %s", ticker, e)
        return None


def fetch_info(ticker: str) -> dict:
    try:
        import yfinance as yf
        stock = yf.Ticker(_with_suffix(ticker))
        info = stock.info
        return {
            "name": info.get("shortName") or info.get("longName", ticker),
            "sector": info.get("sector", "N/A"),
            "industry": info.get("industry", "N/A"),
            "profile": info.get("longBusinessSummary"),
            "market_cap": info.get("marketCap"),
            "pe_ratio": info.get("trailingPE"),
            "pb_ratio": info.get("priceToBook"),
            "dividend_yield": info.get("dividendYield"),
            "beta": info.get("beta"),
            "eps": info.get("trailingEps"),
            "target_mean": info.get("targetMeanPrice"),
            "recommendation": info.get("recommendationKey"),
            "52w_high": info.get("fiftyTwoWeekHigh"),
            "52w_low": info.get("fiftyTwoWeekLow"),
            "avg_volume": info.get("averageVolume"),
            "currency": info.get("currency", "IDR"),
        }
    except Exception as e:
        logger.error("Gagal fetch info %s: %s", ticker, e)
        return {"name": ticker, "sector": "N/A", "currency": "IDR"}


def update_ticker(config: dict, ticker: str, period: str = "1y") -> int:
    with db.session(config) as conn:
        records = fetch_price_history(ticker, period)
        if not records:
            return 0
        count = 0
        for r in records:
            db.insert_price(conn, r["ticker"], r["trade_date"],
                            r["open"], r["high"], r["low"], r["close"], r["volume"])
            count += 1
        logger.info("Update %s: %d baris", ticker, count)
        return count


def update_all_tickers(config: dict, period: str = "1y", delay: float = 0.5) -> dict:
    results = {"success": 0, "empty": 0, "error": 0, "total": 0}
    tickers = ticker_store.list_tickers(config)
    with db.session(config) as conn:
        for ticker in tickers:
            results["total"] += 1
            try:
                records = fetch_price_history(ticker, period)
                if not records:
                    results["empty"] += 1
                    continue
                for r in records:
                    db.insert_price(conn, r["ticker"], r["trade_date"],
                                    r["open"], r["high"], r["low"], r["close"], r["volume"])
                results["success"] += 1
            except Exception as e:
                logger.error("Update %s error: %s", ticker, e)
                results["error"] += 1
            time.sleep(delay)
    return results


def is_market_hours() -> bool:
    now = datetime.now(timezone.utc).astimezone()
    if now.weekday() >= 5:
        return False
    session1_start = now.replace(hour=8, minute=30, second=0, microsecond=0)
    session1_end = now.replace(hour=11, minute=0, second=0, microsecond=0)
    session2_start = now.replace(hour=13, minute=0, second=0, microsecond=0)
    session2_end = now.replace(hour=15, minute=0, second=0, microsecond=0)
    session3_start = now.replace(hour=15, minute=30, second=0, microsecond=0)
    session3_end = now.replace(hour=16, minute=0, second=0, microsecond=0)
    return ((session1_start <= now <= session1_end) or
            (session2_start <= now <= session2_end) or
            (session3_start <= now <= session3_end))
