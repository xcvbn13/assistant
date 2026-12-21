"""MCP tool registry: schema + handler per tool (no if-chain dispatch)."""

import json
from dataclasses import dataclass
from typing import Any, Callable

from assistant import db
from assistant.finance import intelligence, tickers as ticker_store
from assistant.ops import security, server


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _compact_scan(rows: list[dict]) -> list[dict]:
    return [
        {
            "ticker": r.get("ticker"), "close": r.get("close"),
            "change_pct": r.get("change_pct"), "verdict": r.get("verdict"),
            "buy_pct": r.get("buy_pct"),
            "signals": [s.get("type") for s in (r.get("signals") or [])[:4]],
            "sector": r.get("sector"), "pe_ratio": r.get("pe_ratio"),
        }
        for r in rows
    ]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict
    required: tuple[str, ...]
    handler: Callable[[dict, dict], str]

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
            },
        }


def _stock_scanner(cfg: dict, args: dict) -> str:
    rows = intelligence.scan_stocks(
        cfg, min_signals=int(args.get("min_signals", 2)),
        max_pe=args.get("max_pe"), sector=args.get("sector"),
        top_n=int(args.get("top_n", 15)),
    )
    return _json(_compact_scan(rows))


def _technical_analyzer(cfg: dict, args: dict) -> str:
    return _json(intelligence.technical_analysis(cfg, args["ticker"]))


def _fundamental_analyzer(cfg: dict, args: dict) -> str:
    data = intelligence.fundamental_analysis(cfg, args["ticker"])
    data["fundamentals"] = data.get("fundamentals", [])[:4]
    return _json(data)


def _earnings_monitor(cfg: dict, args: dict) -> str:
    return _json(intelligence.earnings_monitor(cfg, args.get("ticker")))


def _news_sentiment(cfg: dict, args: dict) -> str:
    data = intelligence.news_sentiment(cfg, args.get("ticker"), limit=int(args.get("limit", 50)))
    data["items"] = [
        {"title": i.get("title"), "source": i.get("source"), "sentiment": i.get("sentiment"),
         "sentiment_score": i.get("sentiment_score"), "url": i.get("url")}
        for i in data.get("items", [])[:8]
    ]
    return _json(data)


def _insider_activity(cfg: dict, args: dict) -> str:
    return _json(intelligence.insider_activity(cfg, args.get("ticker")))


def _portfolio_tracker(cfg: dict, args: dict) -> str:
    return _json(intelligence.portfolio_tracker(cfg, refresh=bool(args.get("refresh", False))))


def _watchlist_alerts(cfg: dict, args: dict) -> str:
    return _json(intelligence.watchlist_alerts(cfg, refresh=bool(args.get("refresh", False))))


def _watchlist_status(cfg: dict, args: dict) -> str:
    return _json(intelligence.watchlist_status(cfg, refresh=bool(args.get("refresh", False))))


def _economic_calendar(cfg: dict, args: dict) -> str:
    data = intelligence.economic_calendar(cfg, days=int(args.get("days", 7)))
    data["events"] = data.get("events", [])[:25]
    return _json(data)


def _investment_research(cfg: dict, args: dict) -> str:
    data = intelligence.investment_research(cfg, args["ticker"], use_ai=bool(args.get("use_ai", True)))
    tech = data.get("technical", {})
    fund = data.get("fundamental", {})
    return _json({
        "ticker": data["ticker"],
        "analysis": data["analysis"],
        "technical": {
            "verdict": (tech.get("score") or {}).get("verdict"),
            "indicators": tech.get("indicators"),
            "error": tech.get("error"),
        },
        "fundamental": {"score": fund.get("score"), "rating": fund.get("rating"),
                        "metrics": fund.get("metrics")},
        "sentiment": {k: data.get("sentiment", {}).get(k) for k in ("overall", "avg_score", "counts")},
        "earnings": data.get("earnings", [])[:3],
        "insider": data.get("insider", [])[:5],
    })


def _morning_advice(cfg: dict, args: dict) -> str:
    data = intelligence.morning_advice(cfg, use_ai=bool(args.get("use_ai", True)))
    if data.get("results"):
        data["results"] = _compact_scan(data["results"])
    return _json(data)


