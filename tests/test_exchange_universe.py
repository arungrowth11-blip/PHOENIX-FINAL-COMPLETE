from __future__ import annotations

import math

import pytest

from exchange import ExchangeName
from exchange.universe import (
    OI_THRESHOLD,
    UNIVERSE_REFRESH_INTERVAL,
    UNIVERSE_SIZE,
    VOLUME_THRESHOLD,
    ExchangeUniverse,
    UniverseResult,
)


def row(
    *,
    status: str = "TRADING",
    quote: str = "USDT",
    contract: str = "PERPETUAL",
    volume: float = VOLUME_THRESHOLD,
    oi: float = OI_THRESHOLD,
) -> dict[str, object]:
    return {
        "canonical_status": status,
        "canonical_quote_asset": quote,
        "canonical_contract_type": contract,
        "quote_volume_usdt_24h": volume,
        "open_interest_usdt": oi,
    }


def test_exact_eligibility_boundaries_are_allowed() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    assert engine._is_eligible(
        "TRADING",
        "USDT",
        "PERPETUAL",
        VOLUME_THRESHOLD,
        OI_THRESHOLD,
    )


@pytest.mark.parametrize(
    "status,quote,contract,volume,oi",
    [
        ("CLOSED", "USDT", "PERPETUAL", 100_000_000, 20_000_000),
        ("TRADING", "USDC", "PERPETUAL", 100_000_000, 20_000_000),
        ("TRADING", "USDT", "SPOT", 100_000_000, 20_000_000),
        ("TRADING", "USDT", "PERPETUAL", 49_999_999, 20_000_000),
        ("TRADING", "USDT", "PERPETUAL", 100_000_000, 9_999_999),
    ],
)
def test_ineligible_rows_are_rejected(
    status: str,
    quote: str,
    contract: str,
    volume: float,
    oi: float,
) -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    assert not engine._is_eligible(
        status,
        quote,
        contract,
        volume,
        oi,
    )


@pytest.mark.parametrize(
    "bad_value",
    [
        None,
        float("nan"),
        float("inf"),
        float("-inf"),
        -1.0,
    ],
)
def test_non_finite_or_negative_metrics_fail_closed(
    bad_value: float | None,
) -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    assert not engine._is_eligible(
        "TRADING",
        "USDT",
        "PERPETUAL",
        bad_value,
        OI_THRESHOLD,
    )

    assert not engine._is_eligible(
        "TRADING",
        "USDT",
        "PERPETUAL",
        VOLUME_THRESHOLD,
        bad_value,
    )


def test_weighted_ranking_uses_60_volume_40_oi() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    data = {
        "AAA/USDT": {
            "quote_volume_usdt_24h": 100.0,
            "open_interest_usdt": 10.0,
        },
        "BBB/USDT": {
            "quote_volume_usdt_24h": 50.0,
            "open_interest_usdt": 100.0,
        },
        "CCC/USDT": {
            "quote_volume_usdt_24h": 50.0,
            "open_interest_usdt": 50.0,
        },
    }

    result = engine.rank_symbols(data)

    # AAA:
    # volume rank 1 -> percentile 1.0
    # OI rank 3 -> percentile 0.0
    # score = 0.60
    #
    # BBB:
    # volume tied 2.5 -> 0.25 percentile
    # OI rank 1 -> 1.0 percentile
    # score = 0.55
    #
    # CCC:
    # volume tied 2.5 -> 0.25 percentile
    # OI rank 2 -> 0.50 percentile
    # score = 0.35
    assert result == [
        "AAA/USDT",
        "BBB/USDT",
        "CCC/USDT",
    ]


def test_ties_receive_average_rank() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    data = {
        "A": {
            "quote_volume_usdt_24h": 100.0,
            "open_interest_usdt": 1.0,
        },
        "B": {
            "quote_volume_usdt_24h": 90.0,
            "open_interest_usdt": 2.0,
        },
        "C": {
            "quote_volume_usdt_24h": 90.0,
            "open_interest_usdt": 3.0,
        },
        "D": {
            "quote_volume_usdt_24h": 50.0,
            "open_interest_usdt": 4.0,
        },
    }

    ranks = engine._average_ranks(
        data,
        "quote_volume_usdt_24h",
    )

    assert math.isclose(ranks["A"], 1.0)
    assert math.isclose(ranks["B"], 2.5)
    assert math.isclose(ranks["C"], 2.5)
    assert math.isclose(ranks["D"], 4.0)


