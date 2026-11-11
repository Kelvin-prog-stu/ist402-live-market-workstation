"""Instrument metadata for the bounded watchlist.

Each entry states what the Yahoo stream actually provides for that kind of
instrument. The volume semantics were checked against captured payloads
(docs/verification.md, "Yahoo payload inspection"):

  cumulative_session  ``day_volume`` is the running share total for the trading
                      day; per-minute volume is a difference of running totals.
  rolling_24h         crypto ``day_volume``/``vol_24hr``/``last_size`` all carry the
                      same rolling 24-hour dollar figure; it cannot be split into
                      per-minute volume, so candle volume is reported as unknown.

Futures fields are kept so a later futures provider can describe dated
contracts (exchange, root, tick size, point value) without a schema change.
Yahoo's stream sent no futures frames in our probe, so none are listed here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class FuturesSpec:
    """Reserved for future futures integration (unused in Part 4.1)."""

    exchange: str
    root: str
    contract_month: str | None
    expiration: str | None
    tick_size: str
    point_value: str
    currency: str


@dataclass(frozen=True)
class Instrument:
    symbol: str
    provider: str
    provider_symbol: str
    name: str
    asset_class: str  # equity | etf | crypto
    calendar_id: str  # XNYS | UTC_24x7
    display_tz: str
    session_policies: tuple[str, ...]
    default_policy: str
    volume_semantics: str  # cumulative_session | rolling_24h | none
    volume_unit: str
    currency: str
    volume_note: str
    delay_note: str
    futures: FuturesSpec | None = None

    @property
    def has_usable_volume(self) -> bool:
        return self.volume_semantics == "cumulative_session"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["has_usable_volume"] = self.has_usable_volume
        return data


_EQUITY_VOLUME_NOTE = (
    "Yahoo day_volume is a running session total. Candle volume = running total at "
    "the last update before the minute ends minus the running total at the last "
    "update before it starts. Updates are sampled, so shares reported across a "
    "minute boundary may belong partly to the previous minute."
)
_DELAY_UNKNOWN = "Provider delay is not reported in the stream; the dashboard shows measured receipt lag instead."


def _equity(symbol: str, name: str, asset_class: str = "equity") -> Instrument:
    return Instrument(
        symbol=symbol,
        provider="yahoo",
        provider_symbol=symbol,
        name=name,
        asset_class=asset_class,
        calendar_id="XNYS",
        display_tz="America/New_York",
        session_policies=("regular", "all"),
        default_policy="regular",
        volume_semantics="cumulative_session",
        volume_unit="shares",
        currency="USD",
        volume_note=_EQUITY_VOLUME_NOTE,
        delay_note=_DELAY_UNKNOWN,
    )


def _crypto(symbol: str, name: str) -> Instrument:
    return Instrument(
        symbol=symbol,
        provider="yahoo",
        provider_symbol=symbol,
        name=name,
        asset_class="crypto",
        calendar_id="UTC_24x7",
        display_tz="UTC",
        session_policies=("all",),
        default_policy="all",
        volume_semantics="rolling_24h",
        volume_unit="USD (rolling 24h)",
        currency="USD",
        volume_note=(
            "Yahoo sends a rolling 24-hour dollar volume for crypto (day_volume = vol_24hr = "
            "last_size in captured frames). It cannot be split into per-minute volume, so "
            "candle volume is unknown."
        ),
        delay_note=_DELAY_UNKNOWN,
    )


REGISTRY: dict[str, Instrument] = {
    inst.symbol: inst
    for inst in (
        _equity("AAPL", "Apple Inc."),
        _equity("MSFT", "Microsoft Corp."),
        _equity("NVDA", "NVIDIA Corp."),
        _equity("TSLA", "Tesla, Inc."),
        _equity("SPY", "SPDR S&P 500 ETF Trust", "etf"),
        _equity("QQQ", "Invesco QQQ Trust", "etf"),
        _crypto("BTC-USD", "Bitcoin USD"),
        _crypto("ETH-USD", "Ethereum USD"),
    )
}


def get_instrument(symbol: str) -> Instrument:
    try:
        return REGISTRY[symbol.upper()]
    except KeyError as exc:
        raise KeyError(f"unsupported symbol {symbol!r}; supported: {', '.join(REGISTRY)}") from exc


def watchlist(symbols: tuple[str, ...]) -> list[Instrument]:
    return [get_instrument(sym) for sym in symbols]
