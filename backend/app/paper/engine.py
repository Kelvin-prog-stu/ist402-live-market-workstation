"""Simulated (paper) execution and accounting (Part 4.2, course prompts 9C and 9D).

One set of functions, used by the REST API (manual orders), the SMA crossover strategy (live) and the backtest
(in-memory copy of the same tables). Every function takes the SQLite connection to write with.

Simulation assumptions (also documented in README and the report):
- Long-only. Whole shares. Zero fees, zero spread, no slippage, no partial fills, unlimited liquidity.
- Market orders only. An accepted order stays ``pending`` until the next eligible observed price for its symbol that
  arrives after submission: an observation with a higher ``obs_id`` (later in ingestion order) than the last one
  known when the order was submitted, that is valid and not an exact repeat. It fills entirely at that price; the
  execution time is that observation's backend receipt time.
- Cash and shares are checked when the order is submitted (sell quantity against the position net of pending
  sells) and again when it fills (cash for a buy, shares for a sell); a failed recheck rejects the order.
- ``request_id`` is unique per account: retrying the same request returns the existing order, never a new one.
- Hold keeps an open position and wait stays in cash: neither creates an order.
- P&L uses the weighted average purchase cost per share. A sale realizes ``quantity x (fill price - average cost)``;
  remaining shares keep the average cost. Unrealized P&L = open shares x (valuation price - average cost). Total =
  cumulative realized + unrealized, per account and symbol. A fill row is valued at its own fill price; a
  valuation row uses a completed candle's close. With no usable price the valuation is "unavailable" (NULL).
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation

MAX_QUANTITY = 1_000_000
ZERO = Decimal(0)


class OrderError(ValueError):
    """Request that cannot be accepted as an order at all (bad side, quantity format, unknown account)."""


class OrderConflict(ValueError):
    """The request_id was already used for a different order."""


def D(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


def s(v: Decimal | None) -> str | None:
    return None if v is None else format(v.normalize() if v != 0 else ZERO, "f")


# ------------------------------------------------------------------------------------------------ transactions
class _Tx:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


# ------------------------------------------------------------------------------------------------ accounts
def create_account(conn: sqlite3.Connection, name: str, starting_cash, kind: str, now_us: int) -> int:
    """Create (or return the existing) account with this name."""
    cash = D(starting_cash)
    if cash < 0:
        raise OrderError("starting cash must not be negative")
    with _Tx(conn) as c:
        row = c.execute("SELECT account_id FROM paper_accounts WHERE name = ?", (name,)).fetchone()
        if row:
            return row[0]
        cur = c.execute("INSERT INTO paper_accounts (name, kind, starting_cash, cash, created_at_us) VALUES (?,?,?,?,?)",
                        (name, kind, s(cash), s(cash), now_us))
        return cur.lastrowid


def _position(conn, account_id: int, symbol: str) -> dict:
    r = conn.execute("SELECT shares, avg_cost, realized FROM paper_positions WHERE account_id = ? AND symbol = ?",
                     (account_id, symbol)).fetchone()
    if r is None:
        return {"shares": 0, "avg_cost": ZERO, "realized": ZERO}
    return {"shares": r[0], "avg_cost": D(r[1]), "realized": D(r[2])}


def _cash(conn, account_id: int) -> Decimal:
    r = conn.execute("SELECT cash FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
    if r is None:
        raise OrderError(f"paper account {account_id} not found")
    return D(r[0])


def _pending_sell(conn, account_id: int, symbol: str, shares: int) -> int:
    n = 0
    for qty, close_all in conn.execute("SELECT quantity, close_all FROM paper_orders WHERE account_id = ? AND symbol = ? "
                                       "AND side = 'sell' AND status = 'pending'", (account_id, symbol)):
        n += shares if close_all else qty
    return n


# ------------------------------------------------------------------------------------------------ orders
def order_row(conn, order_id: int) -> dict:
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT * FROM paper_orders WHERE order_id = ?", (order_id,)).fetchone()
    return dict(r)


def submit_order(conn: sqlite3.Connection, account_id: int, *, symbol: str, side: str, quantity, close_all: bool,
                 request_id: str, now_us: int, cursor: int, source: str = "manual",
                 note: str | None = None, on_created=None) -> tuple[dict, bool]:
    """Record an order (pending or rejected). Returns (order, created); created is False for a retried request.

    ``on_created(conn, order_id, status)`` runs inside the same transaction right after a new order row is written
    (Part 4.3: the AI bot records its execution row and decision ID atomically with the order).
    """
    symbol = symbol.upper()
    if side not in ("buy", "sell"):
        raise OrderError("side must be buy or sell")
    if close_all:
        if side != "sell":
            raise OrderError("close is a sell of the whole position")
        quantity = None
    else:
        if isinstance(quantity, bool) or quantity is None:
            raise OrderError("quantity must be a whole number of shares")
        try:
            q = Decimal(str(quantity))
        except InvalidOperation:
            raise OrderError("quantity must be a whole number of shares")
        if q != q.to_integral_value():
            raise OrderError("quantity must be a whole number of shares")
        quantity = int(q)
    if not request_id or len(request_id) > 120:
        raise OrderError("request_id is required (at most 120 characters)")
    with _Tx(conn) as c:
        _cash(c, account_id)  # account exists
        old = c.execute("SELECT order_id, symbol, side, quantity, close_all FROM paper_orders "
                        "WHERE account_id = ? AND request_id = ?", (account_id, request_id)).fetchone()
        if old is not None:
            if (old[1], old[2], old[3], bool(old[4])) != (symbol, side, quantity, bool(close_all)):
                raise OrderConflict(f"request_id {request_id!r} was already used for order {old[0]}")
            existing = old[0]
        else:
            existing = None
            reason = None
            pos = _position(c, account_id, symbol)
            if not close_all and not 1 <= quantity <= MAX_QUANTITY:
                reason = f"quantity must be between 1 and {MAX_QUANTITY} shares (got {quantity})"
            elif side == "sell":
                available = pos["shares"] - _pending_sell(c, account_id, symbol, pos["shares"])
                if close_all and available <= 0:
                    reason = "no position to close"
                elif not close_all and quantity > available:
                    reason = f"sell of {quantity} exceeds the {available} shares available"
            cur = c.execute(
                "INSERT INTO paper_orders (account_id, request_id, symbol, side, quantity, close_all, source, note, "
                "submitted_at_us, submitted_cursor, status, reject_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (account_id, request_id, symbol, side, quantity, int(bool(close_all)), source, note, now_us, cursor,
                 "rejected" if reason else "pending", reason))
            new_id = cur.lastrowid
            if on_created is not None:
                on_created(c, new_id, "rejected" if reason else "pending")
    oid = existing if existing is not None else new_id
    return order_row(conn, oid), existing is None


def eligible(obs) -> bool:
    """An observed price an order may fill at: valid, has a price, and is not an exact repeat."""
    return (obs.validity == "valid" and obs.price is not None and obs.classification != "exact_repeat"
            and obs.classification != "quarantined")


def fill_pending(conn: sqlite3.Connection, obs, account_ids: list[int] | None = None) -> list[dict]:
    """Fill every pending order for ``obs.symbol`` submitted before this observation arrived (one transaction each)."""
    if not eligible(obs):
        return []
    sql = ("SELECT order_id, account_id FROM paper_orders WHERE symbol = ? AND status = 'pending' "
           "AND submitted_cursor < ?")
    params: list = [obs.symbol, obs.obs_id]
    if account_ids is not None:
        sql += f" AND account_id IN ({','.join('?' * len(account_ids))})"
        params += account_ids
    pending = conn.execute(sql + " ORDER BY order_id", params).fetchall()
    fills = []
    for order_id, account_id in pending:
        f = _fill_one(conn, order_id, account_id, obs)
        if f is not None:
            fills.append(f)
    return fills


def _fill_one(conn, order_id: int, account_id: int, obs) -> dict | None:
    price = D(obs.price)
    with _Tx(conn) as c:
        o = c.execute("SELECT side, quantity, close_all, status, symbol FROM paper_orders WHERE order_id = ?",
                      (order_id,)).fetchone()
        if o is None or o[3] != "pending":
            return None  # already handled (e.g. reprocessed observation)
        side, qty, close_all, _, symbol = o
        cash = _cash(c, account_id)
        pos = _position(c, account_id, symbol)
        if close_all:
            qty = pos["shares"]
        reason = None
        if side == "buy" and qty * price > cash:
            reason = f"insufficient cash at fill: {qty} x {s(price)} = {s(qty * price)} > {s(cash)}"
        elif side == "sell" and (qty <= 0 or qty > pos["shares"]):
            reason = f"not enough shares at fill ({pos['shares']} held, {qty} to sell)"
        if reason:
            c.execute("UPDATE paper_orders SET status = 'rejected', reject_reason = ? WHERE order_id = ?",
                      (reason, order_id))
            return None
        if side == "buy":
            new_shares = pos["shares"] + qty
            avg = (pos["shares"] * pos["avg_cost"] + qty * price) / new_shares
            realized = pos["realized"]
            cash -= qty * price
        else:
            new_shares = pos["shares"] - qty
            realized = pos["realized"] + qty * (price - pos["avg_cost"])
            avg = pos["avg_cost"] if new_shares else ZERO
            cash += qty * price
        cur = c.execute(
            "INSERT INTO paper_fills (order_id, account_id, symbol, side, quantity, price, obs_id, source_time_ms, "
            "executed_at_us, cash_after, shares_after) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, account_id, symbol, side, qty, s(price), obs.obs_id, obs.source_time_ms, obs.receipt_time_us,
             s(cash), new_shares))
        fill_id = cur.lastrowid
        # Part 4.3: an AI bot order carries its decision ID into the fill transaction (fill + balances + P&L + link).
        link = c.execute("SELECT decision_id FROM trade_executions WHERE order_id = ?", (order_id,)).fetchone()
        if link is not None:
            c.execute("UPDATE trade_executions SET fill_id = ? WHERE order_id = ?", (fill_id, order_id))
        c.execute("UPDATE paper_orders SET status = 'filled' WHERE order_id = ?", (order_id,))
        c.execute("UPDATE paper_accounts SET cash = ? WHERE account_id = ?", (s(cash), account_id))
        c.execute("INSERT INTO paper_positions (account_id, symbol, shares, avg_cost, realized) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(account_id, symbol) DO UPDATE SET shares = excluded.shares, avg_cost = excluded.avg_cost, "
                  "realized = excluded.realized", (account_id, symbol, new_shares, s(avg), s(realized)))
        unreal = new_shares * (price - avg)
        verb = "Buy" if side == "buy" else ("Close" if close_all else "Sell")
        c.execute(
            "INSERT OR IGNORE INTO paper_pnl (account_id, symbol, event_key, event, description, at_us, price, "
            "price_source, price_time_ms, cash, shares, avg_cost, realized, unrealized, total) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, f"fill:{fill_id}", "fill",
             f"{verb} {qty} at {s(price)}" + (f" (AI decision #{link[0]})" if link is not None else ""),
             obs.receipt_time_us,
             s(price), f"fill price, observation #{obs.obs_id}", obs.source_time_ms, s(cash), new_shares, s(avg),
             s(realized), s(unreal), s(realized + unreal)))
    return {"fill_id": fill_id, "order_id": order_id, "account_id": account_id, "symbol": symbol, "side": side,
            "quantity": qty, "price": s(price), "obs_id": obs.obs_id, "cash_after": s(cash), "shares_after": new_shares}


def record_valuation(conn: sqlite3.Connection, account_id: int, symbol: str, *, price, price_time_ms: int | None,
                     price_source: str, event_key: str, at_us: int) -> bool:
    """P&L row for an open position at a new valuation price. Reprocessing the same event keeps one row.

    ``price`` may be None: the row is still written with the valuation marked unavailable.
    """
    with _Tx(conn) as c:
        pos = _position(c, account_id, symbol)
        if pos["shares"] <= 0:
            return False
        cash = _cash(c, account_id)
        p = None if price is None else D(price)
        unreal = None if p is None else pos["shares"] * (p - pos["avg_cost"])
        total = None if unreal is None else pos["realized"] + unreal
        desc = (f"Value {pos['shares']} shares at {s(p)}" if p is not None
                else f"Value {pos['shares']} shares: no usable price (unavailable)")
        cur = c.execute(
            "INSERT OR IGNORE INTO paper_pnl (account_id, symbol, event_key, event, description, at_us, price, "
            "price_source, price_time_ms, cash, shares, avg_cost, realized, unrealized, total) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_id, symbol, event_key, "valuation", desc, at_us, s(p), price_source, price_time_ms, s(cash),
             pos["shares"], s(pos["avg_cost"]), s(pos["realized"]), s(unreal), s(total)))
        return cur.rowcount == 1


# ------------------------------------------------------------------------------------------------ reads
def _rows(conn, sql, params) -> list[dict]:
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, params)]


def account_view(conn: sqlite3.Connection, account_id: int, prices: dict | None = None) -> dict:
    """Account state for the dashboard: cash, positions (valued at ``prices`` when given), orders, fills, P&L."""
    conn.row_factory = sqlite3.Row
    a = conn.execute("SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
    if a is None:
        raise OrderError(f"paper account {account_id} not found")
    positions = []
    for p in _rows(conn, "SELECT * FROM paper_positions WHERE account_id = ? ORDER BY symbol", (account_id,)):
        price = (prices or {}).get(p["symbol"])
        unreal = None
        if p["shares"] > 0 and price is not None:
            unreal = p["shares"] * (D(price["price"]) - D(p["avg_cost"]))
        p["valuation"] = price
        p["unrealized"] = s(unreal) if p["shares"] > 0 else "0"
        p["total"] = s(D(p["realized"]) + (unreal or ZERO)) if (unreal is not None or p["shares"] == 0) else None
        positions.append(p)
    return {
        "account": dict(a),
        "positions": positions,
        "orders": _rows(conn, "SELECT * FROM paper_orders WHERE account_id = ? ORDER BY order_id DESC LIMIT 200",
                        (account_id,)),
        "fills": _rows(conn, "SELECT * FROM paper_fills WHERE account_id = ? ORDER BY fill_id DESC LIMIT 200",
                       (account_id,)),
        "pnl": _rows(conn, "SELECT * FROM paper_pnl WHERE account_id = ? ORDER BY row_id DESC LIMIT 500",
                     (account_id,)),
    }
