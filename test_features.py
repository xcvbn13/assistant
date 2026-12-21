"""Self-check fitur utama tanpa jaringan/Telegram."""

import datetime
import json
import math
import tempfile
from pathlib import Path

from assistant import db
from assistant.finance import intelligence as fin
from assistant.finance import tickers as ticker_store
from assistant.finance import nightly as ns
from assistant.finance import portfolio
from assistant.mcp import server as mcp_server
from assistant.ops import security as sr
from assistant.ops import server as server_ops


def make_config(tmp: Path) -> dict:
    return {
        "paths": {"logs_dir": str(tmp / "logs")},
        "assistant": {"timezone": "Asia/Jakarta"},
        "stock": {
            "db_path": str(tmp / "stock.db"),
            "nightly": {"enabled": True, "start": "23:00", "end": "04:00",
                        "ai_clean": False, "batch_size": 1},
        },
        "security": {"days": 7},
        "server": {"ssl_domains": [], "monitor_services": [], "uptime_urls": []},
        "llm": {"model": "test", "timeout_seconds": 10},
    }


def seed(cfg: dict):
    db.init_db(cfg)
    conn = db.get_connection(cfg)
    start = datetime.date(2026, 1, 1)
    for i in range(120):
        day = (start + datetime.timedelta(days=i)).isoformat()
        price = 1000 + i * 5 + 30 * math.sin(i / 7)
        db.insert_price(conn, "TEST", day, price - 5, price + 10, price - 10, price, 100000 + i * 100)
    db.upsert_company(conn, "TEST", name="Test Corp", sector="Banking",
                      pe_ratio=10, pb_ratio=1.2, eps=100, dividend_yield=2.5)
    db.upsert_fundamental(conn, "TEST", "2025-Q4", report_date="2025-12-31",
                          period_type="quarterly", revenue=1000, net_income=120,
                          total_debt=200, total_assets=1000)
    db.upsert_earning(conn, "TEST", "2025-12-31", report_date="2025-12-31",
                      eps_actual=20, eps_estimate=18, surprise_pct=11)
    db.insert_insider(conn, "TEST", "2026-01-02", "Budi", "Director", "BUY", 1000, 1000000, "test")
    db.upsert_calendar_event(conn, "k1", datetime.date.today().isoformat(), "10:00",
                             "US", "CPI", "High", "", "3.0", "2.9", "test")
    db.insert_news(conn, "Test", "TEST", "Laba TEST naik", "https://x/1", "2026", "laba tumbuh", None)
    db.insert_raw_scrape(conn, "Test", "news", "TEST", "Laba TEST naik", "https://x/1", "laba tumbuh")
    db.add_position(conn, "TEST", "2026-01-02", 900, 10)
    db.add_watchlist(conn, "TEST", 2000, 500)
    conn.commit()
    conn.close()