def test_top_n_is_capped_at_25() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    data: dict[str, dict[str, float]] = {}

    for index in range(30):
        data[f"COIN{index}/USDT"] = {
            "quote_volume_usdt_24h": 100.0 + index,
            "open_interest_usdt": 100.0 + index,
        }

    result = engine.rank_symbols(data)

    assert len(result) == UNIVERSE_SIZE
    assert result[0] == "COIN29/USDT"
    assert result[-1] == "COIN5/USDT"


def test_universe_normalizes_exchange_symbols() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    data = {
        "BTCUSDT": row(
            volume=100_000_000,
            oi=50_000_000,
        ),
        "ETHUSDT": row(
            volume=90_000_000,
            oi=40_000_000,
        ),
        "XRPUSDT": row(
            volume=10_000_000,
            oi=50_000_000,
        ),
    }

    result = engine.get_universe(data)

    assert result.symbols == [
        "BTC/USDT",
        "ETH/USDT",
    ]


def test_universe_is_deterministic_on_equal_scores() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    data1 = {
        "BBB/USDT": {
            "quote_volume_usdt_24h": 100.0,
            "open_interest_usdt": 100.0,
        },
        "AAA/USDT": {
            "quote_volume_usdt_24h": 100.0,
            "open_interest_usdt": 100.0,
        },
    }

    data2 = {
        "AAA/USDT": data1["AAA/USDT"],
        "BBB/USDT": data1["BBB/USDT"],
    }

    assert engine.rank_symbols(data1) == [
        "AAA/USDT",
        "BBB/USDT",
    ]

    assert engine.rank_symbols(data2) == [
        "AAA/USDT",
        "BBB/USDT",
    ]


def test_universe_cache_does_not_rebuild_before_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    clock = {"value": 1000.0}

    monkeypatch.setattr(
        "exchange.universe.time.monotonic",
        lambda: clock["value"],
    )
    monkeypatch.setattr(
        "exchange.universe.time.time",
        lambda: clock["value"],
    )

    first = engine.get_universe(
        {
            "BTCUSDT": row(
                volume=100_000_000,
                oi=50_000_000,
            ),
            "ETHUSDT": row(
                volume=90_000_000,
                oi=40_000_000,
            ),
        }
    )

    clock["value"] += UNIVERSE_REFRESH_INTERVAL - 1

    second = engine.get_universe(
        {
            "SOLUSDT": row(
                volume=200_000_000,
                oi=100_000_000,
            ),
        }
    )

    assert first.symbols == ["BTC/USDT", "ETH/USDT"]
    assert second.symbols == first.symbols
    assert second.refreshed_at == first.refreshed_at


def test_universe_rebuilds_after_ttl() -> None:
    engine = ExchangeUniverse(
        ExchangeName.BINANCE,
        ttl_seconds=10,
    )

    data1 = {
        "BTCUSDT": row(
            volume=100_000_000,
            oi=50_000_000,
        )
    }

    data2 = {
        "ETHUSDT": row(
            volume=200_000_000,
            oi=100_000_000,
        )
    }

    first = engine.get_universe(data1)

    engine._last_refreshed_monotonic -= 11.0

    second = engine.get_universe(data2)

    assert first.symbols == ["BTC/USDT"]
    assert second.symbols == ["ETH/USDT"]


def test_empty_eligible_set_produces_empty_universe() -> None:
    engine = ExchangeUniverse(ExchangeName.BINANCE)

    result = engine.get_universe(
        {
            "BTCUSDT": row(
                volume=VOLUME_THRESHOLD - 1,
                oi=OI_THRESHOLD,
            ),
            "ETHUSDT": row(
                volume=VOLUME_THRESHOLD,
                oi=None,  # type: ignore[arg-type]
            ),
        }
    )

    assert result.symbols == []
    assert result.is_fresh()


def test_universe_result_uses_monotonic_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"value": 1_000.0}

    monkeypatch.setattr(
        "exchange.universe.time.monotonic",
        lambda: clock["value"],
    )

    result = UniverseResult(
        exchange=ExchangeName.BINANCE,
        symbols=["BTC/USDT"],
        refreshed_at=1_000_000.0,
        ttl_seconds=100,
        monotonic_refreshed_at=1_000.0,
    )

    assert result.is_fresh()

    clock["value"] = 1_099.999
    assert result.is_fresh()

    clock["value"] = 1_100.0
    assert result.stale
    assert not result.is_fresh()
