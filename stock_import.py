#!/usr/bin/env python3
"""Import history transaksi dari CSV broker — presisi broker (Net Amount + fee)."""

import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import stock_db as db

MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mei": 5, "jun": 6,
    "jul": 7, "agu": 8, "agt": 8, "sep": 9, "okt": 10, "nov": 11, "des": 12,
}


def parse_date(raw: str):
    raw = raw.strip()
    en_months = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
                 "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
    for pat, handler in [
        (re.compile(r"^(\d{1,2})-(\w{3})-(\d{2})$"),
         lambda d, m, y: f"{2000+int(y)}-{en_months[m.lower()]:02d}-{int(d):02d}"),
        (re.compile(r"^(\d{1,2})\s+(\w+)\s+(\d{4})$"),
         lambda d, m, y: f"{int(y)}-{MONTH_MAP[m.lower()[:3]]:02d}-{int(d):02d}"),
        (re.compile(r"^(\d{1,2})-(\w+)-(\d{4})$"),
         lambda d, m, y: f"{int(y)}-{en_months[m.lower()]:02d}-{int(d):02d}"),
    ]:
        m = pat.match(raw)
        if m:
            try:
                return handler(*m.groups())
            except (KeyError, ValueError):
                return None
    return None


def parse_num(raw: str) -> float:
    if not raw or raw.strip() in ("-", ""):
        return 0.0
    s = raw.strip().replace(",", "").replace("%", "")
    return float(s)


def normalize_ticker(raw: str) -> str:
    return re.sub(r"[-_].*$", "", raw.strip().upper())