def _refresh_market_data(cfg: dict, args: dict) -> str:
    ticker = args.get("ticker")
    if ticker:
        return _json(intelligence.refresh_ticker(cfg, ticker, with_news=bool(args.get("with_news", True))))
    with db.session(cfg) as conn:
        tickers = sorted(set(db.get_all_tickers(conn)) | {w["ticker"] for w in db.get_watchlist(conn)})
    return _json(intelligence.refresh_tickers(cfg, tickers[:50], with_news=True))


def _list_idx_tickers(cfg: dict, args: dict) -> str:
    details = ticker_store.list_ticker_details(cfg, active_only=bool(args.get("active_only", True)))
    return _json({"count": len(details), "tickers": details})


def _add_idx_ticker(cfg: dict, args: dict) -> str:
    try:
        row = ticker_store.add_ticker(cfg, args["ticker"], name=args.get("name"))
        return _json({"ok": True, "ticker": row})
    except ValueError as exc:
        return _json({"ok": False, "error": str(exc)})


def _remove_idx_ticker(cfg: dict, args: dict) -> str:
    try:
        removed = ticker_store.remove_ticker(cfg, args["ticker"])
        return _json({"ok": removed, "ticker": args["ticker"].upper()})
    except ValueError as exc:
        return _json({"ok": False, "error": str(exc)})


def _server_health(cfg: dict, args: dict) -> str:
    return _json(server.server_health())


def _docker_manager(cfg: dict, args: dict) -> str:
    action = str(args.get("action", "list")).lower()
    if action in ("start", "stop", "restart") and not bool(args.get("confirm", False)):
        return _json({"ok": False, "error": f"action {action} butuh confirm=true"})
    return _json(server.docker_manager(
        action=action, container=args.get("container"), lines=int(args.get("lines", 50)),
    ))


def _log_analyzer(cfg: dict, args: dict) -> str:
    return _json(server.log_analyzer(
        unit=args.get("unit"), lines=int(args.get("lines", 100)),
        since=args.get("since", "1h"), keyword=args.get("keyword"), file=args.get("file"),
    ))


def _service_monitor(cfg: dict, args: dict) -> str:
    return _json(server.service_monitor(
        name=args.get("name"), list_all=bool(args.get("list_all", False)), config=cfg,
    ))


def _service_action(cfg: dict, args: dict) -> str:
    if not bool(args.get("confirm", False)):
        return _json({"ok": False, "error": "service_action butuh confirm=true"})
    return _json(server.service_action(args["name"], args["action"]))


def _ssl_monitor(cfg: dict, args: dict) -> str:
    domains = args.get("domains")
    if isinstance(domains, str):
        domains = [d.strip() for d in domains.split(",") if d.strip()]
    return _json(server.ssl_monitor(cfg, domains=domains))


def _uptime_monitor(cfg: dict, args: dict) -> str:
    return _json(server.uptime_monitor(cfg))


def _security_report(cfg: dict, args: dict) -> str:
    report = security.build_report(cfg, days=args.get("days"))
    return security.format_text(report)


