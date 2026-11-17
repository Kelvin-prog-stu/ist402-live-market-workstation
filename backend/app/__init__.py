"""Live Market Workstation backend (IST 402 Assignment 4, Part 4.1).

Version constants are recorded with every recording so a replay can say which
code produced the candles it shows.
"""

APP_VERSION = "0.1.0"
SCHEMA_VERSION = 2  # 2: adds the decisions table (In-class Activity 3)
# Bump when the Yahoo payload -> observation mapping changes.
# yahoo-norm-2: an absent market_hours is labelled "pre" (proto3 omits code 0).
NORMALIZER_VERSION = "yahoo-norm-2"
# Bump when candle, volume or rollup rules change. Replays report this value.
AGGREGATION_VERSION = "agg-1"
