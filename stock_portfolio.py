"""Manajemen portofolio saham: buy, sell, tracking, P&L, alert."""

import logging
from datetime import datetime, timezone
from typing import Optional

import stock_db as db
import stock_feeder as feeder

logger = logging.getLogger(__name__)


def add_buy(config: dict, ticker: str, buy_price: float, qty: int,
            buy_date: Optional[str] = None, notes: Optional[str] = None) -> int:
    if not buy_date:
        buy_date = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    conn = db.get_connection(config)
    try:
        pos_id = db.add_position(conn, ticker, buy_date, buy_price, qty, notes)
        conn.commit()
        return pos_id
    finally:
        conn.close()


def close_sell(config: dict, position_id: int, sell_price: float,
               sell_date: Optional[str] = None) -> Optional[dict]:
    if not sell_date:
        sell_date = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    conn = db.get_connection(config)
    try:
        pos = db.get_position(conn, position_id)
        if not pos:
            return None
        if pos["sell_date"]:
            return {"error": "Posisi sudah ditutup", "position": pos}
        db.close_position(conn, position_id, sell_date, sell_price)
        conn.commit()
        pos = db.get_position(conn, position_id)
        return _compute_pnl(pos)
    finally:
        conn.close()


def _compute_pnl(pos: dict) -> dict:
    buy_total = pos["buy_price"] * pos["qty"]
    result = dict(pos)
    if pos["sell_price"] and pos["sell_date"]:
        sell_total = pos["sell_price"] * pos["qty"]
        profit = sell_total - buy_total
        pct = ((pos["sell_price"] / pos["buy_price"]) - 1) * 100
        result.update({
            "buy_total": buy_total,
            "sell_total": sell_total,
            "profit": profit,
            "profit_pct": pct,
        })
    else:
        result.update({"buy_total": buy_total})
    return result


def get_portfolio_summary(config: dict) -> dict:
    conn = db.get_connection(config)
    try:
        positions = db.get_portfolio(conn)
        open_positions = [p for p in positions if not p["sell_date"]]
        closed_positions = [p for p in positions if p["sell_date"] and p["buy_price"] > 0]
        dividend_positions = [p for p in positions if p["sell_date"] and p["buy_price"] == 0]

        total_invested = 0.0
        total_current = 0.0

        aggregated = {}
        for p in open_positions:
            tk = p["ticker"]
            if tk not in aggregated:
                aggregated[tk] = {"qty": 0, "total_cost": 0.0, "ticker": tk}
            aggregated[tk]["qty"] += p["qty"]
            aggregated[tk]["total_cost"] += p["buy_price"] * p["qty"]

        open_agg = []
        for tk, agg in sorted(aggregated.items()):
            latest = db.get_latest_price(conn, tk)
            current_price = latest["close"] if latest else None
            price_date = latest["trade_date"] if latest else None
            avg_price = agg["total_cost"] / agg["qty"]
            buy_total = agg["total_cost"]
            cur_total = (current_price * agg["qty"]) if current_price else buy_total
            total_invested += buy_total
            total_current += cur_total
            pnl = cur_total - buy_total
            pnl_pct = ((current_price / avg_price) - 1) * 100 if current_price else None
            open_agg.append({
                "ticker": tk,
                "qty": agg["qty"],
                "avg_price": avg_price,
                "buy_total": buy_total,
                "current_price": current_price if current_price is not None else avg_price,
                "price_date": price_date,
                "current_total": cur_total,
                "pnl": pnl,
                "pnl_pct": pnl_pct,
            })

        trading_gain = 0.0
        trading_loss = 0.0
        for p in closed_positions:
            pl = (p["sell_price"] - p["buy_price"]) * p["qty"]
            if pl >= 0:
                trading_gain += pl
            else:
                trading_loss += pl

        dividend_income = sum(p["sell_price"] * p["qty"] for p in dividend_positions)
        realized_net = trading_gain + trading_loss + dividend_income

        return {
            "open_count": len(open_positions),
            "closed_count": len(closed_positions),
            "total_invested": total_invested,
            "equity": total_current,
            "unrealized_pnl": total_current - total_invested,
            "unrealized_pnl_pct": ((total_current / total_invested) - 1) * 100 if total_invested > 0 else 0,
            "trading_gain": trading_gain,
            "trading_loss": trading_loss,
            "trading_net": trading_gain + trading_loss,
            "dividend_income": dividend_income,
            "realized_net": realized_net,
            "open_positions": sorted(open_agg, key=lambda x: x["pnl"], reverse=True),
        }
    finally:
        conn.close()


def check_alerts(config: dict) -> list[dict]:
    conn = db.get_connection(config)
    try:
        watchlist = db.get_watchlist(conn)
        alerts = []
        for w in watchlist:
            latest = db.get_latest_price(conn, w["ticker"])
            price = latest["close"] if latest else None
            if not price:
                continue
            if w["alert_high"] and price >= w["alert_high"]:
                alerts.append({
                    "ticker": w["ticker"],
                    "current_price": price,
                    "alert_type": "HIGH",
                    "alert_price": w["alert_high"],
                    "notes": w.get("notes"),
                })
            if w["alert_low"] and price <= w["alert_low"]:
                alerts.append({
                    "ticker": w["ticker"],
                    "current_price": price,
                    "alert_type": "LOW",
                    "alert_price": w["alert_low"],
                    "notes": w.get("notes"),
                })
        return alerts
    finally:
        conn.close()