def main():
    with tempfile.TemporaryDirectory(dir="/tmp/opencode") as td:
        tmp = Path(td)
        cfg = make_config(tmp)
        seed(cfg)

        assert fin.technical_analysis(cfg, "TEST")["score"]["verdict"]
        assert fin.fundamental_analysis(cfg, "TEST")["rating"] == "ATTRACTIVE"
        assert fin.scan_stocks(cfg)
        assert fin.news_sentiment(cfg, "TEST")["overall"] == "POSITIVE"
        assert fin.earnings_monitor(cfg)["earnings"]
        assert fin.insider_activity(cfg)["transactions"]
        assert fin.economic_calendar(cfg, 7)["events"]
        research = fin.investment_research(cfg, "TEST", use_ai=False)
        assert "Investment Thesis" in research["analysis"]
        assert fin.morning_advice(cfg, use_ai=False)["ok"]

        summary = fin.portfolio_tracker(cfg)
        assert summary["equity"] > summary["total_invested"]
        assert fin.watchlist_status(cfg)["prices"]["TEST"]

        cleaned = ns.clean_raw_batch(cfg, limit=5)
        assert cleaned["cleaned"] == 1
        assert ns.in_window(datetime.datetime(2026, 1, 1, 23, 30), "23:00", "04:00")
        assert not ns.in_window(datetime.datetime(2026, 1, 1, 12, 0), "23:00", "04:00")

        health = server_ops.server_health()
        assert health["hostname"] and health["memory"]
        logfile = tmp / "app.log"
        logfile.write_text("ERROR boom 123\nWARNING slow\nINFO ok\n")
        logs = server_ops.log_analyzer(file=str(logfile))
        assert logs["counts"]["error"] == 1 and logs["counts"]["warning"] == 1
        assert "uptime_seconds" in server_ops.uptime_monitor(cfg)

        fake_lines = [
            "Dec 13 01:02:03 h sshd[1]: Failed password for root from 1.2.3.4 port 22 ssh2\n",
            "Dec 13 01:02:04 h sshd[1]: Failed password for invalid user admin from 1.2.3.4 port 22 ssh2\n",
            "Dec 13 01:02:05 h sshd[1]: Invalid user test from 5.6.7.8 port 22\n",
            "Dec 14 01:02:06 h sshd[1]: Accepted publickey for owner from 9.9.9.9 port 22 ssh2: ED25519 SHA256:abc\n",
            "Dec 14 01:03:06 h sshd[1]: Accepted password for owner from 9.9.9.8 port 22 ssh2\n",
        ]
        orig_lines, orig_btmp = sr._iter_log_lines, sr._count_btmp
        sr._iter_log_lines = lambda days, now, warnings: iter(fake_lines)
        sr._count_btmp = lambda warnings: (1000, [("btmp", 400), ("btmp.1", 600)])
        try:
            report = sr.parse_security(days=7, now=datetime.datetime(2026, 12, 21))
            assert report["ssh_attempts"] == 3
            assert report["failed_password"] == 2
            assert report["unique_attacker_ips"] == 2
            assert report["success_publickey"] == 1 and report["success_password"] == 1
            assert report["btmp_total"] == 1000
            assert sr.render_table_png(report)[:8] == b"\x89PNG\r\n\x1a\n"
        finally:
            sr._iter_log_lines, sr._count_btmp = orig_lines, orig_btmp

        # MCP stdio handler
        resp = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert resp["result"]["serverInfo"]["name"] == "assistant-tools"
        tools = mcp_server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {t["name"] for t in tools["result"]["tools"]}
        assert {"stock_scanner", "financial", "investment_research", "server_health",
                "docker_manager", "log_analyzer", "service_monitor", "ssl_monitor",
                "uptime_monitor", "security_report"} - {"financial"} <= names
        call = mcp_server.handle_request({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "server_health", "arguments": {}},
        })
        assert not call["result"]["isError"]
        assert "hostname" in call["result"]["content"][0]["text"]

        # Registry emiten: seed dari daftar awal, tambah/hapus manual
        seeded = ticker_store.seed_default_tickers(cfg)
        assert seeded > 100
        assert "BBCA" in ticker_store.list_tickers(cfg)
        ticker_store.add_ticker(cfg, "ZZZZ", name="Test Baru")
        assert "ZZZZ" in ticker_store.list_tickers(cfg)
        assert ticker_store.add_ticker(cfg, "zzzz.jk")["ticker"] == "ZZZZ"
        try:
            ticker_store.add_ticker(cfg, "INVALID")
            assert False, "ticker invalid harus ditolak"
        except ValueError:
            pass
        assert ticker_store.remove_ticker(cfg, "ZZZZ")
        assert "ZZZZ" not in ticker_store.list_tickers(cfg)

        # OpenCode error JSON di stdout harus terbaca, bukan "Unknown"
        from assistant.ai import build_model, extract_error, parse_events
        assert extract_error('{"type":"error","error":{"message":"Model unavailable: x"}}', '') == 'Model unavailable: x'
        assert parse_events('{"type":"text","part":{"type":"text","text":"Halo."}}\n') == 'Halo.'
        assert build_model("my-9router/tier-desil-5", "high") == "my-9router/tier-desil-5#high"
        assert build_model("my-9router/tier-desil-5", "default") == "my-9router/tier-desil-5"

        # Filter owner harus bisa dikombinasikan dengan filter built-in PTB.
        try:
            from telegram.ext import filters
            from assistant.bot.helpers import OwnerFilter
            combined = filters.TEXT & OwnerFilter(1) & ~filters.COMMAND
            assert combined is not None
        except ImportError:
            pass  # host dev tanpa dependency telegram; diuji di image Docker

    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
