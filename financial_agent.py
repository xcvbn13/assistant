"""Financial Intelligence Agent.

Kebijakan data:
- Data yang berubah cepat (harga terakhir, berita terbaru, profil/fundamental
  terbaru) di-refresh on-demand lewat `refresh_ticker`.
- Data yang jarang berubah (profil emiten, laporan fundamental, earnings,
  insider, kalender ekonomi, arsip berita + sentimen) di-scrape malam hari
  oleh nightly_scraper dan siap dipakai tanpa request publik tambahan.
"""

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import stock_analyzer
import stock_db as db
import stock_feeder as feeder
import stock_formatters as fmt
import stock_news as stocknews
import stock_portfolio as portfolio

logger = logging.getLogger(__name__)


def _open(config: dict):
    db.init_db(config)
    return db.get_connection(config)


# ── On-demand refresh (fresh data) ────────────────────────────────────────────

def refresh_ticker(config: dict, ticker: str, with_news: bool = True) -> dict:
    """Ambil data terbaru dari publik atas permintaan eksplisit."""
    ticker = ticker.upper().strip()
    result = {"ticker": ticker, "price_rows": 0, "profile": False, "news": 0}
    try:
        result["price_rows"] = feeder.update_ticker(config, ticker, period="6mo")
    except Exception as exc:
        logger.warning("refresh price %s: %s", ticker, exc)
        result["price_error"] = str(exc)

    try:
        info = feeder.fetch_info(ticker)
        if info and info.get("name") and info.get("name") != ticker:
            conn = _open(config)
            try:
                db.upsert_company(
                    conn, ticker,
                    name=info.get("name"), sector=info.get("sector"),
                    industry=info.get("industry"), profile=info.get("profile"),
                    market_cap=info.get("market_cap"), pe_ratio=info.get("pe_ratio"),
                    pb_ratio=info.get("pb_ratio"), eps=info.get("eps"),
                    dividend_yield=info.get("dividend_yield"), beta=info.get("beta"),
                    high_52w=info.get("52w_high"), low_52w=info.get("52w_low"),
                    currency=info.get("currency", "IDR"), source="yfinance",
                )
                conn.commit()
            finally:
                conn.close()
            result["profile"] = True
    except Exception as exc:
        result["profile_error"] = str(exc)

    if with_news:
        try:
            result["news"] = stocknews.fetch_rss(config, limit_per_feed=8)
        except Exception as exc:
            result["news_error"] = str(exc)
    return result


def refresh_tickers(config: dict, tickers: list[str], with_news: bool = False) -> dict:
    refreshed = []
    for ticker in tickers:
        if not ticker:
            continue
        try:
            feeder.update_ticker(config, ticker.upper(), period="5d")
            refreshed.append(ticker.upper())
        except Exception as exc:
            logger.warning("refresh %s: %s", ticker, exc)
    out = {"refreshed": refreshed}
    if with_news:
        out["news"] = stocknews.fetch_rss(config, limit_per_feed=5)
    return out


# ── 1. Stock Scanner ──────────────────────────────────────────────────────────

def scan_stocks(config: dict, min_signals: int = 2, max_pe: Optional[float] = None,
                sector: Optional[str] = None, top_n: int = 15) -> list[dict]:
    results = stock_analyzer.screen_market(config, min_signals=min_signals)
    if max_pe is not None or sector:
        conn = _open(config)
        try:
            for r in results:
                company = db.get_company(conn, r["ticker"]) or {}
                r["sector"] = company.get("sector")
                r["pe_ratio"] = company.get("pe_ratio")
        finally:
            conn.close()
        if max_pe is not None:
            results = [r for r in results if r.get("pe_ratio") is not None and r["pe_ratio"] <= max_pe]
        if sector:
            results = [r for r in results if (r.get("sector") or "").lower() == sector.lower()]
    return results[:top_n]


# ── 2. Fundamental Analyzer ───────────────────────────────────────────────────

