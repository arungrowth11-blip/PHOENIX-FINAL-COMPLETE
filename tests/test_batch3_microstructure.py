"""Batch-3 Foundation Pass C tests for PHOENIX microstructure."""

from __future__ import annotations

import dataclasses
import math

import pytest

from microstructure.order_book import OrderBookMetrics, spread_estimate
from microstructure.price_impact import PriceImpactModel, price_impact_estimate


def test_order_book_metrics_valid() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=5.0,
        ask_size=7.0,
    )
    assert metrics.bid == 100.0
    assert metrics.ask == 101.0
    assert metrics.bid_size == 5.0
    assert metrics.ask_size == 7.0


def test_order_book_metrics_immutable() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=101.0, bid_size=5.0, ask_size=7.0)

    with pytest.raises(dataclasses.FrozenInstanceError):
        metrics.bid = 99.0  # type: ignore[misc]


@pytest.mark.parametrize(
    "value",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_bid_rejected(value: float) -> None:
    with pytest.raises(ValueError):
        OrderBookMetrics(bid=value, ask=101.0)


@pytest.mark.parametrize(
    "value",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_ask_rejected(value: float) -> None:
    with pytest.raises(ValueError):
        OrderBookMetrics(bid=100.0, ask=value)


@pytest.mark.parametrize(
    "field",
    ["bid_size", "ask_size"],
)
def test_negative_or_nonfinite_depth_rejected(field: str) -> None:
    kwargs = {
        "bid": 100.0,
        "ask": 101.0,
        "bid_size": 5.0,
        "ask_size": 7.0,
    }

    kwargs[field] = -1.0
    with pytest.raises(ValueError):
        OrderBookMetrics(**kwargs)

    kwargs[field] = float("nan")
    with pytest.raises(ValueError):
        OrderBookMetrics(**kwargs)


def test_missing_order_book_values_remain_unavailable() -> None:
    metrics = OrderBookMetrics()
    assert metrics.bid is None
    assert metrics.ask is None
    assert metrics.bid_size is None
    assert metrics.ask_size is None


def test_spread_valid() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=101.0)
    spread = spread_estimate(metrics)

    assert spread is not None
    assert math.isclose(spread, 2.0 / 201.0, rel_tol=1e-15)


def test_spread_zero() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=100.0)
    assert spread_estimate(metrics) == 0.0


def test_spread_missing_bid() -> None:
    metrics = OrderBookMetrics(bid=None, ask=101.0)
    assert spread_estimate(metrics) is None


def test_spread_missing_ask() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=None)
    assert spread_estimate(metrics) is None


def test_spread_reverse_quotes_fail_closed() -> None:
    metrics = OrderBookMetrics(bid=105.0, ask=100.0)
    assert spread_estimate(metrics) is None


def test_spread_deterministic() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=101.0)
    values = [spread_estimate(metrics) for _ in range(10)]
    assert all(value == values[0] for value in values)


def test_spread_wide_valid_not_clamped() -> None:
    metrics = OrderBookMetrics(bid=1.0, ask=100.0)
    spread = spread_estimate(metrics)

    assert spread is not None
    assert spread > 1.0
    assert math.isclose(spread, 198.0 / 101.0, rel_tol=1e-15)


def test_price_impact_model_valid_buy() -> None:
    model = PriceImpactModel(side="buy", order_size=2.0)
    assert model.side == "buy"
    assert model.order_size == 2.0


def test_price_impact_model_valid_sell() -> None:
    model = PriceImpactModel(side="sell", order_size=2.0)
    assert model.side == "sell"


def test_price_impact_model_immutable() -> None:
    model = PriceImpactModel(side="buy", order_size=2.0)

    with pytest.raises(dataclasses.FrozenInstanceError):
        model.order_size = 3.0  # type: ignore[misc]


@pytest.mark.parametrize("side", ["hold", "", "BUY", "SELL"])
def test_invalid_price_impact_side_rejected(side: str) -> None:
    with pytest.raises(ValueError):
        PriceImpactModel(side=side, order_size=1.0)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "order_size",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_order_size_rejected(order_size: float) -> None:
    with pytest.raises(ValueError):
        PriceImpactModel(side="buy", order_size=order_size)


def test_price_impact_buy() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=5.0,
        ask_size=7.0,
    )
    model = PriceImpactModel(side="buy", order_size=2.0)

    impact = price_impact_estimate(model, metrics)

    assert impact is not None
    assert math.isclose(impact, 0.5 / 100.5, rel_tol=1e-15)


def test_price_impact_sell() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=5.0,
        ask_size=7.0,
    )
    model = PriceImpactModel(side="sell", order_size=2.0)

    impact = price_impact_estimate(model, metrics)

    assert impact is not None
    assert math.isclose(impact, 0.5 / 100.5, rel_tol=1e-15)


def test_price_impact_missing_depth_fails_closed() -> None:
    metrics = OrderBookMetrics(bid=100.0, ask=101.0)
    model = PriceImpactModel(side="buy", order_size=1.0)

    assert price_impact_estimate(model, metrics) is None


def test_price_impact_insufficient_depth_fails_closed() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=1.0,
        ask_size=1.0,
    )
    model = PriceImpactModel(side="buy", order_size=2.0)

    assert price_impact_estimate(model, metrics) is None


def test_price_impact_reverse_quotes_fail_closed() -> None:
    metrics = OrderBookMetrics(
        bid=105.0,
        ask=100.0,
        bid_size=5.0,
        ask_size=5.0,
    )
    model = PriceImpactModel(side="buy", order_size=1.0)

    assert price_impact_estimate(model, metrics) is None


def test_price_impact_deterministic() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=5.0,
        ask_size=5.0,
    )
    model = PriceImpactModel(side="buy", order_size=1.0)

    values = [price_impact_estimate(model, metrics) for _ in range(10)]
    assert all(value == values[0] for value in values)


def test_price_impact_wide_valid_not_clamped() -> None:
    metrics = OrderBookMetrics(
        bid=0.01,
        ask=1000.0,
        bid_size=10.0,
        ask_size=10.0,
    )
    model = PriceImpactModel(side="buy", order_size=1.0)

    impact = price_impact_estimate(model, metrics)

    assert impact is not None
    assert impact > 0.99
    assert impact < 1.0


def test_price_impact_zero_available_size_fails_closed() -> None:
    metrics = OrderBookMetrics(
        bid=100.0,
        ask=101.0,
        bid_size=0.0,
        ask_size=0.0,
    )
    model = PriceImpactModel(side="buy", order_size=1.0)

    assert price_impact_estimate(model, metrics) is None
