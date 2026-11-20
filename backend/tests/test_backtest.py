"""SMA crossover backtest (Part 4.2). SYNTHETIC fixture recordings; checks point-in-time decisions and accounting."""

from decimal import Decimal

from fastapi.testclient import TestClient

from app.indicators.core import crossovers, sma_values
from app.instruments import get_instrument
from app.main import create_app
from app.paper.backtest import run_backtest
from conftest import FixtureRecorder, make_settings, ms
from test_indicators import _iso

START = ms("2026-11-09T15:00:00Z")
# Closes per minute (2/3 SMA): crosses up at minute 4 and down at minute 6 (the course hand example), then on.
CLOSES = [13, 10, 7, 13, 19, 7, 1, 2, 3]


def record(db, closes=CLOSES, extra=()):
    """One observation at :30 of each minute (price = that minute's close) and one at :05 of the next minute,
    which is the first price after the previous candle ended (fills land there)."""
    rec = FixtureRecorder(db)
    for i, c in enumerate(closes):
        t = START + i * 60_000
        rec.send(_iso(t + 5_000), str(c + Decimal("0.5")), None, recv=_iso(t + 5_200))  # opening price
        rec.send(_iso(t + 30_000), str(c), None, recv=_iso(t + 30_200))
    for t, price, recv in extra:
        rec.send(_iso(t), str(price), None, recv=_iso(recv))
    rec.close()


def bt(db, to=None, **kw):
    params = dict(from_us=START * 1000, to_us=(to or START + len(CLOSES) * 60_000 + 59_000) * 1000, short=2, long=3,
                  quantity=10, starting_cash="1000", warmup_minutes=0)
    params.update(kw)
    return run_backtest(db, get_instrument("AAPL"), **params)


def test_decisions_at_candle_end_and_fills_at_the_next_price(tmp_path):
    db = tmp_path / "bt.sqlite3"
    record(db)
    r = bt(db)
    sig = {x["start_ms"]: x for x in r["signals"]}
    up, down = sig[START + 4 * 60_000], sig[START + 6 * 60_000]
    assert (up["signal"], up["sma_short"], up["sma_long"]) == ("up", "16", "13")
    assert (down["signal"], down["sma_short"], down["sma_long"]) == ("down", "4", "9")
    assert up["decided_at_us"] == (START + 5 * 60_000) * 1000  # at the candle's end
    fills = r["fills"]
    # Buy decided at 15:05:00, filled at the next arrival: 15:05:05 opening price 7.5 (not the 19 close).
    assert [(f["side"], f["quantity"], f["price"], f["executed_at_us"]) for f in fills] == [
        ("buy", 10, "7.5", (START + 5 * 60_000 + 5_200) * 1000),
        ("sell", 10, "2.5", (START + 7 * 60_000 + 5_200) * 1000),
    ]
    s = r["summary"]
    assert (s["ending_cash"], s["realized"], s["round_trips"], s["losses"]) == ("950", "-50", 1, 1)
    assert s["ending_equity"] == "950" and s["return_pct"] == "-5"
    assert r["trades"][0]["pnl"] == "-50"
    # held through the 15:05 and 15:06 candle ends, valued at each close, then sold
    assert [(p["event"], p["price"]) for p in r["pnl"]] == [("fill", "7.5"), ("valuation", "7"), ("valuation", "1"),
                                                             ("fill", "2.5")]


def test_signals_match_batch_on_the_final_candles(tmp_path):
    db = tmp_path / "bt.sqlite3"
    record(db)
    r = bt(db)
    closes = [Decimal(x["close"]) for x in r["signals"]]
    s_b, l_b = sma_values(closes, 2), sma_values(closes, 3)
    assert [x["signal"] for x in r["signals"]] == crossovers(s_b, l_b)
    assert [x["sma_short"] for x in r["signals"]] == [None if v is None else format(v.normalize(), "f") for v in s_b]


def test_no_look_ahead_future_data_does_not_change_earlier_decisions(tmp_path):
    a, b = tmp_path / "a.sqlite3", tmp_path / "b.sqlite3"
    record(a, CLOSES[:6])
    record(b, CLOSES[:6] + [50, 60, 70])  # different future
    end = START + 6 * 60_000 + 10_000
    ra, rb = bt(a, to=end), bt(b, to=end)
    assert ra["signals"] == rb["signals"] and ra["fills"] == rb["fills"]
    full = bt(b)
    early = [x for x in full["signals"] if x["end_ms"] * 1000 <= end * 1000]
    assert early == [x for x in ra["signals"]]


def test_late_arrival_after_a_decision_does_not_change_it(tmp_path):
    db = tmp_path / "late.sqlite3"
    # A row with source time in the 15:04 candle that arrives at 15:05:40, after that candle was decided.
    record(db, extra=[(START + 4 * 60_000 + 50_000, 1, START + 5 * 60_000 + 40_000)])
    r = bt(db)
    m4 = next(x for x in r["signals"] if x["start_ms"] == START + 4 * 60_000)
    assert m4["close"] == "19" and m4["signal"] == "up"  # decided with what had arrived by 15:05:00


def test_backtest_api_saves_and_reloads_a_run(tmp_path):
    s = make_settings(tmp_path, live=False)
    record(s.db_path)
    with TestClient(create_app(s)) as client:
        body = {"symbol": "AAPL", "from_us": START * 1000, "to_us": (START + 9 * 60_000 + 59_000) * 1000,
                "short": 2, "long": 3, "quantity": 10, "starting_cash": "1000"}
        r = client.post("/api/backtests", json=body).json()
        saved = client.get(f"/api/backtests/{r['run_id']}").json()
        assert saved["summary"] == r["summary"] and len(saved["fills"]) == 2
        assert client.get("/api/backtests").json()[0]["run_id"] == r["run_id"]
        assert client.post("/api/backtests", json={**body, "short": 5, "long": 3}).status_code == 400
        assert client.post("/api/backtests", json={**body, "from_us": body["to_us"]}).status_code == 400
