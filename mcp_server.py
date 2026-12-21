#!/usr/bin/env python3
"""MCP server (stdio JSON-RPC) untuk tools finansial + operasional server.

Didaftarkan di opencode.json sebagai `assistant-tools`. Tanpa dependency eksternal.
"""

import json
import logging
import sys
from typing import Any

logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
logger = logging.getLogger("mcp_server")

_CONFIG = None


def _config() -> dict:
    global _CONFIG
    if _CONFIG is None:
        from config_loader import load_config
        _CONFIG = load_config()
    return _CONFIG


def _tool(name: str, description: str, properties: dict | None = None,
          required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
        },
    }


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


def _dispatch(name: str, args: dict) -> str:
    cfg = _config()
    if name == "stock_scanner":
        import financial_agent as fa
        rows = fa.scan_stocks(
            cfg, min_signals=int(args.get("min_signals", 2)),
            max_pe=args.get("max_pe"), sector=args.get("sector"),
            top_n=int(args.get("top_n", 15)),
        )
        return _json(_compact_scan(rows))

    if name == "technical_analyzer":
        import financial_agent as fa
        data = fa.technical_analysis(cfg, args["ticker"])
        return _json(data)

    if name == "fundamental_analyzer":
        import financial_agent as fa
        data = fa.fundamental_analysis(cfg, args["ticker"])
        data["fundamentals"] = data.get("fundamentals", [])[:4]
        return _json(data)

    if name == "earnings_monitor":
        import financial_agent as fa
        return _json(fa.earnings_monitor(cfg, args.get("ticker")))

    if name == "news_sentiment":
        import financial_agent as fa
        data = fa.news_sentiment(cfg, args.get("ticker"), limit=int(args.get("limit", 50)))
        data["items"] = [
            {"title": i.get("title"), "source": i.get("source"), "sentiment": i.get("sentiment"),
             "sentiment_score": i.get("sentiment_score"), "url": i.get("url")}
            for i in data.get("items", [])[:8]
        ]
        return _json(data)

    if name == "insider_activity":
        import financial_agent as fa
        return _json(fa.insider_activity(cfg, args.get("ticker")))

    if name == "portfolio_tracker":
        import financial_agent as fa
        return _json(fa.portfolio_tracker(cfg, refresh=bool(args.get("refresh", False))))

    if name == "watchlist_alerts":
        import financial_agent as fa
        return _json(fa.watchlist_alerts(cfg, refresh=bool(args.get("refresh", False))))

    if name == "watchlist_status":
        import financial_agent as fa
        return _json(fa.watchlist_status(cfg, refresh=bool(args.get("refresh", False))))

    if name == "economic_calendar":
        import financial_agent as fa
        data = fa.economic_calendar(cfg, days=int(args.get("days", 7)))
        data["events"] = data.get("events", [])[:25]
        return _json(data)

    if name == "investment_research":
        import financial_agent as fa
        data = fa.investment_research(cfg, args["ticker"], use_ai=bool(args.get("use_ai", True)))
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

    if name == "morning_advice":
        import financial_agent as fa
        data = fa.morning_advice(cfg, use_ai=bool(args.get("use_ai", True)))
        if data.get("results"):
            data["results"] = _compact_scan(data["results"])
        return _json(data)

    if name == "refresh_market_data":
        import financial_agent as fa
        import stock_db as db
        ticker = args.get("ticker")
        if ticker:
            return _json(fa.refresh_ticker(cfg, ticker, with_news=bool(args.get("with_news", True))))
        db.init_db(cfg)
        conn = db.get_connection(cfg)
        try:
            tickers = sorted(set(db.get_all_tickers(conn)) | {w["ticker"] for w in db.get_watchlist(conn)})
        finally:
            conn.close()
        return _json(fa.refresh_tickers(cfg, tickers[:50], with_news=True))

    # ── Server ops ──
    if name == "server_health":
        import server_ops
        return _json(server_ops.server_health())

    if name == "docker_manager":
        import server_ops
        action = str(args.get("action", "list")).lower()
        if action in ("start", "stop", "restart") and not bool(args.get("confirm", False)):
            return _json({"ok": False, "error": f"action {action} butuh confirm=true"})
        return _json(server_ops.docker_manager(
            action=action, container=args.get("container"), lines=int(args.get("lines", 50)),
        ))

    if name == "log_analyzer":
        import server_ops
        return _json(server_ops.log_analyzer(
            unit=args.get("unit"), lines=int(args.get("lines", 100)),
            since=args.get("since", "1h"), keyword=args.get("keyword"), file=args.get("file"),
        ))

    if name == "service_monitor":
        import server_ops
        return _json(server_ops.service_monitor(
            name=args.get("name"), list_all=bool(args.get("list_all", False)), config=cfg,
        ))

    if name == "service_action":
        import server_ops
        if not bool(args.get("confirm", False)):
            return _json({"ok": False, "error": "service_action butuh confirm=true"})
        return _json(server_ops.service_action(args["name"], args["action"]))

    if name == "ssl_monitor":
        import server_ops
        domains = args.get("domains")
        if isinstance(domains, str):
            domains = [d.strip() for d in domains.split(",") if d.strip()]
        return _json(server_ops.ssl_monitor(cfg, domains=domains))

    if name == "uptime_monitor":
        import server_ops
        return _json(server_ops.uptime_monitor(cfg))

    if name == "security_report":
        import security_report as sr
        report = sr.build_report(cfg, days=args.get("days"))
        return sr.format_text(report)

    raise ValueError(f"tool tidak dikenal: {name}")


