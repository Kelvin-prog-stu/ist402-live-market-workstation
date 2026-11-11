"""CSV one-minute candles (course prompt 3; ungraded practice data).

Reads ``timestamp,open,high,low,close,volume`` with Python's csv module. Each
row is one minute starting at its UTC timestamp; volume is the shares traded
in that minute, so it is "reported" (not derived). The bundled file holds the
course's synthetic sample and is labelled synthetic wherever it is shown.
"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .aggregation.book import Candle
from .calendars import session_for
from .timeutil import MINUTE_MS, parse_iso_to_ms

FIELDS = ["timestamp", "open", "high", "low", "close", "volume"]
CSV_SYMBOL = "SAMPLE"
CSV_CALENDAR = "XNYS"
CSV_PROVENANCE = "csv_sample_synthetic"


class CsvFormatError(ValueError):
    pass


def load_csv_candles(path: Path, symbol: str = CSV_SYMBOL) -> list[Candle]:
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != FIELDS:
            raise CsvFormatError(f"expected header {','.join(FIELDS)}, got {reader.fieldnames}")
        out: list[Candle] = []
        for line_no, row in enumerate(reader, start=2):
            try:
                start = parse_iso_to_ms(row["timestamp"])
                o, h, l, c = (Decimal(row[k]) for k in ("open", "high", "low", "close"))
                volume = int(row["volume"])
            except (ValueError, InvalidOperation) as exc:
                raise CsvFormatError(f"line {line_no}: {exc}") from exc
            if start % MINUTE_MS:
                raise CsvFormatError(f"line {line_no}: timestamp is not a minute start")
            if not (l <= min(o, c) and h >= max(o, c)) or volume < 0:
                raise CsvFormatError(f"line {line_no}: inconsistent OHLCV values")
            window = session_for(start, CSV_CALENDAR, "all")
            out.append(Candle(
                symbol=symbol, timeframe="1m", start_ms=start, end_ms=start + MINUTE_MS,
                open=o, high=h, low=l, close=c, volume=volume, volume_status="reported",
                observation_count=0, provenance=CSV_PROVENANCE,
                session={"label": window.label, "policy": "csv", "verified": window.verified,
                         "note": "synthetic sample rows"},
                volume_detail={"status": "reported", "note": "shares traded in the minute, as written in the CSV"},
            ))
    out.sort(key=lambda c: c.start_ms)
    starts = [c.start_ms for c in out]
    if len(starts) != len(set(starts)):
        raise CsvFormatError("duplicate timestamps in CSV")
    return out