def _prop(type_: str, **extra) -> dict:
    return {"type": type_, **extra}


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("stock_scanner", "Screening saham IDX dari data lokal (teknikal + filter fundamental opsional).",
             {"min_signals": _prop("integer", default=2), "max_pe": _prop("number"),
              "sector": _prop("string"), "top_n": _prop("integer", default=15)}, (), _stock_scanner),
    ToolSpec("technical_analyzer", "Analisis teknikal (RSI, MACD, MA, volume, sinyal) dari data harga lokal.",
             {"ticker": _prop("string")}, ("ticker",), _technical_analyzer),
    ToolSpec("fundamental_analyzer", "Analisis fundamental emiten dari data hasil scraping malam.",
             {"ticker": _prop("string")}, ("ticker",), _fundamental_analyzer),
    ToolSpec("earnings_monitor", "Pantau laporan keuangan/earnings tersimpan (opsional per ticker).",
             {"ticker": _prop("string")}, (), _earnings_monitor),
    ToolSpec("news_sentiment", "Agregat sentimen berita lokal (opsional per ticker).",
             {"ticker": _prop("string"), "limit": _prop("integer", default=50)}, (), _news_sentiment),
    ToolSpec("insider_activity", "Riwayat transaksi insider jika tersedia.",
             {"ticker": _prop("string")}, (), _insider_activity),
    ToolSpec("portfolio_tracker", "Ringkasan portofolio dan P/L memakai harga lokal.",
             {"refresh": _prop("boolean", default=False)}, (), _portfolio_tracker),
    ToolSpec("watchlist_alerts", "Cek alert watchlist; refresh=true ambil harga terbaru dulu.",
             {"refresh": _prop("boolean", default=False)}, (), _watchlist_alerts),
    ToolSpec("watchlist_status", "Daftar watchlist + harga lokal.",
             {"refresh": _prop("boolean", default=False)}, (), _watchlist_status),
    ToolSpec("economic_calendar", "Jadwal rilis data ekonomi tersimpan.",
             {"days": _prop("integer", default=7)}, (), _economic_calendar),
    ToolSpec("investment_research", "Buat investment thesis dari data lokal (teknikal, fundamental, sentimen, earnings, insider).",
             {"ticker": _prop("string"), "use_ai": _prop("boolean", default=True)}, ("ticker",), _investment_research),
    ToolSpec("morning_advice", "Saran pagi teknikal + sentimen dari data lokal.",
             {"use_ai": _prop("boolean", default=True)}, (), _morning_advice),
    ToolSpec("refresh_market_data", "Ambil data publik terbaru on-demand (harga, profil, berita).",
             {"ticker": _prop("string"), "with_news": _prop("boolean", default=True)}, (), _refresh_market_data),
    ToolSpec("server_health", "Kesehatan server: CPU, RAM, disk, swap, suhu, uptime.", {}, (), _server_health),
    ToolSpec("docker_manager", "Kelola Docker container: list/start/stop/restart/logs/inspect. start/stop/restart butuh confirm.",
             {"action": _prop("string", enum=["list", "start", "stop", "restart", "logs", "inspect"], default="list"),
              "container": _prop("string"), "lines": _prop("integer", default=50),
              "confirm": _prop("boolean", default=False)}, (), _docker_manager),
    ToolSpec("log_analyzer", "Analisis log journalctl atau file /var/log: hitung error/warning + pola tersering.",
             {"unit": _prop("string"), "lines": _prop("integer", default=100),
              "since": _prop("string", default="1h"), "keyword": _prop("string"),
              "file": _prop("string")}, (), _log_analyzer),
    ToolSpec("service_monitor", "Status service systemd (daftar terkonfigurasi atau list_all).",
             {"name": _prop("string"), "list_all": _prop("boolean", default=False)}, (), _service_monitor),
    ToolSpec("service_action", "Start/stop/restart/reload systemd service. Butuh confirm=true.",
             {"name": _prop("string"), "action": _prop("string", enum=["start", "stop", "restart", "reload"]),
              "confirm": _prop("boolean", default=False)}, ("name", "action"), _service_action),
    ToolSpec("ssl_monitor", "Cek masa berlaku sertifikat SSL/TLS domain (default dari SSL_DOMAINS).",
             {"domains": _prop("string", description="comma-separated, opsional")}, (), _ssl_monitor),
    ToolSpec("uptime_monitor", "Uptime host + cek HTTP URL di UPTIME_URLS.", {}, (), _uptime_monitor),
    ToolSpec("security_report", "Laporan keamanan server: SSH attempts, failed password, IP unik, login sukses, btmp.",
             {"days": _prop("integer", default=7)}, (), _security_report),
    ToolSpec("list_idx_tickers", "Daftar emiten IDX di registry database.",
             {"active_only": _prop("boolean", default=True)}, (), _list_idx_tickers),
    ToolSpec("add_idx_ticker", "Tambah emiten IDX baru ke registry database (dipakai nightly scraper).",
             {"ticker": _prop("string"), "name": _prop("string")}, ("ticker",), _add_idx_ticker),
    ToolSpec("remove_idx_ticker", "Hapus emiten IDX dari registry database.",
             {"ticker": _prop("string")}, ("ticker",), _remove_idx_ticker),
)

_REGISTRY: dict[str, ToolSpec] = {tool.name: tool for tool in TOOLS}


def list_tools() -> list[dict]:
    return [tool.schema() for tool in TOOLS]


def call_tool(name: str, args: dict, config: dict) -> str:
    spec = _REGISTRY.get(name)
    if spec is None:
        raise ValueError(f"tool tidak dikenal: {name}")
    return spec.handler(config, args or {})
