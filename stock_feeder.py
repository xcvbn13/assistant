"""Data feed: ambil data saham dari Yahoo Finance dan IDX scraper."""

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import stock_db as db

logger = logging.getLogger(__name__)

IDX_TICKERS = [
    "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "UNVR", "ICBP",
    "INDF", "HMSP", "GGRM", "KLBF", "UNTR", "ADRO", "PTBA", "ITMG",
    "ANTM", "INCO", "TINS", "MDKA", "EXCL", "ISAT", "TOWR", "TBIG",
    "MTEL", "PGAS", "JSMR", "WIKA", "ADHI", "PTPP", "SMGR", "INTP",
    "CTRA", "BSDE", "LPKR", "PWON", "ACES", "MAPI", "ERAA", "MNCN",
    "SCMA", "CPIN", "JPFA", "MAIN", "WEGE", "BRPT", "TPIA", "AKRA",
    "MEDC", "ELSA", "RAJA", "HRUM", "MYOR", "ULTJ", "AMRT", "SIDO",
    "MIKA", "HEAL", "SILO", "BRIS", "ARTO", "BBTN", "BJTM", "BJBR",
    "BNGA", "BNLI", "MEGA", "AALI", "LSIP", "SIMP", "DNET", "BUKA",
    "GOTO", "EMTK", "BELI", "BLUE", "PANI", "NICE", "ARNA", "TOTO",
    "MARK", "SMSM", "WOOD", "KAEF", "PYFA", "DVLA", "SOHO", "PEHA",
    "MTDL", "LPPF", "RALS", "MAPH", "TSPC", "INKP", "TKIM", "SRTG",
    "ALDO", "IMPC", "WTON", "WSKT", "PPRO", "SMRA", "DMAS", "MTLA",
    "DUTI", "GPRA", "JRPT", "BIRD", "ASSY", "SDMU", "CARS", "TAXI",
    "TAMU", "PZZA", "FAST", "CLEO", "STTP", "SKBM", "ROTI", "ADES",
    "KEJU", "CAMP", "DLTA", "MLBI", "BATA", "BIMA", "KBLV", "SMEV",
    "MPOW", "IBST", "PSAB", "JAWA", "EPMT", "NATO", "JARR", "FAPA",
    "SATO", "VICI", "PSSI", "PANR", "ISAP", "EDGE", "ARCI", "TRON",
    "NPGF", "TEBE", "BESS", "BULL", "FORU", "CBUT", "AGAR", "GRPM",
    "MANG", "SOLA", "AHAP", "VRNA", "RIGS", "KOTA", "LUCK", "BIPI",
    "JMAS", "OMRE", "VISI", "BINO", "LAND", "KJEN", "ZYRX", "CUAN",
    "DCII", "DADA", "NETV", "UVCR", "RELF", "HOPE", "CANI", "FWCT",
    "DEWI", "CARE", "OILS", "FOLK", "KAYU", "POLY", "LMAS", "ASLI",
    "RISJ", "TRUS", "WIFI", "TFAS", "SHIP", "PORT", "HILL", "NSSS",
    "MCOL", "HOMI", "LIFE", "TRUE", "INET", "ZONE", "TECH", "DATA",
    "PMMP", "SFAN", "VOKS", "KBLI", "IKAN", "JAST", "SOSS", "META",
    "AEGS", "OBMD", "KDTM", "LMSH", "BLES", "SINR", "ESTA", "BAPI",
]

SKIP_TICKERS = set()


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
    conn = db.get_connection(config)
    try:
        records = fetch_price_history(ticker, period)
        if not records:
            return 0
        count = 0
        for r in records:
            db.insert_price(conn, r["ticker"], r["trade_date"],
                            r["open"], r["high"], r["low"], r["close"], r["volume"])
            count += 1
        conn.commit()
        logger.info("Update %s: %d baris", ticker, count)
        return count
    finally:
        conn.close()


def update_all_tickers(config: dict, period: str = "1y", delay: float = 0.5) -> dict:
    conn = db.get_connection(config)
    results = {"success": 0, "empty": 0, "error": 0, "total": 0}
    for ticker in IDX_TICKERS:
        if ticker in SKIP_TICKERS:
            continue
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
            conn.commit()
        except Exception as e:
            logger.error("Update %s error: %s", ticker, e)
            results["error"] += 1
        time.sleep(delay)
    conn.close()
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