TOOLS = [
    _tool("stock_scanner", "Screening saham IDX dari data lokal (teknikal + filter fundamental opsional).",
          {"min_signals": {"type": "integer", "default": 2},
           "max_pe": {"type": "number"}, "sector": {"type": "string"},
           "top_n": {"type": "integer", "default": 15}}),
    _tool("technical_analyzer", "Analisis teknikal (RSI, MACD, MA, volume, sinyal) dari data harga lokal.",
          {"ticker": {"type": "string"}}, ["ticker"]),
    _tool("fundamental_analyzer", "Analisis fundamental emiten dari data hasil scraping malam.",
          {"ticker": {"type": "string"}}, ["ticker"]),
    _tool("earnings_monitor", "Pantau laporan keuangan/earnings tersimpan (opsional per ticker).",
          {"ticker": {"type": "string"}}),
    _tool("news_sentiment", "Agregat sentimen berita lokal (opsional per ticker).",
          {"ticker": {"type": "string"}, "limit": {"type": "integer", "default": 50}}),
    _tool("insider_activity", "Riwayat transaksi insider jika tersedia.", {"ticker": {"type": "string"}}),
    _tool("portfolio_tracker", "Ringkasan portofolio dan P/L memakai harga lokal.",
          {"refresh": {"type": "boolean", "default": False}}),
    _tool("watchlist_alerts", "Cek alert watchlist; refresh=true ambil harga terbaru dulu.",
          {"refresh": {"type": "boolean", "default": False}}),
    _tool("watchlist_status", "Daftar watchlist + harga lokal.",
          {"refresh": {"type": "boolean", "default": False}}),
    _tool("economic_calendar", "Jadwal rilis data ekonomi tersimpan.",
          {"days": {"type": "integer", "default": 7}}),
    _tool("investment_research", "Buat investment thesis dari data lokal (teknikal, fundamental, sentimen, earnings, insider).",
          {"ticker": {"type": "string"}, "use_ai": {"type": "boolean", "default": True}}, ["ticker"]),
    _tool("morning_advice", "Saran pagi teknikal + sentimen dari data lokal.",
          {"use_ai": {"type": "boolean", "default": True}}),
    _tool("refresh_market_data", "Ambil data publik terbaru on-demand (harga, profil, berita).",
          {"ticker": {"type": "string"}, "with_news": {"type": "boolean", "default": True}}),
    _tool("server_health", "Kesehatan server: CPU, RAM, disk, swap, suhu, uptime."),
    _tool("docker_manager", "Kelola Docker container: list/start/stop/restart/logs/inspect. start/stop/restart butuh confirm.",
          {"action": {"type": "string", "enum": ["list", "start", "stop", "restart", "logs", "inspect"], "default": "list"},
           "container": {"type": "string"}, "lines": {"type": "integer", "default": 50},
           "confirm": {"type": "boolean", "default": False}}),
    _tool("log_analyzer", "Analisis log journalctl atau file /var/log: hitung error/warning + pola tersering.",
          {"unit": {"type": "string"}, "lines": {"type": "integer", "default": 100},
           "since": {"type": "string", "default": "1h"}, "keyword": {"type": "string"},
           "file": {"type": "string"}}),
    _tool("service_monitor", "Status service systemd (daftar terkonfigurasi atau list_all).",
          {"name": {"type": "string"}, "list_all": {"type": "boolean", "default": False}}),
    _tool("service_action", "Start/stop/restart/reload systemd service. Butuh confirm=true.",
          {"name": {"type": "string"}, "action": {"type": "string", "enum": ["start", "stop", "restart", "reload"]},
           "confirm": {"type": "boolean", "default": False}}, ["name", "action"]),
    _tool("ssl_monitor", "Cek masa berlaku sertifikat SSL/TLS domain (default dari SSL_DOMAINS).",
          {"domains": {"type": "string", "description": "comma-separated, opsional"}}),
    _tool("uptime_monitor", "Uptime host + cek HTTP URL di UPTIME_URLS."),
    _tool("security_report", "Laporan keamanan server: SSH attempts, failed password, IP unik, login sukses, btmp.",
          {"days": {"type": "integer", "default": 7}}),
]


def handle_request(req: dict) -> dict | None:
    if "id" not in req:
        return None  # notification
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}
    try:
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "assistant-tools", "version": "1.0.0"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            text = _dispatch(name, args)
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        else:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": f"method tidak dikenal: {method}"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:
        logger.exception("MCP error %s", method)
        if method == "tools/call":
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}}
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32603, "message": str(exc)}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
