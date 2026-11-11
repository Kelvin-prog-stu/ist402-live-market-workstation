"""Command-line tools (run from backend/):

  python -m app.cli init-db                      create/verify the schema (idempotent)
  python -m app.cli show-obs 123                 print one observation row exactly as stored
  python -m app.cli sql "SELECT ..."             read-only SQL (query_only connection)
  python -m app.cli candle AAPL 2026-11-11T15:31:00Z [--timeframe 1m] [--policy regular] [--cursor N]
                                                 recompute a candle straight from SQLite
  python -m app.cli recordings                   list recordings with per-symbol counts
  python -m app.cli rebuild-check AAPL           rebuild a symbol twice and compare every candle

Every command accepts --db PATH (default: LMW_DB_PATH or runtime/market.sqlite3).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys

from .aggregation.book import build_book
from .aggregation.views import candle_at, candles_for, counter_day_bounds
from .config import load_settings
from .instruments import get_instrument
from .storage.db import connect, init_db
from .storage.queries import list_recordings, load_observations, observation_row
from .timeutil import now_us, parse_iso_to_ms


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", help="SQLite file (default: LMW_DB_PATH or runtime/market.sqlite3)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    p = sub.add_parser("show-obs")
    p.add_argument("obs_id", type=int)
    p = sub.add_parser("sql")
    p.add_argument("query")
    p = sub.add_parser("candle")
    p.add_argument("symbol")
    p.add_argument("start", help="candle start, e.g. 2026-11-11T15:31:00Z")
    p.add_argument("--timeframe", default="1m")
    p.add_argument("--policy")
    p.add_argument("--cursor", type=int, help="only rows with obs_id <= cursor (what was known then)")
    sub.add_parser("recordings")
    p = sub.add_parser("rebuild-check")
    p.add_argument("symbol")
    p.add_argument("--policy")
    args = parser.parse_args(argv)

    db_path = args.db or load_settings().db_path
    if args.cmd == "init-db":
        _print(init_db(db_path))
        return 0
    conn = connect(db_path, readonly=True)
    try:
        if args.cmd == "show-obs":
            row = observation_row(conn, args.obs_id)
            if row is None:
                print(f"observation {args.obs_id} not found", file=sys.stderr)
                return 1
            _print(row)
        elif args.cmd == "sql":
            rows = [dict(r) for r in conn.execute(args.query)]
            _print(rows)
        elif args.cmd == "candle":
            inst = get_instrument(args.symbol)
            policy = args.policy or inst.default_policy
            start = parse_iso_to_ms(args.start)
            day_start, day_end = counter_day_bounds(inst, start)
            records = load_observations(conn, inst.symbol, source_from_ms=day_start, source_to_ms=day_end,
                                        upto_obs_id=args.cursor)
            book = build_book(inst, records)
            c = candle_at(book, args.timeframe, policy, start)
            if c is None:
                print("no candle at that time", file=sys.stderr)
                return 1
            _print(c.to_json(now_us() // 1000))
        elif args.cmd == "recordings":
            _print(list_recordings(conn))
        elif args.cmd == "rebuild-check":
            inst = get_instrument(args.symbol)
            policy = args.policy or inst.default_policy
            digests = []
            for _ in range(2):
                book = build_book(inst, load_observations(conn, inst.symbol))
                rows = [c.to_json(0, detail=True) for c in candles_for(book, "1m", policy)]
                for r in rows:
                    r["meta"].pop("complete", None)
                    r["meta"].pop("state", None)
                text = json.dumps(rows, sort_keys=True)
                digests.append((len(rows), hashlib.sha256(text.encode()).hexdigest()))
            _print({"symbol": inst.symbol, "policy": policy, "runs": digests, "identical": digests[0] == digests[1]})
            return 0 if digests[0] == digests[1] else 2
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