def fundamental_analysis(config: dict, ticker: str) -> dict:
    ticker = ticker.upper()
    conn = _open(config)
    try:
        company = db.get_company(conn, ticker) or {}
        rows = db.get_fundamentals(conn, ticker, limit=8)
    finally:
        conn.close()

    metrics: dict = {}
    score = 0.0
    notes: list[str] = []

    pe = company.get("pe_ratio")
    pb = company.get("pb_ratio")
    div = company.get("dividend_yield")
    eps = company.get("eps")
    metrics.update(pe_ratio=pe, pb_ratio=pb, dividend_yield=div, eps=eps,
                   market_cap=company.get("market_cap"), sector=company.get("sector"))

    if pe is not None:
        if 0 < pe <= 12:
            score += 25
        elif 0 < pe <= 20:
            score += 18
        elif 0 < pe <= 30:
            score += 8
        elif pe > 40:
            score -= 8
    if pb is not None:
        if 0 < pb <= 1.5:
            score += 20
        elif 0 < pb <= 3:
            score += 12
        elif pb > 6:
            score -= 6
    if div is not None and div > 0:
        score += 10
    if eps is not None:
        score += 12 if eps > 0 else -12

    if rows:
        latest = rows[0]
        revenue = latest.get("revenue")
        net_income = latest.get("net_income")
        equity = latest.get("equity")
        debt = latest.get("total_debt")
        assets = latest.get("total_assets")
        growth = latest.get("growth_yoy")
        if growth is None and len(rows) >= 2:
            prev_rev = rows[1].get("revenue")
            if revenue and prev_rev:
                growth = (revenue / prev_rev - 1) * 100
        if revenue and net_income is not None:
            margin = net_income / revenue * 100
            metrics["net_margin_pct"] = round(margin, 2)
            if margin > 15:
                score += 12
            elif margin > 5:
                score += 6
        if assets and debt is not None:
            debt_ratio = debt / assets
            metrics["debt_ratio"] = round(debt_ratio, 3)
            if debt_ratio < 0.5:
                score += 8
        if growth is not None:
            metrics["growth_yoy_pct"] = round(growth, 2)
            if growth > 10:
                score += 15
            elif growth > 0:
                score += 8
            else:
                score -= 8
        metrics.update(revenue=revenue, net_income=net_income, latest_period=latest.get("period"),
                       report_date=latest.get("report_date"))
    else:
        notes.append("Data laporan fundamental belum ada — jalankan nightly scraper.")

    score = max(0.0, min(100.0, 50 + score))
    if score >= 70:
        rating = "ATTRACTIVE"
    elif score >= 45:
        rating = "NETRAL"
    else:
        rating = "LEMAH"
    return {
        "ticker": ticker, "company": company, "metrics": metrics,
        "fundamentals": rows, "score": round(score, 1), "rating": rating,
        "notes": notes, "updated_at": company.get("updated_at"),
    }


# ── 3. Technical Analyzer ─────────────────────────────────────────────────────

def technical_analysis(config: dict, ticker: str) -> dict:
    analysis = stock_analyzer.analyze_ticker(config, ticker.upper())
    if not analysis:
        return {"ticker": ticker.upper(), "error": "Data harga lokal belum cukup. Jalankan /update TICKER."}
    return {"ticker": ticker.upper(), **analysis}


# ── 4. News Sentiment ─────────────────────────────────────────────────────────

