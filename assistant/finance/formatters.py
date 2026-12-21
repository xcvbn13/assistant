"""Formatter output Telegram untuk data saham."""


def _f(val, fmt_spec=",.0f"):
    if val is None:
        return "N/A"
    if isinstance(val, float):
        return f"{val:{fmt_spec}}"
    return str(val)


def format_indicator(ticker: str, info: dict, indicators: dict,
                     signals: list[dict], score: dict) -> str:
    name = info.get("name", ticker)
    close = indicators.get("close", 0)
    change = indicators.get("change_pct", 0)
    arrow = "🟢" if (change or 0) > 0 else ("🔴" if change < 0 else "⚪")

    lines = [
        f"📊 *{ticker.upper()} — {name}*",
        f"{arrow} Rp {close:,.0f} \\({change:+.2f}%\\)",
        f"Vol: {indicators.get('volume', 0):,} \\({indicators.get('volume_ratio', 1):.1f}x\\)",
        "",
        "*Indikator Teknikal:*",
        f"`MA5:` {_f(indicators.get('ma5'))}  `MA10:` {_f(indicators.get('ma10'))}  `MA20:` {_f(indicators.get('ma20'))}",
        f"`MA50:` {_f(indicators.get('ma50'))}  `MA200:` {_f(indicators.get('ma200'))}",
        f"`RSI:` {_f(indicators.get('rsi'), '.1f')}  `Stoch K/D:` {_f(indicators.get('stoch_k'), '.1f')}/{_f(indicators.get('stoch_d'), '.1f')}",
        f"`MACD:` {_f(indicators.get('macd'), '.2f')}  `Signal:` {_f(indicators.get('macd_signal'), '.2f')}",
        f"`BB:` {_f(indicators.get('bb_lower'))} — {_f(indicators.get('bb_upper'))}  `ATR:` {_f(indicators.get('atr'), '.2f')}",
        "",
        "*Sinyal:*",
    ]

    for s in signals:
        emoji = "🟢" if s["direction"] == "BUY" else ("🔴" if s["direction"] == "SELL" else "⚪")
        lines.append(f"{emoji} _{s['type']}_ \\({s['strength']}\\) — {s['detail']}")

    verdict_emoji = {
        "STRONG_BUY": "🟢🟢",
        "BUY": "🟢",
        "HOLD": "⚪",
        "SELL": "🔴",
        "STRONG_SELL": "🔴🔴",
    }
    v = score.get("verdict", "HOLD")
    lines.append("")
    lines.append(
        f"*Verdict:* {verdict_emoji.get(v, '⚪')} *{v}* \\(Buy: {score.get('buy_pct', 50):.1f}%\\) "
        f"\\[{score.get('buy_signals', 0)}B/{score.get('sell_signals', 0)}S\\]"
    )

    return "\n".join(lines)


def format_screening(results: list[dict], top_n: int = 15) -> str:
    if not results:
        return "⚠️ Tidak ada saham yang memenuhi kriteria screening."

    lines = ["🔍 *Hasil Screening Saham IDX*", ""]
    lines.append("| Ticker | Harga | Chg | Score | Verdict |")
    lines.append("|--------|-------|-----|-------|---------|")

    verdict_emoji = {
        "STRONG_BUY": "🟢🟢",
        "BUY": "🟢",
        "HOLD": "⚪",
        "SELL": "🔴",
        "STRONG_SELL": "🔴🔴",
    }

    for r in results[:top_n]:
        v = r.get("verdict", "HOLD")
        emoji = verdict_emoji.get(v, "")
        lines.append(
            f"| {r['ticker']} | {r['close']:,.0f} | {r.get('change_pct') or 0:+.1f}% "
            f"| {r['buy_pct']:.0f}% | {emoji} {v} |"
        )

    return "\n".join(lines)


def format_portfolio(summary: dict) -> str:
    lines = ["💰 *Portofolio*", ""]

    lines.append(f"*Equity:* Rp {summary['equity']:,.0f}")

    urpl = summary["unrealized_pnl"]
    sign = "+" if urpl >= 0 else ""
    lines.append(f"*Unrealized P/L:* Rp {sign}{urpl:,.0f} \\({summary['unrealized_pnl_pct']:+.2f}%\\)")

    rn = summary["realized_net"]
    rsign = "+" if rn >= 0 else ""
    lines.append(f"*Realized Net:* Rp {rsign}{rn:,.0f}")
    lines.append(f"  └ Gain: Rp {summary['trading_gain']:+,.0f}")
    lines.append(f"  └ Loss: Rp {summary['trading_loss']:+,.0f}")
    if summary["dividend_income"] > 0:
        lines.append(f"  └ Dividend: Rp {summary['dividend_income']:+,.0f}")
    lines.append("")

    if summary["open_positions"]:
        lines.append("| Ticker | Lot | Avg | Price | P/L | % |")
        lines.append("|--------|-----|-----|-------|-----|---|")
        for p in summary["open_positions"]:
            emoji = "🟢" if p["pnl"] >= 0 else "🔴"
            pnl_pct = f"{p['pnl_pct']:+.1f}%" if p.get("pnl_pct") is not None else "N/A"
            lines.append(
                f"| {emoji} *{p['ticker']}* | {p['qty']} | {p['avg_price']:,.0f} "
                f"| {p['current_price']:,.0f} "
                f"| {p['pnl']:+,.0f} | {pnl_pct} |"
            )
    else:
        lines.append("_Tidak ada posisi terbuka_")

    return "\n".join(lines)


def format_news(news_list: list[dict], max_items: int = 10) -> str:
    if not news_list:
        return "📰 Belum ada berita tersimpan."

    lines = ["📰 *Berita Pasar Terkini*", ""]
    for n in news_list[:max_items]:
        ticker = f" \\[{n['ticker']}\\]" if n.get("ticker") else ""
        lines.append(f"• *{n['source']}{ticker}*: {n['title']}")

    return "\n".join(lines)


def format_watchlist(watchlist: list[dict], prices: dict = None) -> str:
    if not watchlist:
        return "⭐ Watchlist kosong. Gunakan `/pantau tambah <ticker>`"

    lines = ["⭐ *Watchlist*", ""]
    for w in watchlist:
        ticker = w["ticker"]
        price_str = ""
        if prices and ticker in prices:
            p = prices[ticker]
            price_str = f" — Rp {p:,.0f}"
        lines.append(f"• *{ticker}*{price_str}")
        if w.get("alert_high"):
            lines.append(f"   Alert High: Rp {w['alert_high']:,.0f}")
        if w.get("alert_low"):
            lines.append(f"   Alert Low: Rp {w['alert_low']:,.0f}")

    return "\n".join(lines)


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
