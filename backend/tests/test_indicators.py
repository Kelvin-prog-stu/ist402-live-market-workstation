"""Indicators (Part 4.2, prompts 9A and 9B). Inputs are the course's hand examples and SYNTHETIC fixture rows."""

import random
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.aggregation.book import build_book
from app.aggregation.views import candles_for
from app.indicators.core import (IncrementalCross, IncrementalSMA, SettingsError, crossovers, range_values,
                                 sma_values, validate_pair, validate_window)
from app.indicators.service import chart_values, replay_candles
from app.instruments import get_instrument
from app.main import create_app
from app.storage.db import connect
from app.storage.queries import load_observations
from conftest import FixtureRecorder, make_settings, ms

D = Decimal
HAND = [D(x) for x in (13, 10, 7, 13, 19, 7, 1)]


def test_course_hand_calculation():
    short, long = sma_values(HAND, 2), sma_values(HAND, 3)
    assert short == [None, D("11.5"), D("8.5"), D(10), D(16), D(13), D(4)]
    assert long == [None, None, D(10), D(10), D(13), D(13), D(9)]
    # third: 8.5 < 10 establishes "below"; fourth: tie keeps it; fifth: up; sixth: tie; seventh: down
    assert crossovers(short, long) == [None, None, None, None, "up", None, "down"]


def test_incremental_equals_batch_including_warmup_gaps():
    rng = random.Random(7)
    closes = [D(rng.randint(9000, 11000)) / 100 for _ in range(300)]
    for a, b in ((2, 3), (5, 20), (9, 21)):
        s_inc, l_inc, x_inc = IncrementalSMA(a), IncrementalSMA(b), IncrementalCross()
        rows = []
        for c in closes:
            s_v, l_v = s_inc.push(c), l_inc.push(c)
            rows.append((s_v, l_v, x_inc.push(s_v, l_v)))
        s_b, l_b = sma_values(closes, a), sma_values(closes, b)
        assert rows == list(zip(s_b, l_b, crossovers(s_b, l_b)))


def pandas_reference(closes, a, b):
    """Independent reference: pandas rolling mean; side = sign(short - long), ties carry the previous side."""
    sr = pd.Series([float(c) for c in closes])
    s_, l_ = sr.rolling(a).mean(), sr.rolling(b).mean()
    diff = s_ - l_
    side = np.sign(diff.where(diff.abs() > 1e-12)).ffill()
    change = side.diff()
    sig = [None if not (c == c) or c == 0 else ("up" if c > 0 else "down") for c in change]
    return s_.tolist(), l_.tolist(), sig


def test_sma_and_crossovers_match_pandas_reference():
    rng = random.Random(11)
    closes = [D(rng.randint(34000, 36000)) / 100 for _ in range(500)]
    for a, b in ((5, 20), (3, 8)):
        ref_s, ref_l, ref_x = pandas_reference(closes, a, b)
        ours_s, ours_l = sma_values(closes, a), sma_values(closes, b)
        for o, r in zip(ours_s + ours_l, ref_s + ref_l):
            assert (o is None and r != r) or abs(float(o) - r) < 1e-9
        assert crossovers(ours_s, ours_l) == ref_x


def test_course_range_example_and_validation():
    highs, lows = [D(12), D(15), D(13)], [D(9), D(10), D(11)]
    assert range_values(highs, lows, 2) == [None, D(6), D(5)]  # course: 5 at the third candle
    assert range_values(highs, lows, 3) == [None, None, D(6)]
    for bad in (0, -1, 2.5, "x", None, True, 501):
        with pytest.raises(SettingsError):
            validate_window(bad)
    with pytest.raises(SettingsError):
        validate_pair(20, 5)
    with pytest.raises(SettingsError):
        validate_pair(5, 5)
    assert validate_pair("5", 20.0) == (5, 20)


# ------------------------------------------------------------------ fixture chart (one observation per minute)
def record_closes(db_path, closes, start="2026-11-09T15:00:00Z", extra=None):
    rec = FixtureRecorder(db_path)
    t0 = ms(start)
    for i, c in enumerate(closes):
        t = t0 + i * 60_000 + 30_000
        rec.send(_iso(t), str(c), None, recv=_iso(t + 500))
    for t, price in extra or []:
        rec.send(_iso(t), str(price), None, recv=_iso(t + 500))
    rec.close()


def _iso(t_ms):
    from app.decisions.service import iso_ms
    base = iso_ms(t_ms)
    return base[:-1] + f".{t_ms % 1000:03d}Z" if t_ms % 1000 else base


