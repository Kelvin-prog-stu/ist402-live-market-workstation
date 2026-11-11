"""HTTP and WebSocket contracts, restart persistence (live feed off; SYNTHETIC recording)."""

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.websockets import WebSocketDisconnect

from app.cli import main as cli_main
from app.main import DashboardFiles, create_app
from conftest import FixtureRecorder, make_settings, ms
from test_replay import SCRIPT


@pytest.fixture
def settings(tmp_path):
    s = make_settings(tmp_path, live=False)
    rec = FixtureRecorder(s.db_path)
    for t, p, v, r, kw in SCRIPT:
        rec.send(t, p, v, recv=r, **kw)
    rec.close()
    return s


def recv_until(ws, pred, limit=500):
    for _ in range(limit):
        msg = ws.receive_json()
        if pred(msg):
            return msg
    raise AssertionError("message not received")


def test_dashboard_page_is_revalidated_but_hashed_assets_stay_cacheable(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    site = Starlette()
    site.mount("/", DashboardFiles(directory=tmp_path, html=True))
    with TestClient(site) as client:
        page = client.get("/")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
        asset = client.get("/assets/index-abc123.js")
        assert asset.status_code == 200 and "cache-control" not in asset.headers


def test_health_and_the_course_history_endpoint(settings):
    with TestClient(create_app(settings)) as client:
        h = client.get("/api/health").json()
        assert h["status"] == "ok" and h["mode"].startswith("replay-only") and h["db"]["observations"] == 9
        rows = client.get("/api/history").json()
        assert rows[1] == {"timestamp": "2026-11-09T14:31:00Z", "open": 102.0, "high": 104.0, "low": 100.0,
                           "close": 101.0, "volume": 850}
        assert client.get("/api/history?timeframe=5m").json() == [
            {"timestamp": "2026-11-09T14:30:00Z", "open": 100.0, "high": 105.0, "low": 99.0, "close": 104.0,
             "volume": 3550}]
        meta = client.get("/api/history?timeframe=5m&include_meta=true").json()[0]["meta"]
        assert (meta["minutes_with_data"], meta["minutes_expected"], meta["volume_status"]) == (3, 5, "reported")
        assert client.get("/api/history?timeframe=2m").status_code == 400


def test_inspector_and_sqlite_row_evidence(settings):
    with TestClient(create_app(settings)) as client:
        start = ms("2026-11-09T15:01:00Z")
        d = client.get(f"/api/candles/inspect?symbol=AAPL&timeframe=1m&start_ms={start}").json()
        assert (d["candle"]["high"], d["candle"]["volume"]) == (104.5, 15)
        assert [m["obs_id"] for m in d["members"]] == [4, 5, 7]
        assert any(h["cause"] == "late arrival" for h in d["history"])
        assert d["sql"]["params"] == {"symbol": "AAPL", "start_ms": start, "end_ms": start + 60_000, "cursor": 9}
        # What the app knew before the late row arrived (cursor 6):
        old = client.get(f"/api/candles/inspect?symbol=AAPL&timeframe=1m&start_ms={start}&cursor=6&mode=replay"
                         f"&clock_us={ms('2026-11-09T15:02:35Z') * 1000}").json()
        assert (old["candle"]["high"], old["candle"]["volume"]) == (102.0, 9)
        row = client.get("/api/observations/7").json()["row"]
        assert (row["arrived_late"], row["late_by_ms"], row["classification"]) == (1, 35_000, "original")
        assert client.get("/api/observations/9").json()["row"]["supersedes"] == 8


def test_websocket_snapshot_replay_and_stale_subscription_ids(settings):
    with TestClient(create_app(settings)) as client:
        with client.websocket_connect("/ws") as ws:
            assert recv_until(ws, lambda m: m["type"] == "hello")["live_enabled"] is False
            ws.send_json({"op": "subscribe", "sub": 1, "symbol": "AAPL", "timeframe": "1m", "policy": "regular"})
            snap = recv_until(ws, lambda m: m["type"] == "snapshot")
            assert snap["sub"] == 1 and snap["cursor"] == 9 and len(snap["candles"]) == 4
            ws.send_json({"op": "replay.start", "sub": 2, "symbol": "AAPL", "timeframe": "1m", "policy": "regular",
                          "from_us": ms("2026-11-09T15:00:00Z") * 1000, "to_us": ms("2026-11-09T15:05:00Z") * 1000,
                          "autoplay": False})
            rsnap = recv_until(ws, lambda m: m["type"] == "snapshot" and m["sub"] == 2)
            assert rsnap["mode"] == "replay" and rsnap["replay"]["recording_date_ny"] == "2026-11-09"
            ws.send_json({"op": "replay.control", "sub": 2, "action": "step"})
            step = recv_until(ws, lambda m: m["type"] == "candles" and m["sub"] == 2)
            assert step["mode"] == "replay"
            ws.send_json({"op": "replay.control", "sub": 2, "action": "speed", "speed": 7})
            err = recv_until(ws, lambda m: m["type"] == "error")
            assert "speed" in err["message"]
            ws.send_json({"op": "replay.start", "sub": 3, "symbol": "AAPL", "timeframe": "1m", "policy": "regular",
                          "from_us": ms("2026-11-10T15:00:00Z") * 1000, "to_us": ms("2026-11-10T15:05:00Z") * 1000})
            empty = recv_until(ws, lambda m: m["type"] == "replay.empty")
            assert empty["sub"] == 3 and empty["suggestions"][0]["count"] == 9


def test_test_controls_refuse_when_live_collection_is_off(settings):
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/admin/outage", json={"enabled": True}).status_code == 409


def test_websocket_rejects_pages_from_other_origins(settings):
    with TestClient(create_app(settings)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers={"origin": "https://example.invalid"}) as ws:
                ws.receive_json()


def test_restart_preserves_the_recording_and_rebuilds_identically(settings, capsys):
    def snapshot():
        with TestClient(create_app(settings)) as client:
            return client.get("/api/history?source=recorded&symbol=AAPL&include_meta=true").json()

    first, second = snapshot(), snapshot()
    assert first == second and len(first) == 4
    assert cli_main(["--db", str(settings.db_path), "rebuild-check", "AAPL"]) == 0
    assert '"identical": true' in capsys.readouterr().out
