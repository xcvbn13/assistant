"""Job scheduler: daily digest, periodic screening, alert monitoring."""

import asyncio
import logging
from datetime import datetime, timezone

import stock_ai
import stock_analyzer
import stock_db as db
import stock_feeder as feeder
import stock_formatters as fmt
import stock_news as news
import stock_portfolio as portfolio

logger = logging.getLogger(__name__)


async def update_prices_job(config: dict) -> str:
    tickers = feeder.IDX_TICKERS[:50]
    conn = db.get_connection(config)
    updated = 0
    for ticker in tickers:
        records = feeder.fetch_price_history(ticker, period="5d")
        if records:
            for r in records:
                db.insert_price(conn, r["ticker"], r["trade_date"],
                                r["open"], r["high"], r["low"], r["close"], r["volume"])
            updated += 1
        await asyncio.sleep(0.3)
    conn.commit()
    conn.close()
    return f"Update harga: {updated}/{len(tickers)} saham"


async def fetch_news_job(config: dict) -> str:
    rss_count = await asyncio.to_thread(news.fetch_rss, config)
    return f"Fetch berita: {rss_count} artikel baru"


async def alert_check_job(config: dict) -> list[dict]:
    return await asyncio.to_thread(portfolio.check_alerts, config)


async def daily_digest_job(config: dict) -> str:
    conn = db.get_connection(config)
    try:
        recent_news = db.get_recent_news(conn, limit=15)
        tickers = db.get_all_tickers(conn)[:20]
    finally:
        conn.close()

    market_lines = []
    for ticker in tickers:
        analysis = stock_analyzer.analyze_ticker(config, ticker)
        if not analysis:
            continue
        ind = analysis["indicators"]
        market_lines.append(
            f"- *{ticker}*: Rp {ind['close']:,.0f} ({ind.get('change_pct') or 0:+.2f}%), "
            f"RSI: {ind.get('rsi') or 50:.0f}, Vol: {ind.get('volume_ratio', 1):.1f}x"
        )
    market_summary = "\n".join(market_lines[:15])

    result = stock_ai.generate_daily_digest(recent_news, market_summary)

    if result:
        now = datetime.now(timezone.utc).astimezone()
        logger.info("Daily digest generated at %s", now.isoformat())
    return result or "Gagal generate daily digest"


async def screen_job(config: dict, use_pro: bool = False) -> str:
    conn = db.get_connection(config)
    try:
        tickers = db.get_all_tickers(conn)
    finally:
        conn.close()

    if not tickers:
        tickers = feeder.IDX_TICKERS[:30]

    results = stock_analyzer.screen_market(config, min_signals=2)
    if not results:
        return "Tidak ada sinyal trading yang terdeteksi."

    top = results[:20]
    ai_top = stock_ai.screen_with_ai(top, use_pro=use_pro)
    table = fmt.format_screening(top)

    output = table
    if ai_top:
        output += f"\n\n🤖 *AI Recommendation:*\n{ai_top}"

    return output
