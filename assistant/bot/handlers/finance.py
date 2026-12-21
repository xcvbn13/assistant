"""Finance & stock commands."""

import asyncio
import logging
from telegram import Update
from telegram.ext import ContextTypes

from assistant import db
from assistant.bot.helpers import _edit_or_send, get_config, log_error
from assistant.finance import (
    ai_analysis, corpact, feed, formatters as fmt, intelligence, news, portfolio,
    technical, tickers as ticker_store,
)

logger = logging.getLogger(__name__)


async def cmd_saham(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    if not context.args:
        await update.message.reply_text(
            "📊 *Analisis Saham*\n\n"
            "Gunakan: `/saham <kode> [pro]`\n"
            "Contoh:\n"
            "  `/saham BBCA` — Analisis cepat (flash)\n"
            "  `/saham BBCA pro` — Analisis mendalam (pro)\n"
            "  `/saham BBRI force` — Fetch data terbaru dulu"
        )
        return
    ticker = context.args[0].upper()
    use_pro = "pro" in context.args
    force = "force" in context.args

    status_msg = await update.message.reply_text(f"📊 Menganalisis *{ticker}*...")

    try:
        if force:
            feed.update_ticker(cfg, ticker)
        analysis = await asyncio.to_thread(technical.analyze_ticker, cfg, ticker)
        if not analysis:
            await status_msg.edit_text(f"❌ Data untuk saham `{ticker}` tidak tersedia.\nCoba `/saham {ticker} force` untuk fetch data.")
            return
        with db.session(cfg) as conn:
            company = db.get_company(conn, ticker) or {}
        if company.get("name"):
            info = {
                "name": company["name"], "sector": company.get("sector") or "N/A",
                "industry": company.get("industry") or "N/A",
                "market_cap": company.get("market_cap"), "pe_ratio": company.get("pe_ratio"),
                "pb_ratio": company.get("pb_ratio"), "dividend_yield": company.get("dividend_yield"),
                "beta": company.get("beta"), "eps": company.get("eps"),
                "52w_high": company.get("high_52w"), "52w_low": company.get("low_52w"),
            }
        else:
            info = await asyncio.to_thread(feed.fetch_info, ticker)
        news_list = await asyncio.to_thread(news.find_ticker_news, cfg, ticker)
    except Exception as e:
        log_error(cfg, "saham_fetch", e)
        await status_msg.edit_text(f"❌ Gagal fetch data: {e}")
        return

    indicator_text = fmt.format_indicator(ticker, info, analysis["indicators"],
                                                 analysis["signals"], analysis["score"])
    await status_msg.edit_text(indicator_text)

    await update.message.reply_text("🤖 Meminta analisis AI...")
    try:
        ai_result = ai_analysis.analyze_stock(
            ticker, analysis["indicators"], analysis["signals"],
            analysis["score"], info, news_list, use_pro=use_pro,
            model=cfg["stock"].get("pro_model" if use_pro else "flash_model"),
        )
    except Exception as e:
        log_error(cfg, "saham_ai", e)
        ai_result = None

    if ai_result:
        model_label = "Pro" if use_pro else "Flash"
        await update.message.reply_text(
            f"🤖 *AI Analysis \\({model_label}\\):*\n\n{ai_result[:4000]}"
        )
        with db.session(cfg) as conn:
            db.insert_signal(conn, ticker, analysis["indicators"]["date"],
                             analysis["score"]["verdict"],
                             analysis["indicators"], ai_result[:2000])
    else:
        await update.message.reply_text("⚠️ AI analysis tidak tersedia.")


async def cmd_sinyal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    use_pro = "pro" in context.args if context.args else False
    label = "Pro" if use_pro else "Flash"

    status_msg = await update.message.reply_text(f"🔍 Screening saham \\({label}\\)...")

    try:
        results = await asyncio.to_thread(technical.screen_market, cfg, min_signals=2)
        if not results:
            await status_msg.edit_text("⚠️ Tidak ada sinyal trading terdeteksi. Update data dulu dengan `/saham <ticker> force`")
            return

        table = fmt.format_screening(results, top_n=15)
        await status_msg.edit_text(table)

        await update.message.reply_text(f"🤖 AI screening \\({label}\\)...")
        ai_result = ai_analysis.screen_with_ai(results[:20], use_pro=use_pro, model=cfg["stock"].get("pro_model" if use_pro else "flash_model"))
        if ai_result:
            await update.message.reply_text(f"🤖 *AI Pick:*\n\n{ai_result[:4000]}")
        else:
            await update.message.reply_text("⚠️ AI screening tidak tersedia.")
    except Exception as e:
        log_error(cfg, "sinyal", e)
        await status_msg.edit_text(f"❌ Gagal screening: {e}")


async def cmd_pantau(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    if not context.args:
        try:
            data = await asyncio.to_thread(intelligence.watchlist_status, cfg)
            text = fmt.format_watchlist(data["watchlist"], data["prices"])
            await update.message.reply_text(text)
        except Exception as e:
            log_error(cfg, "pantau_view", e)
            await update.message.reply_text(f"❌ Gagal: {e}")
        return

    sub = context.args[0].lower()

    if sub == "cek":
        status_msg = await update.message.reply_text("🔔 Cek alert watchlist (refresh harga)...")
        try:
            data = await asyncio.to_thread(intelligence.watchlist_alerts, cfg, True)
            alerts = data["alerts"]
            if not alerts:
                await status_msg.edit_text("✅ Tidak ada alert watchlist.")
                return
            lines = ["🔔 *Watchlist Alerts:*"]
            for a in alerts:
                lines.append(
                    f"• *{a['ticker']}* {a['alert_type']} — Rp {a['current_price']:,.0f} "
                    f"(trigger {a['alert_price']:,.0f})"
                )
            await status_msg.edit_text("\n".join(lines))
        except Exception as e:
            log_error(cfg, "pantau_cek", e)
            await status_msg.edit_text(f"❌ Gagal cek alert: {e}")
        return

    if sub == "tambah" and len(context.args) >= 2:
        ticker = context.args[1].upper()
        alert_high = None
        alert_low = None
        notes = None
        i = 2
        while i < len(context.args):
            if context.args[i].startswith("high="):
                try:
                    alert_high = float(context.args[i].split("=", 1)[1])
                except ValueError:
                    pass
            elif context.args[i].startswith("low="):
                try:
                    alert_low = float(context.args[i].split("=", 1)[1])
                except ValueError:
                    pass
            else:
                notes = context.args[i]
            i += 1
        try:
            with db.session(cfg) as conn:
                db.add_watchlist(conn, ticker, alert_high, alert_low, notes)
            await update.message.reply_text(
                f"⭐ *{ticker}* ditambahkan ke watchlist"
                + (f" \\(alert: >{alert_high:,.0f}\\)" if alert_high else "")
                + (f" \\(alert: <{alert_low:,.0f}\\)" if alert_low else "")
            )
        except Exception as e:
            log_error(cfg, "pantau_tambah", e)
            await update.message.reply_text(f"❌ Gagal: {e}")

    elif sub == "hapus" and len(context.args) >= 2:
        ticker = context.args[1].upper()
        try:
            with db.session(cfg) as conn:
                db.remove_watchlist(conn, ticker)
            await update.message.reply_text(f"🗑️ *{ticker}* dihapus dari watchlist")
        except Exception as e:
            log_error(cfg, "pantau_hapus", e)
            await update.message.reply_text(f"❌ Gagal: {e}")

    else:
        await update.message.reply_text(
            "⭐ *Watchlist*\n\n"
            "`/pantau` — Lihat watchlist + harga lokal\n"
            "`/pantau tambah <ticker> [high=X] [low=X]` — Tambah\n"
            "`/pantau hapus <ticker>` — Hapus\n"
            "`/pantau cek` — Refresh harga + cek alert\n\n"
            "Contoh: `/pantau tambah BBCA high=10000 low=9000`"
        )


async def cmd_berita(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    ticker = None
    if context.args:
        ticker = context.args[0].upper()

    status_msg = await update.message.reply_text("📰 Mengambil berita...")

    try:
        if ticker:
            news_list = await asyncio.to_thread(news.find_ticker_news, cfg, ticker)
        else:
            await asyncio.to_thread(news.fetch_rss, cfg, limit_per_feed=5)
            news_list = await asyncio.to_thread(news.find_market_news, cfg)
        text = fmt.format_news(news_list, max_items=12)
        await status_msg.edit_text(text)
    except Exception as e:
        log_error(cfg, "berita", e)
        await status_msg.edit_text(f"❌ Gagal fetch berita: {e}")


async def cmd_emiten(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    args = context.args or []
    sub = args[0].lower() if args else "list"

    if sub == "tambah" and len(args) >= 2:
        name = " ".join(args[2:]) or None
        try:
            row = await asyncio.to_thread(ticker_store.add_ticker, cfg, args[1], name)
            await update.message.reply_text(
                f"✅ Emiten `{row['ticker']}` ditambahkan ke registry.\n"
                f"Nightly scraper akan mengambil data lengkapnya; jalankan `/update {row['ticker']}` untuk refresh sekarang."
            )
        except ValueError as e:
            await update.message.reply_text(f"❌ {e}")
        except Exception as e:
            log_error(cfg, "emiten_tambah", e)
            await update.message.reply_text(f"❌ Gagal tambah emiten: {e}")
        return

    if sub in ("hapus", "remove") and len(args) >= 2:
        try:
            removed = await asyncio.to_thread(ticker_store.remove_ticker, cfg, args[1])
            if removed:
                await update.message.reply_text(f"🗑️ Emiten `{args[1].upper()}` dihapus dari registry.")
            else:
                await update.message.reply_text(f"⚠️ Emiten `{args[1].upper()}` tidak ada di registry.")
        except ValueError as e:
            await update.message.reply_text(f"❌ {e}")
        except Exception as e:
            log_error(cfg, "emiten_hapus", e)
            await update.message.reply_text(f"❌ Gagal hapus emiten: {e}")
        return

    if sub in ("list", "daftar"):
        try:
            details = await asyncio.to_thread(ticker_store.list_ticker_details, cfg)
            codes = ", ".join(r["ticker"] for r in details)
            await _edit_or_send(
                update, await update.message.reply_text("📈 Memuat registry emiten..."),
                f"📈 *Registry Emiten IDX* ({len(details)} aktif):\n`{codes}`",
            )
        except Exception as e:
            log_error(cfg, "emiten_list", e)
            await update.message.reply_text(f"❌ Gagal list emiten: {e}")
        return

    await update.message.reply_text(
        "📈 *Registry Emiten IDX*\n\n"
        "`/emiten` — Lihat daftar emiten\n"
        "`/emiten tambah <kode> [nama]` — Tambah emiten\n"
        "`/emiten hapus <kode>` — Hapus emiten\n\n"
        "Contoh: `/emiten tambah AAAA PT Contoh Tbk`"
    )


async def cmd_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Update data harga saham."""
    cfg = get_config(context)
    ticker = context.args[0].upper() if context.args else None

    if ticker:
        status_msg = await update.message.reply_text(f"📡 Refresh on-demand *{ticker}*...")
        try:
            res = await asyncio.to_thread(intelligence.refresh_ticker, cfg, ticker)
            await status_msg.edit_text(
                f"✅ *{ticker}*: {res.get('price_rows', 0)} baris harga, "
                f"profil {'ok' if res.get('profile') else 'skip'}, berita {res.get('news', 0)} artikel"
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ Gagal update {ticker}: {e}")
    else:
        status_msg = await update.message.reply_text("📡 Update data saham (batch 50)...")
        try:
            tickers = ticker_store.list_tickers(cfg)[:50]
            updated = 0
            for t in tickers:
                count = feed.update_ticker(cfg, t, period="1mo")
                if count:
                    updated += 1
            await status_msg.edit_text(f"✅ {updated}/{len(tickers)} saham diperbarui")
        except Exception as e:
            await status_msg.edit_text(f"❌ Gagal: {e}")


async def cmd_corpact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    status_msg = await update.message.reply_text("🏢 Memantau corporate action terbaru...")
    try:
        announcements = await asyncio.to_thread(corpact.scrape_idx_announcements)
        corp_actions = corpact.filter_corp_actions(announcements)
        if not corp_actions:
            await status_msg.edit_text("📭 Tidak ada corporate action signifikan hari ini.")
            return

        lines = ["🏢 *Corporate Action Terbaru*", ""]
        for ca in corp_actions[:12]:
            ticker = ca.get("ticker") or "?"
            lines.append(f"• *{ticker}* \\[{ca['category']}\\] — {ca['title'][:80]}")
            if ca.get("url"):
                lines.append(f"  [Link]({ca['url']})")

        await status_msg.edit_text("\n".join(lines[:30]))

        if context.args and "ai" in context.args:
            await update.message.reply_text("🤖 Menganalisis corporate action...")
            for ca in corp_actions[:5]:
                if not ca.get("ticker"):
                    continue
                key_info = corpact.extract_key_info(ca["title"], ca["category"])
                prompt = corpact.CORP_ACT_PROMPT.format(
                    ticker=ca["ticker"], category=ca["category"],
                    title=ca["title"], key_info=key_info or "-",
                )
                result = ai_analysis._run_opencode(prompt, model=cfg["stock"].get("flash_model"), timeout=60)
                if result:
                    await update.message.reply_text(
                        f"🤖 *{ca['ticker']} \\[{ca['category']}\\]*\n\n{result[:1500]}"
                    )
                    await asyncio.sleep(1)
    except Exception as e:
        log_error(cfg, "corpact", e)
        await status_msg.edit_text(f"❌ Gagal: {e}")


async def cmd_riset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    if not context.args:
        await update.message.reply_text("Penggunaan: `/riset <ticker>`")
        return
    ticker = context.args[0].upper()
    msg = await update.message.reply_text(f"🧠 Menyusun riset *{ticker}* dari data lokal...")
    try:
        data = await asyncio.to_thread(intelligence.investment_research, cfg, ticker)
        await _edit_or_send(update, msg, f"📄 *{ticker}*\n\n{data['analysis']}")
    except Exception as e:
        log_error(cfg, "riset", e)
        await _edit_or_send(update, msg, f"❌ Gagal riset: {e}")


async def cmd_fundamental(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    if not context.args:
        await update.message.reply_text("Penggunaan: `/fundamental <ticker>`")
        return
    ticker = context.args[0].upper()
    msg = await update.message.reply_text(f"🏢 Analisis fundamental *{ticker}*...")
    try:
        data = await asyncio.to_thread(intelligence.fundamental_analysis, cfg, ticker)
        await _edit_or_send(update, msg, fmt.format_fundamental(data))
    except Exception as e:
        log_error(cfg, "fundamental", e)
        await _edit_or_send(update, msg, f"❌ Gagal fundamental: {e}")


async def cmd_earnings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("📈 Cek earnings...")
    try:
        data = await asyncio.to_thread(intelligence.earnings_monitor, cfg, ticker)
        await _edit_or_send(update, msg, fmt.format_earnings(data))
    except Exception as e:
        log_error(cfg, "earnings", e)
        await _edit_or_send(update, msg, f"❌ Gagal earnings: {e}")


async def cmd_sentimen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("📰 Analisis sentimen...")
    try:
        data = await asyncio.to_thread(intelligence.news_sentiment, cfg, ticker)
        await _edit_or_send(update, msg, fmt.format_sentiment(data))
    except Exception as e:
        log_error(cfg, "sentimen", e)
        await _edit_or_send(update, msg, f"❌ Gagal sentimen: {e}")


async def cmd_insider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    ticker = context.args[0].upper() if context.args else None
    msg = await update.message.reply_text("🕵️ Cek insider activity...")
    try:
        data = await asyncio.to_thread(intelligence.insider_activity, cfg, ticker)
        await _edit_or_send(update, msg, fmt.format_insider(data))
    except Exception as e:
        log_error(cfg, "insider", e)
        await _edit_or_send(update, msg, f"❌ Gagal insider: {e}")


async def cmd_kalender(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    days = 7
    if context.args and context.args[0].isdigit():
        days = int(context.args[0])
    msg = await update.message.reply_text("📅 Cek kalender ekonomi...")
    try:
        data = await asyncio.to_thread(intelligence.economic_calendar, cfg, days)
        await _edit_or_send(update, msg, fmt.format_calendar(data))
    except Exception as e:
        log_error(cfg, "kalender", e)
        await _edit_or_send(update, msg, f"❌ Gagal kalender: {e}")


async def cmd_morning(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    msg = await update.message.reply_text("🌅 Menyusun morning call dari data lokal...")
    try:
        data = await asyncio.to_thread(intelligence.morning_advice, cfg)
        await _edit_or_send(update, msg, data.get("text") or "Tidak ada data.")
    except Exception as e:
        log_error(cfg, "morning_cmd", e)
        await _edit_or_send(update, msg, f"❌ Gagal morning call: {e}")


async def cmd_portfolio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    args = context.args or []
    sub = args[0].lower() if args else "lihat"

    if sub in ("tambah", "beli") and len(args) >= 4:
        try:
            ticker = args[1].upper()
            price = float(args[2])
            qty = int(args[3])
            buy_date = args[4] if len(args) > 4 else None
            pos_id = await asyncio.to_thread(portfolio.add_buy, cfg, ticker, price, qty, buy_date)
            await update.message.reply_text(f"✅ Posisi #{pos_id}: {ticker} {qty} @ Rp {price:,.0f}")
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal tambah posisi: {e}")
        return

    if sub in ("jual", "close") and len(args) >= 3:
        try:
            pos_id = int(args[1])
            price = float(args[2])
            sell_date = args[3] if len(args) > 3 else None
            res = await asyncio.to_thread(portfolio.close_sell, cfg, pos_id, price, sell_date)
            if not res:
                await update.message.reply_text(f"❌ Posisi #{pos_id} tidak ditemukan.")
            elif res.get("error"):
                await update.message.reply_text(f"❌ {res['error']}")
            else:
                await update.message.reply_text(
                    f"✅ Posisi #{pos_id} ditutup: P/L Rp {res['profit']:+,.0f} ({res['profit_pct']:+.1f}%)"
                )
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal jual posisi: {e}")
        return

    if sub not in ("lihat", "refresh"):
        await update.message.reply_text(
            "💰 *Portfolio Tracker*\n\n"
            "`/portfolio` — Ringkasan (harga lokal)\n"
            "`/portfolio refresh` — Refresh harga dulu\n"
            "`/portfolio tambah <ticker> <harga> <qty> [tanggal]`\n"
            "`/portfolio jual <id> <harga> [tanggal]`"
        )
        return

    msg = await update.message.reply_text("💰 Menghitung portfolio...")
    try:
        summary = await asyncio.to_thread(intelligence.portfolio_tracker, cfg, sub == "refresh")
        await _edit_or_send(update, msg, fmt.format_portfolio(summary))
    except Exception as e:
        log_error(cfg, "portfolio", e)
        await _edit_or_send(update, msg, f"❌ Gagal portfolio: {e}")
