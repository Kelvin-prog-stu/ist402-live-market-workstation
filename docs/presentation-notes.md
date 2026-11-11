# Presentation notes — Part 4.1 in about two minutes

## The one-sentence version

"This candle came from these Yahoo observations; they were stored at these times; repeats and corrections are
handled like this; when the feed failed the dashboard said so; and I can replay exactly what the application knew."

## Walk-through (follow along in the dashboard)

1. **Where the data comes from.** FastAPI opens *one* WebSocket to Yahoo's stream (through yfinance) for a small
   watchlist. Every message gets the time *we* received it and is written to SQLite **before** anything else
   happens — including repeats and broken messages, each labelled with why. (Header: source, source age,
   received age.)
2. **How a candle is made.** For each minute (09:31:00 up to, not including, 09:32:00, by Yahoo's own timestamp):
   open = first price, high = highest, low = lowest, close = last. Two different messages in the same second are
   both kept and ordered by arrival. An exact repeat is linked to the original and left out.
3. **How volume is made.** Yahoo sends a *running total* of shares for the day, not per-trade sizes. So a minute's
   volume = total at the end of the minute − total before it. If we can't know a number (first minute of a day,
   overnight, crypto's rolling 24-hour figure), the chart shows *unknown*, never zero. I checked the running total
   against Yahoo's quote and CNBC; Yahoo's own minute history disagreed by 2–5×, so I never mix it in.
4. **Live updates without gaps.** The browser first gets a snapshot with a cursor, then only changes. Every update
   carries a subscription number, so if I switch symbol or timeframe, stale messages are thrown away.
5. **The inspector (signature feature).** Click a candle: the exact observations behind it, which one set the
   open/high/low/close, what was excluded and why, the volume arithmetic, and the SQL row of any observation.
6. **When things break.** "Induce upstream outage" really closes the Yahoo connection: Reconnecting → Unavailable
   after 30 s, while *Browser link* stays Connected and the last chart stays visible. "Induce recording failure"
   really makes SQLite reject writes: Recording failed, then the backlog is written in order when it recovers.
7. **Replay.** The same candle code re-applies the stored messages in the order they arrived, on a replay clock. A
   late message appears exactly when it originally arrived; the database is opened read-only.

## Questions to expect

- *Why not just use Yahoo's 1-minute history?* It's a different source with different volume; history and stream
  stay separate and labelled.
- *Is a candle "complete" when no message arrives?* Yes — completion is the clock passing the minute's end; a late
  correction can still change a complete candle, and the inspector shows that as a revision.
- *Why are some updates marked as duplicates?* Yahoo really re-sends identical messages about a second apart; the
  rule is "every field identical", never just price and time.
- *What is not demonstrated?* Futures (Yahoo sent none), provider-identified corrections (Yahoo has no event ids;
  tested with a synthetic feed), exact per-trade volume (the stream is sampled).

## Code to know (one place each)

| Topic | File |
| --- | --- |
| Yahoo frame → observation | `backend/app/provider/yahoo.py` (`normalize_frame`) |
| Duplicate / correction rules | `backend/app/storage/recorder.py` (`_classify`) |
| Candles and volume | `backend/app/aggregation/book.py` (`SymbolBook.add`, `_volume_step`) |
| Snapshot + cursor fan-out | `backend/app/live/hub.py` (`subscribe`, `ingest`, `tick`) |
| Reconnects and failure tests | `backend/app/live/collector.py` |
| Replay clock | `backend/app/replay/engine.py` |
| Chart adapter | `frontend/src/lib/chart.js` |