def import_csv(csv_path: str, config: dict) -> dict:
    buys_sells = []
    dividends = []
    deposits = []
    withdraws = []
    fees_other = []

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        next(reader)
        for row in reader:
            if not row or not row[0].strip():
                continue
            item = row[0].strip().upper()

            date_str = parse_date(row[6].strip())
            if not date_str:
                continue

            if item.startswith("DEPOSIT"):
                net = parse_num(row[5])
                if net > 0:
                    deposits.append({"date": date_str, "amount": net})
                continue

            if item.startswith("WITHDRAW"):
                net = parse_num(row[5])
                if net > 0:
                    withdraws.append({"date": date_str, "amount": net})
                continue

            if item.startswith("DIVIDEND "):
                rest = item[len("DIVIDEND "):]
                ticker = normalize_ticker(rest)
                qty = int(parse_num(row[1]))
                div_per_share = parse_num(row[2])
                amount = parse_num(row[3])
                dividends.append({
                    "ticker": ticker, "date": date_str, "qty": qty,
                    "div_per_share": div_per_share, "amount": amount,
                })
                continue

            for prefix in ("BUY", "SELL", "IPO", "REFUND"):
                if item.startswith(prefix + " "):
                    trade_type = prefix
                    ticker = normalize_ticker(item[len(prefix) + 1:])
                    qty = int(parse_num(row[1]))
                    price = parse_num(row[2])
                    amount = parse_num(row[3])
                    fee = parse_num(row[4])
                    net = parse_num(row[5])

                    if qty <= 0:
                        break

                    buys_sells.append({
                        "type": trade_type, "ticker": ticker, "date": date_str,
                        "qty": qty, "price": price, "amount": amount,
                        "fee": fee, "net": net,
                    })
                    break
            else:
                if item in ("BEA METERAI", "DATA FEE", "BEA METERAI,"):
                    amt_done = parse_num(row[3])
                    net_amt = parse_num(row[5])
                    actual = net_amt if net_amt > 0 else amt_done
                    fees_other.append({"date": date_str, "type": item, "amount": actual})

    buy_priority = {"BUY": 0, "IPO": 1, "REFUND": 0, "SELL": 2}
    buys_sells.sort(key=lambda t: (t["date"], buy_priority.get(t["type"], 9)))

    total_deposit = sum(d["amount"] for d in deposits)
    total_withdraw = sum(w["amount"] for w in withdraws)
    total_other_fee = sum(f["amount"] for f in fees_other)
    total_dividend = sum(d["amount"] for d in dividends)

    print(f"BUY/SELL/IPO: {len(buys_sells)} | DIV: {len(dividends)} | DEPO: {len(deposits)} | WD: {len(withdraws)} | FEE: {len(fees_other)}")

    pending = defaultdict(list)
    portfolio = []
    realized_gain = 0.0
    realized_loss = 0.0

    for t in buys_sells:
        tk = t["ticker"]
        if t["type"] in ("BUY", "IPO", "REFUND"):
            pending[tk].append({
                "qty": t["qty"], "price": t["price"],
                "net_per_lot": t["net"] / t["qty"] if t["net"] else t["amount"] / t["qty"],
                "date": t["date"], "type": t["type"],
            })
        elif t["type"] == "SELL":
            remaining = t["qty"]
            sell_net_per_lot = t["net"] / t["qty"] if t["net"] else t["amount"] / t["qty"]
            while remaining > 0 and pending[tk]:
                buy = pending[tk][0]
                match_qty = min(buy["qty"], remaining)
                pl = (sell_net_per_lot - buy["net_per_lot"]) * match_qty
                if pl >= 0:
                    realized_gain += pl
                else:
                    realized_loss += pl
                portfolio.append({
                    "ticker": tk, "buy_date": buy["date"], "buy_price": buy["price"],
                    "qty": match_qty, "sell_date": t["date"], "sell_price": t["price"],
                    "notes": f"CSV:{buy['type']}->SELL",
                })
                buy["qty"] -= match_qty
                remaining -= match_qty
                if buy["qty"] <= 0:
                    pending[tk].pop(0)

    for tk, buys in pending.items():
        for buy in buys:
            if buy["qty"] > 0:
                portfolio.append({
                    "ticker": tk, "buy_date": buy["date"], "buy_price": buy["price"],
                    "qty": buy["qty"], "sell_date": None, "sell_price": None,
                    "notes": f"CSV:{buy['type']} (open)",
                })

    conn = db.get_connection(config)
    conn.execute("DELETE FROM portfolio WHERE notes LIKE '%CSV%'")

    open_n = 0
    closed_n = 0
    for e in portfolio:
        pid = db.add_position(conn, e["ticker"], e["buy_date"],
                              e["buy_price"], e["qty"], e["notes"])
        if e["sell_date"]:
            db.close_position(conn, pid, e["sell_date"], e["sell_price"])
            closed_n += 1
        else:
            open_n += 1

    for d in dividends:
        conn.execute(
            """INSERT INTO portfolio (ticker, buy_date, buy_price, qty, sell_date, sell_price, notes)
               VALUES (?, ?, 0, ?, ?, ?, ?)""",
            (d["ticker"], d["date"], d["qty"], d["date"],
             d["div_per_share"], f"CSV:DIV Rp {d['amount']:,.0f}"),
        )

    conn.commit()
    conn.close()

    realized_loss += total_other_fee

    print(f"\nImport selesai:")
    print(f"  Open       : {open_n} posisi")
    print(f"  Closed     : {closed_n} posisi")
    print(f"  Dividends  : Rp {total_dividend:,.0f}")
    print(f"  Gain       : Rp {realized_gain:,.0f}")
    print(f"  Loss       : Rp {realized_loss:,.0f}")
    print(f"  Net Trading: Rp {realized_gain + realized_loss:,.0f}")
    print(f"  Net+Div    : Rp {realized_gain + realized_loss + total_dividend:,.0f}")
    print(f"  Deposits   : Rp {total_deposit:,.0f}")
    return {
        "deposits": total_deposit,
        "withdraws": total_withdraw,
        "gain": realized_gain,
        "loss": realized_loss,
        "dividend": total_dividend,
        "other_fee": total_other_fee,
    }


if __name__ == "__main__":
    csv_path = sys.argv[1] if len(sys.argv) > 1 else "~/history-transaksi.csv"
    csv_path = str(Path(csv_path).expanduser())
    if not Path(csv_path).exists():
        print(f"File tidak ditemukan: {csv_path}")
        sys.exit(1)
    config = {"stock": {"db_path": "/mnt/koleksi-si-laki-laki/stock-data/stock.db"}}
    db.init_db(config)
    import_csv(csv_path, config)
