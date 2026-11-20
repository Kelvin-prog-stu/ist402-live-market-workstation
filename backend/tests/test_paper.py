"""Paper account (Part 4.2, prompts 9C and 9D). Prices are SYNTHETIC test observations in disposable databases."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.paper import engine
from app.storage.db import connect, init_db
from conftest import make_settings, mk_obs

T0 = "2026-11-09T15:00:{:02d}Z"


class Feed:
    """Synthetic observations with increasing obs_id, as the recorder would assign them."""

    def __init__(self):
        self.n = 100

    def __call__(self, price, **kw):
        self.n += 1
        return mk_obs(self.n, T0.format(self.n % 60), str(price), **kw)


@pytest.fixture
def acct(tmp_path):
    db = tmp_path / "paper.sqlite3"
    init_db(db)
    conn = connect(db)
    aid = engine.create_account(conn, "test", "1000", "test", 0)
    yield conn, aid, db
    conn.close()


def order(conn, aid, action, qty, rid, cursor):
    return engine.submit_order(conn, aid, symbol="AAPL", side="buy" if action == "buy" else "sell", quantity=qty,
                               close_all=action == "close", request_id=rid, now_us=1, cursor=cursor)


def state(conn, aid):
    v = engine.account_view(conn, aid)
    pos = v["positions"][0] if v["positions"] else {"shares": 0}
    return v["account"]["cash"], pos["shares"]


def test_course_9c_buy_sell_close_retry_and_empty_sell(acct):
    conn, aid, db = acct
    feed = Feed()
    o, created = order(conn, aid, "buy", 4, "r1", feed.n)
    assert created and o["status"] == "pending"
    assert engine.fill_pending(conn, feed(100))[0]["price"] == "100"
    assert state(conn, aid) == ("600", 4)
    order(conn, aid, "sell", 1, "r2", feed.n)
    engine.fill_pending(conn, feed(110))
    assert state(conn, aid) == ("710", 3)
    again, created = order(conn, aid, "sell", 1, "r2", feed.n)  # retry of the same request
    assert not created and again["status"] == "filled"
    engine.fill_pending(conn, feed(111))  # nothing pending: no second fill
    order(conn, aid, "close", None, "r3", feed.n)
    engine.fill_pending(conn, feed(105))
    assert state(conn, aid) == ("1025", 0)
    empty, _ = order(conn, aid, "sell", 1, "r4", feed.n)
    assert empty["status"] == "rejected" and "exceeds the 0 shares" in empty["reject_reason"]
    with pytest.raises(engine.OrderConflict):
        order(conn, aid, "buy", 9, "r1", feed.n)  # same request_id, different order
    conn.close()
    again = connect(db, readonly=True)  # "restart": a new connection to the same file
    try:
        assert again.execute("SELECT COUNT(*) FROM paper_fills WHERE account_id = ?", (aid,)).fetchone()[0] == 3
        assert [r[0] for r in again.execute("SELECT price FROM paper_fills ORDER BY fill_id")] == ["100", "110", "105"]
    finally:
        again.close()


def test_course_9d_profit_and_loss_rows(acct):
    conn, aid, _ = acct
    feed = Feed()
    order(conn, aid, "buy", 4, "b", feed.n)
    engine.fill_pending(conn, feed(100))
    engine.record_valuation(conn, aid, "AAPL", price="110", price_time_ms=1, price_source="1m close",
                            event_key="value:AAPL:1", at_us=2)
    order(conn, aid, "sell", 1, "s", feed.n)
    engine.fill_pending(conn, feed(110))
    engine.record_valuation(conn, aid, "AAPL", price="95", price_time_ms=3, price_source="1m close",
                            event_key="value:AAPL:2", at_us=4)
    order(conn, aid, "close", None, "c", feed.n)
    engine.fill_pending(conn, feed(105))
    rows = list(reversed(engine.account_view(conn, aid)["pnl"]))
    got = [(r["event"], r["cash"], r["shares"], r["realized"], r["unrealized"], r["total"]) for r in rows]
    assert got == [
        ("fill", "600", 4, "0", "0", "0"),
        ("valuation", "600", 4, "0", "40", "40"),
        ("fill", "710", 3, "10", "30", "40"),
        ("valuation", "710", 3, "10", "-15", "-5"),
        ("fill", "1025", 0, "25", "0", "25"),
    ]
    assert rows[0]["description"] == "Buy 4 at 100" and rows[-1]["description"] == "Close 3 at 105"
    # Reprocessing the same valuation event keeps a single row; a closed position gets no valuation row.
    assert not engine.record_valuation(conn, aid, "AAPL", price="95", price_time_ms=3, price_source="x",
                                       event_key="value:AAPL:2", at_us=5)
    assert len(engine.account_view(conn, aid)["pnl"]) == 5


def test_average_cost_partial_sale_and_unavailable_valuation(acct):
    conn, aid, _ = acct
    feed = Feed()
    order(conn, aid, "buy", 2, "a", feed.n)
    engine.fill_pending(conn, feed(100))
    order(conn, aid, "buy", 2, "b", feed.n)
    engine.fill_pending(conn, feed(110))
    pos = engine.account_view(conn, aid)["positions"][0]
    assert (pos["shares"], pos["avg_cost"]) == (4, "105")
    order(conn, aid, "sell", 1, "c", feed.n)
    engine.fill_pending(conn, feed(120))
    pos = engine.account_view(conn, aid)["positions"][0]
    assert (pos["shares"], pos["avg_cost"], pos["realized"]) == (3, "105", "15")  # remaining keep the average
    assert engine.record_valuation(conn, aid, "AAPL", price=None, price_time_ms=None, price_source="no price",
                                   event_key="value:AAPL:none", at_us=9)
    row = engine.account_view(conn, aid)["pnl"][0]
    assert row["unrealized"] is None and row["total"] is None and "unavailable" in row["description"]


def test_fill_rules_pending_next_price_repeats_and_cash_recheck(acct):
    conn, aid, _ = acct
    feed = Feed()
    before = feed(100)  # this price was known before the order: it cannot fill it
    o, _ = order(conn, aid, "buy", 5, "x", feed.n)
    assert engine.fill_pending(conn, before) == []
    assert engine.fill_pending(conn, feed(101, classification="exact_repeat")) == []  # not an eligible price
    assert engine.fill_pending(conn, feed(102, validity="invalid", invalid_reason="bad")) == []
    obs = feed(103)
    assert len(engine.fill_pending(conn, obs)) == 1
    assert engine.fill_pending(conn, obs) == []  # the same observation processed again: still one fill
    big, _ = order(conn, aid, "buy", 9, "y", feed.n)  # 9 x 104 > remaining cash 485
    assert big["status"] == "pending" and engine.fill_pending(conn, feed(104)) == []
    rej = engine.order_row(conn, big["order_id"])
    assert rej["status"] == "rejected" and "insufficient cash at fill" in rej["reject_reason"]
    for bad in (0, -2, 1.5, "abc", None):
        r = None
        try:
            r, _ = order(conn, aid, "buy", bad, f"bad-{bad}", feed.n)
        except engine.OrderError:
            continue
        assert r["status"] == "rejected"


def test_paper_api_with_the_synthetic_test_feed(tmp_path):
    s = make_settings(tmp_path, live=False)
    s = s.__class__(**{**s.__dict__, "test_feed": True})
    with TestClient(create_app(s)) as client:
        aid = client.post("/api/paper/accounts", json={"name": "Course 9C", "starting_cash": "1000"}).json()["account_id"]

        def act(action, qty, rid):
            return client.post(f"/api/paper/accounts/{aid}/orders",
                               json={"request_id": rid, "symbol": "AAPL", "action": action, "quantity": qty}).json()

        def price(p):
            return client.post("/api/admin/test-observation", json={"symbol": "AAPL", "price": p}).json()

        assert act("buy", 4, "ui-1")["order"]["status"] == "pending"
        assert price("100")["fills"][0]["cash_after"] == "600"
        act("sell", 1, "ui-2")
        price("110")
        assert act("sell", 1, "ui-2")["created"] is False  # retried request
        act("close", None, "ui-3")
        price("105")
        assert act("sell", 1, "ui-4")["order"]["reject_reason"] == "sell of 1 exceeds the 0 shares available"
        assert act("hold", None, "ui-5")["order"] is None and act("wait", None, "ui-6")["order"] is None
        v = client.get(f"/api/paper/accounts/{aid}").json()
        assert v["account"]["cash"] == "1025" and len(v["fills"]) == 3
        assert client.post(f"/api/paper/accounts/{aid}/orders", json={"request_id": "ui-1", "symbol": "AAPL",
                                                                       "action": "buy", "quantity": 5}).status_code == 409
    with TestClient(create_app(s)) as client:  # backend restart
        v = client.get(f"/api/paper/accounts/{aid}").json()
        assert v["account"]["cash"] == "1025" and [f["price"] for f in reversed(v["fills"])] == ["100", "110", "105"]
    s2 = s.__class__(**{**s.__dict__, "test_feed": False})
    with TestClient(create_app(s2)) as client:
        assert client.post("/api/admin/test-observation", json={"price": "1"}).status_code == 403