def test_unfinished_candle_never_produces_a_confirmed_crossover(tmp_path):
    db = tmp_path / "c.sqlite3"
    # 7 completed minutes from the hand example, then a forming 8th minute whose price would cross up.
    record_closes(db, HAND, extra=[(ms("2026-11-09T15:07:20Z"), 40)])
    conn = connect(db, readonly=True)
    candles = candles_for(build_book(get_instrument("AAPL"), load_observations(conn, "AAPL")), "1m", "regular")
    conn.close()
    pair = {"short": 2, "long": 3}
    inside = chart_values(candles, ms("2026-11-09T15:07:40Z"), pair, [])
    assert inside["completed"] == 7 and inside["forming_excluded"] == ms("2026-11-09T15:07:00Z")
    assert [(x["start_ms"], x["side"]) for x in inside["crossovers"]] == [
        (ms("2026-11-09T15:04:00Z"), "up"), (ms("2026-11-09T15:06:00Z"), "down")]
    after = chart_values(candles, ms("2026-11-09T15:08:00Z"), pair, [])  # the 8th minute has ended
    assert after["crossovers"][-1] == {"start_ms": ms("2026-11-09T15:07:00Z"), "side": "up", "short": "20.5",
                                       "long": "16"}


def test_replay_one_candle_at_a_time_matches_batch(tmp_path):
    db = tmp_path / "r.sqlite3"
    record_closes(db, HAND)
    inst = get_instrument("AAPL")
    conn = connect(db, readonly=True)
    arrivals = load_observations(conn, "AAPL")
    pair = {"short": 2, "long": 3}
    final = chart_values(replay_candles(conn, inst, "1m", "regular", arrivals[-1].obs_id, ms("2026-11-09T15:08:00Z"), 3),
                         ms("2026-11-09T15:08:00Z"), pair, [])
    assert [x["value"] for x in final["sma_short"]] == [None, "11.5", "8.5", "10", "16", "13", "4"]
    seen = {}
    for a in arrivals:  # reveal one arrival at a time at the minute after it (its candle has ended)
        clock = (a.source_time_ms // 60_000 + 1) * 60_000
        step = chart_values(replay_candles(conn, inst, "1m", "regular", a.obs_id, clock, 3), clock, pair, [])
        for key in ("sma_short", "sma_long"):
            for row in step[key]:
                seen.setdefault((key, row["start_ms"]), row["value"])
                assert seen[(key, row["start_ms"])] == row["value"]  # a completed value never changes later
        assert [x for x in final["crossovers"] if x["start_ms"] <= step["sma_short"][-1]["start_ms"]] == step["crossovers"]
    conn.close()
    batch = {("sma_short", r["start_ms"]): r["value"] for r in final["sma_short"]}
    batch.update({("sma_long", r["start_ms"]): r["value"] for r in final["sma_long"]})
    assert seen == batch


# ------------------------------------------------------------------ API: configs persist, invalid window explained
def test_range_indicators_through_the_api_and_after_restart(tmp_path):
    s = make_settings(tmp_path, live=False)
    rec = FixtureRecorder(s.db_path)
    for minute, (hi, lo) in enumerate([(12, 9), (15, 10), (13, 11)]):  # SYNTHETIC (high, low) per candle
        base = ms("2026-11-09T15:00:00Z") + minute * 60_000
        rec.send(_iso(base + 10_000), str(hi), None, recv=_iso(base + 10_500))
        rec.send(_iso(base + 40_000), str(lo), None, recv=_iso(base + 40_500))
    rec.close()
    with TestClient(create_app(s)) as client:
        assert {t["type"] for t in client.get("/api/indicators/types").json()} == {"sma", "range"}
        assert client.post("/api/indicators/configs", json={"name": "Range 2", "type": "range", "window": 2}).status_code == 200
        assert client.post("/api/indicators/configs", json={"name": "Range 3", "type": "range", "window": 3}).status_code == 200
        bad = client.post("/api/indicators/configs", json={"name": "Range 0", "type": "range", "window": 0})
        assert bad.status_code == 400 and "at least 1" in bad.json()["detail"]
        assert client.post("/api/indicators/configs", json={"name": "Range 2", "type": "range", "window": 4}).status_code == 400
    with TestClient(create_app(s)) as client:  # "refresh": a new backend process on the same database
        cfgs = client.get("/api/indicators/configs").json()
        assert [(c["name"], c["settings"]["window"]) for c in cfgs] == [("Range 2", 2), ("Range 3", 3)]
        v = client.get("/api/indicators/values?symbol=AAPL&timeframe=1m&short=2&long=3").json()
        last = {i["name"]: i["values"][-1] for i in v["indicators"]}
        assert last["Range 2"] == {"start_ms": ms("2026-11-09T15:02:00Z"), "value": "5"}
        assert last["Range 3"]["value"] == "6"
        assert client.put("/api/chart/sma", json={"short": 9, "long": 3}).status_code == 400
        assert client.put("/api/chart/sma", json={"short": 3, "long": 9}).json() == {"short": 3, "long": 9}
        assert client.get("/api/chart/sma").json() == {"short": 3, "long": 9}