def news_sentiment(config: dict, ticker: Optional[str] = None, limit: int = 50) -> dict:
    from nightly_scraper import heuristic_sentiment
    conn = _open(config)
    try:
        if ticker:
            rows = conn.execute(
                """SELECT * FROM news_cache WHERE ticker = ?
                   ORDER BY fetched_at DESC LIMIT ?""",
                (ticker.upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM news_cache ORDER BY fetched_at DESC LIMIT ?", (limit,)
            ).fetchall()
    finally:
        conn.close()

    counts = {"positive": 0, "negative": 0, "neutral": 0}
    scores: list[float] = []
    items = []
    for r in rows:
        item = dict(r)
        label = item.get("sentiment")
        score = item.get("sentiment_score")
        if label not in counts:
            label, score = heuristic_sentiment(item.get("title", "") + " " + (item.get("summary") or ""))
        counts[label] += 1
        score = float(score or 0.0)
        scores.append(score)
        item["sentiment"] = label
        item["sentiment_score"] = score
        items.append(item)

    avg = round(sum(scores) / len(scores), 3) if scores else 0.0
    if avg > 0.15:
        overall = "POSITIVE"
    elif avg < -0.15:
        overall = "NEGATIVE"
    else:
        overall = "NETRAL"
    return {"ticker": ticker.upper() if ticker else None, "overall": overall,
            "avg_score": avg, "counts": counts, "total": len(items), "items": items[:10]}


# ── 5. Earnings Monitor ───────────────────────────────────────────────────────

def earnings_monitor(config: dict, ticker: Optional[str] = None) -> dict:
    conn = _open(config)
    try:
        rows = db.get_earnings(conn, ticker, limit=30)
    finally:
        conn.close()
    return {"ticker": ticker.upper() if ticker else None, "earnings": rows}


# ── 6. Insider Activity ───────────────────────────────────────────────────────

def insider_activity(config: dict, ticker: Optional[str] = None) -> dict:
    conn = _open(config)
    try:
        rows = db.get_insider(conn, ticker, limit=30)
    finally:
        conn.close()
    return {"ticker": ticker.upper() if ticker else None, "transactions": rows}


# ── 7. Portfolio Tracker ──────────────────────────────────────────────────────

def portfolio_tracker(config: dict, refresh: bool = False) -> dict:
    if refresh:
        conn = _open(config)
        try:
            tickers = sorted({p["ticker"] for p in db.get_portfolio(conn, only_open=True)})
        finally:
            conn.close()
        refresh_tickers(config, tickers)
    return portfolio.get_portfolio_summary(config)


# ── 8. Watchlist Alert ────────────────────────────────────────────────────────

def watchlist_status(config: dict, refresh: bool = False) -> dict:
    conn = _open(config)
    try:
        watchlist = db.get_watchlist(conn)
    finally:
        conn.close()
    if refresh:
        refresh_tickers(config, [w["ticker"] for w in watchlist])
    conn = _open(config)
    try:
        prices = {}
        for w in watchlist:
            row = db.get_latest_price(conn, w["ticker"])
            if row:
                prices[w["ticker"]] = row["close"]
    finally:
        conn.close()
    return {"watchlist": watchlist, "prices": prices}


def watchlist_alerts(config: dict, refresh: bool = False) -> dict:
    if refresh:
        conn = _open(config)
        try:
            watchlist = db.get_watchlist(conn)
        finally:
            conn.close()
        refresh_tickers(config, [w["ticker"] for w in watchlist])
    return {"alerts": portfolio.check_alerts(config)}


# ── 9. Economic Calendar ──────────────────────────────────────────────────────

def economic_calendar(config: dict, days: int = 7) -> dict:
    conn = _open(config)
    try:
        rows = db.get_calendar_events(conn, days=days)
    finally:
        conn.close()
    return {"days": days, "events": rows}


# ── 10. Investment Research ───────────────────────────────────────────────────

RESEARCH_PROMPT = """Anda analis saham IDX. Susun investment thesis ringkas (maks 18 baris) HANYA dari data lokal berikut.
Jangan mengarang data yang tidak ada. Sertakan: tesis, katalis, risiko, verdict (BUY/HOLD/SELL), dan level yang relevan.

## {ticker} — {name} ({sector})
Harga terakhir: {price} ({change}%)
Teknikal: verdict {verdict}, buy {buy_pct}%, RSI {rsi}, sinyal {signals}
Fundamental: skor {f_score} ({rating}), PE {pe}, PB {pb}, EPS {eps}, growth {growth}%, margin {margin}%, debt ratio {debt}
Sentimen berita: {sentiment} (avg {sent_score}, {news_total} berita)
Earnings terakhir: {earnings}
Insider: {insider}
Data updated: {updated}"""


def investment_research(config: dict, ticker: str, use_ai: bool = True) -> dict:
    ticker = ticker.upper()
    tech = technical_analysis(config, ticker)
    fund = fundamental_analysis(config, ticker)
    sent = news_sentiment(config, ticker, limit=20)
    earn = earnings_monitor(config, ticker)["earnings"][:3]
    insider = insider_activity(config, ticker)["transactions"][:5]

    analysis_text = ""
    if use_ai:
        try:
            import stock_ai
            ind = tech.get("indicators", {}) if "error" not in tech else {}
            sc = tech.get("score", {}) if "error" not in tech else {}
            met = fund.get("metrics", {})
            signals = ", ".join(s.get("type", "") for s in tech.get("signals", [])[:5]) or "-"
            earnings_txt = "; ".join(
                f"{e.get('period')}: EPS {e.get('eps_actual')} vs est {e.get('eps_estimate')}"
                for e in earn
            ) or "-"
            insider_txt = "; ".join(
                f"{i.get('txn_date')} {i.get('insider')} {i.get('txn_type')} {i.get('shares')}"
                for i in insider
            ) or "-"
            prompt = RESEARCH_PROMPT.format(
                ticker=ticker, name=fund.get("company", {}).get("name") or ticker,
                sector=met.get("sector") or "-",
                price=f"{ind.get('close'):,.0f}" if ind.get("close") else "N/A",
                change=f"{ind.get('change_pct'):+.2f}" if ind.get("change_pct") is not None else "N/A",
                verdict=sc.get("verdict", "N/A"), buy_pct=sc.get("buy_pct", "N/A"),
                rsi=f"{ind.get('rsi'):.1f}" if ind.get("rsi") else "N/A", signals=signals,
                f_score=fund.get("score"), rating=fund.get("rating"),
                pe=met.get("pe_ratio"), pb=met.get("pb_ratio"), eps=met.get("eps"),
                growth=met.get("growth_yoy_pct"), margin=met.get("net_margin_pct"),
                debt=met.get("debt_ratio"),
                sentiment=sent.get("overall"), sent_score=sent.get("avg_score"),
                news_total=sent.get("total"), earnings=earnings_txt, insider=insider_txt,
                updated=(fund.get("company") or {}).get("updated_at") or "-",
            )
            analysis_text = stock_ai._run_opencode(prompt, timeout=120) or ""
        except Exception as exc:
            logger.warning("research AI %s: %s", ticker, exc)

    if not analysis_text:
        analysis_text = "\n".join([
            f"Investment Thesis {ticker}",
            f"- Fundamental: {fund['rating']} (skor {fund['score']}) — PE {fund['metrics'].get('pe_ratio')}, PB {fund['metrics'].get('pb_ratio')}",
            f"- Teknikal: {tech.get('score', {}).get('verdict', 'N/A') if 'error' not in tech else tech.get('error')}",
            f"- Sentimen berita: {sent['overall']} ({sent['avg_score']})",
            "- Catatan: AI tidak tersedia; ringkasan deterministik dari data lokal.",
        ])
    return {"ticker": ticker, "technical": tech, "fundamental": fund,
            "sentiment": sent, "earnings": earn, "insider": insider, "analysis": analysis_text}


# ── Morning advice (08:00) ────────────────────────────────────────────────────

MORNING_PROMPT = """Anda analis pasar saham IDX. Berdasarkan data teknikal + sentimen lokal berikut,
buat morning call Bahasa Indonesia maks 8 baris: sentimen pasar, sektor kuat, 3 top pick + alasan, risiko.
Jangan mengarang data. Jangan gunakan tools.

Tanggal: {date}
{rows}"""


def morning_advice(config: dict, use_ai: bool = True) -> dict:
    results = scan_stocks(config, min_signals=2, top_n=10)
    if not results:
        return {"ok": False, "text": "⚠️ Belum ada sinyal teknikal lokal. Data akan disiapkan oleh nightly scraper (23:00–04:00)."}
    rows = []
    for r in results:
        sent = news_sentiment(config, r["ticker"], limit=15)
        r["sentiment"] = sent["overall"]
        r["sentiment_score"] = sent["avg_score"]
        rows.append(
            f"- {r['ticker']}: Rp {r['close']:,.0f} ({r.get('change_pct') or 0:+.2f}%), "
            f"score {r['buy_pct']:.0f}% {r['verdict']}, sentimen {sent['overall']} ({sent['avg_score']})"
        )
    now = datetime.now(timezone.utc).astimezone()
    text = "\n".join([
        f"Morning Call — {now:%d %b %Y %H:%M}",
        *rows[:5],
    ])
    ai_text = ""
    if use_ai:
        try:
            import stock_ai
            ai_text = stock_ai._run_opencode(
                MORNING_PROMPT.format(date=now.strftime("%Y-%m-%d"), rows="\n".join(rows)),
                timeout=90,
            ) or ""
        except Exception as exc:
            logger.warning("morning AI: %s", exc)
    if ai_text:
        text += f"\n\n🤖 {ai_text[:1800]}"
    return {"ok": True, "text": text, "results": results}


# ── Formatting ────────────────────────────────────────────────────────────────

def format_fundamental(data: dict) -> str:
    c = data.get("company", {})
    m = data.get("metrics", {})
    lines = [
        f"🏢 *{data['ticker']} — {c.get('name') or data['ticker']}*",
        f"Sektor: {c.get('sector') or 'N/A'} │ Skor: *{data['score']}* ({data['rating']})",
        f"PE: {m.get('pe_ratio')} │ PB: {m.get('pb_ratio')} │ EPS: {m.get('eps')}",
        f"Dividend: {m.get('dividend_yield')} │ Growth: {m.get('growth_yoy_pct')}% │ Margin: {m.get('net_margin_pct')}%",
        f"Debt ratio: {m.get('debt_ratio')} │ Periode: {m.get('latest_period') or '-'}",
    ]
    if data.get("notes"):
        lines.append("ℹ️ " + " ".join(data["notes"]))
    return "\n".join(lines)


def format_earnings(data: dict) -> str:
    rows = data.get("earnings") or []
    if not rows:
        return "📭 Data earnings belum tersedia. Akan diisi nightly scraper."
    lines = ["📈 *Earnings Monitor:*", "| Ticker | Periode | Tanggal | EPS | Est | Surprise |", "|---|---|---|---|---|---|"]
    for e in rows[:15]:
        lines.append(
            f"| {e.get('ticker')} | {e.get('period')} | {e.get('report_date') or '-'} "
            f"| {e.get('eps_actual')} | {e.get('eps_estimate')} | {e.get('surprise_pct')}% |"
        )
    return "\n".join(lines)


def format_sentiment(data: dict) -> str:
    c = data.get("counts", {})
    label = {"POSITIVE": "🟢", "NEGATIVE": "🔴", "NETRAL": "⚪"}.get(data.get("overall"), "⚪")
    lines = [
        f"📰 *News Sentiment {data.get('ticker') or 'Market'}*",
        f"{label} {data.get('overall')} — avg {data.get('avg_score')} "
        f"(+{c.get('positive', 0)} / -{c.get('negative', 0)} / 0:{c.get('neutral', 0)}, total {data.get('total', 0)})",
    ]
    for n in data.get("items", [])[:8]:
        icon = {"positive": "🟢", "negative": "🔴"}.get(n.get("sentiment"), "⚪")
        lines.append(f"{icon} {n.get('source')}: {n.get('title')}")
    return "\n".join(lines)


def format_insider(data: dict) -> str:
    rows = data.get("transactions") or []
    if not rows:
        return "📭 Data transaksi insider belum tersedia."
    lines = ["🕵️ *Insider Activity:*", "| Tanggal | Ticker | Insider | Aksi | Shares |", "|---|---|---|---|---|"]
    for i in rows[:15]:
        lines.append(
            f"| {i.get('txn_date') or '-'} | {i.get('ticker') or '-'} | {str(i.get('insider') or '-')[:24]} "
            f"| {i.get('txn_type') or '-'} | {i.get('shares')} |"
        )
    return "\n".join(lines)


def format_calendar(data: dict) -> str:
    rows = data.get("events") or []
    if not rows:
        return "📅 Kalender ekonomi belum ada data untuk periode ini."
    lines = [f"📅 *Economic Calendar ({data.get('days')} hari):*",
             "| Tanggal | Negara | Event | Impact | Est | Prev |", "|---|---|---|---|---|---|"]
    for e in rows[:20]:
        lines.append(
            f"| {e.get('event_date')} {e.get('event_time') or ''} | {e.get('country')} "
            f"| {str(e.get('event'))[:45]} | {e.get('impact')} | {e.get('forecast') or '-'} | {e.get('previous') or '-'} |"
        )
    return "\n".join(lines)
