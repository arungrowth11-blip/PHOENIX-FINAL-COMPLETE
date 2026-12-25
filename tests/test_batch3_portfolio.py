# PHOENIX FINAL COMPLETE | FILE: tests/test_batch3_portfolio.py
# VERIFIED: fully implemented — zero TODO, zero pass, zero truncation
# AGENTS: portfolio consumers; portfolio regression tests
# EVENTS: published=[] consumed=[]
# TABLES: none
# ---------------------------------------------------------------------------

"""Batch-3 Foundation Pass D tests for PHOENIX portfolio tracking."""

from __future__ import annotations

import dataclasses
import math

import pytest

from portfolio import PortfolioState, Position, portfolio_metrics


def test_position_valid() -> None:
    position = Position(
        symbol="BTCUSDT",
        side="long",
        quantity=2.0,
        entry_price=100.0,
        mark_price=110.0,
        unrealized_pnl=20.0,
    )

    assert position.symbol == "BTCUSDT"
    assert position.side == "long"
    assert position.quantity == 2.0
    assert position.entry_price == 100.0
    assert position.mark_price == 110.0
    assert position.unrealized_pnl == 20.0


def test_position_immutable() -> None:
    position = Position(
        symbol="BTCUSDT",
        side="long",
        quantity=1.0,
        entry_price=100.0,
    )

    with pytest.raises(dataclasses.FrozenInstanceError):
        position.quantity = 2.0  # type: ignore[misc]


@pytest.mark.parametrize("side", ["hold", "", "BUY", "SELL"])
def test_invalid_position_side_rejected(side: str) -> None:
    with pytest.raises(ValueError):
        Position(
            symbol="BTCUSDT",
            side=side,  # type: ignore[arg-type]
            quantity=1.0,
            entry_price=100.0,
        )


@pytest.mark.parametrize(
    "quantity",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_position_quantity_rejected(quantity: float) -> None:
    with pytest.raises(ValueError):
        Position(
            symbol="BTCUSDT",
            side="long",
            quantity=quantity,
            entry_price=100.0,
        )


@pytest.mark.parametrize(
    "entry_price",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_position_entry_price_rejected(entry_price: float) -> None:
    with pytest.raises(ValueError):
        Position(
            symbol="BTCUSDT",
            side="long",
            quantity=1.0,
            entry_price=entry_price,
        )


@pytest.mark.parametrize(
    "field",
    ["mark_price", "leverage"],
)
def test_invalid_optional_positive_position_values_rejected(
    field: str,
) -> None:
    kwargs = {
        "symbol": "BTCUSDT",
        "side": "long",
        "quantity": 1.0,
        "entry_price": 100.0,
    }

    kwargs[field] = 0.0
    with pytest.raises(ValueError):
        Position(**kwargs)  # type: ignore[arg-type]

    kwargs[field] = float("nan")
    with pytest.raises(ValueError):
        Position(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value",
    [float("nan"), float("inf"), float("-inf")],
)
def test_invalid_unrealized_pnl_rejected(value: float) -> None:
    with pytest.raises(ValueError):
        Position(
            symbol="BTCUSDT",
            side="long",
            quantity=1.0,
            entry_price=100.0,
            unrealized_pnl=value,
        )


def test_portfolio_state_valid() -> None:
    position = Position(
        symbol="BTCUSDT",
        side="long",
        quantity=1.0,
        entry_price=100.0,
    )

    state = PortfolioState(
        equity=10_000.0,
        positions=(position,),
    )

    assert state.equity == 10_000.0
    assert state.positions == (position,)


def test_portfolio_state_immutable() -> None:
    state = PortfolioState(equity=10_000.0)

    with pytest.raises(dataclasses.FrozenInstanceError):
        state.equity = 9_000.0  # type: ignore[misc]


@pytest.mark.parametrize(
    "equity",
    [-1.0, float("nan"), float("inf"), float("-inf")],
)
def test_invalid_equity_rejected(equity: float) -> None:
    with pytest.raises(ValueError):
        PortfolioState(equity=equity)


def test_naive_timestamp_rejected() -> None:
    from datetime import datetime

    with pytest.raises(ValueError):
        PortfolioState(
            equity=10_000.0,
            timestamp=datetime(2026, 9, 26, 12, 0, 0),
        )


def test_non_utc_timestamp_rejected() -> None:
    from datetime import datetime, timezone, timedelta

    with pytest.raises(ValueError):
        PortfolioState(
            equity=10_000.0,
            timestamp=datetime(
                2026,
                9,
                26,
                12,
                0,
                tzinfo=timezone(timedelta(hours=5, minutes=30)),
            ),
        )


def test_positions_must_be_tuple() -> None:
    position = Position(
        symbol="BTCUSDT",
        side="long",
        quantity=1.0,
        entry_price=100.0,
    )

    with pytest.raises(TypeError):
        PortfolioState(
            equity=10_000.0,
            positions=[position],  # type: ignore[arg-type]
        )


def test_positions_must_contain_position_instances() -> None:
    with pytest.raises(TypeError):
        PortfolioState(
            equity=10_000.0,
            positions=(object(),),  # type: ignore[arg-type]
        )


def test_duplicate_position_symbols_rejected() -> None:
    first = Position(
        symbol="BTCUSDT",
        side="long",
        quantity=1.0,
        entry_price=100.0,
    )
    second = Position(
        symbol="BTCUSDT",
        side="short",
        quantity=1.0,
        entry_price=100.0,
    )

    with pytest.raises(ValueError):
        PortfolioState(
            equity=10_000.0,
            positions=(first, second),
        )


def test_portfolio_metrics_valid() -> None:
    state = PortfolioState(
        equity=10_000.0,
        positions=(
            Position(
                symbol="BTCUSDT",
                side="long",
                quantity=2.0,
                entry_price=100.0,
                mark_price=110.0,
                unrealized_pnl=20.0,
            ),
            Position(
                symbol="ETHUSDT",
                side="short",
                quantity=3.0,
                entry_price=50.0,
                mark_price=40.0,
                unrealized_pnl=30.0,
            ),
        ),
    )

    metrics = portfolio_metrics(state)

    assert metrics is not None
    assert metrics.position_count == 2
    assert math.isclose(metrics.long_notional or 0.0, 220.0)
    assert math.isclose(metrics.short_notional or 0.0, 120.0)
    assert math.isclose(metrics.gross_notional or 0.0, 340.0)
    assert math.isclose(metrics.net_notional or 0.0, 100.0)
    assert math.isclose(metrics.gross_exposure_pct or 0.0, 3.4)
    assert math.isclose(metrics.net_exposure_pct or 0.0, 1.0)
    assert math.isclose(metrics.unrealized_pnl or 0.0, 50.0)
    assert math.isclose(metrics.unrealized_pnl_pct or 0.0, 0.5)


def test_portfolio_metrics_missing_mark_fails_closed() -> None:
    state = PortfolioState(
        equity=10_000.0,
        positions=(
            Position(
                symbol="BTCUSDT",
                side="long",
                quantity=1.0,
                entry_price=100.0,
            ),
        ),
    )

    metrics = portfolio_metrics(state)

    assert metrics is not None
    assert metrics.long_notional is None
    assert metrics.short_notional is None
    assert metrics.gross_notional is None
    assert metrics.net_notional is None
    assert metrics.gross_exposure_pct is None
    assert metrics.net_exposure_pct is None
    assert metrics.unrealized_pnl is None
    assert metrics.unrealized_pnl_pct is None


def test_portfolio_metrics_missing_pnl_fails_closed() -> None:
    state = PortfolioState(
        equity=10_000.0,
        positions=(
            Position(
                symbol="BTCUSDT",
                side="long",
                quantity=1.0,
                entry_price=100.0,
                mark_price=110.0,
            ),
        ),
    )

    metrics = portfolio_metrics(state)

    assert metrics is not None
    assert math.isclose(metrics.gross_notional or 0.0, 110.0)
    assert math.isclose(metrics.gross_exposure_pct or 0.0, 1.1)
    assert metrics.unrealized_pnl is None
    assert metrics.unrealized_pnl_pct is None


def test_portfolio_metrics_empty_portfolio() -> None:
    metrics = portfolio_metrics(PortfolioState(equity=10_000.0))

    assert metrics is not None
    assert metrics.position_count == 0
    assert metrics.long_notional == 0.0
    assert metrics.short_notional == 0.0
    assert metrics.gross_notional == 0.0
    assert metrics.net_notional == 0.0
    assert metrics.gross_exposure_pct == 0.0
    assert metrics.net_exposure_pct == 0.0
    assert metrics.unrealized_pnl == 0.0
    assert metrics.unrealized_pnl_pct == 0.0


def test_portfolio_metrics_zero_equity() -> None:
    state = PortfolioState(
        equity=0.0,
        positions=(
            Position(
                symbol="BTCUSDT",
                side="long",
                quantity=1.0,
                entry_price=100.0,
                mark_price=110.0,
                unrealized_pnl=20.0,
            ),
        ),
    )

    metrics = portfolio_metrics(state)

    assert metrics is not None
    assert metrics.gross_notional == 110.0
    assert metrics.net_notional == 110.0
    assert metrics.gross_exposure_pct is None
    assert metrics.net_exposure_pct is None
    assert metrics.unrealized_pnl == 20.0
    assert metrics.unrealized_pnl_pct is None


def test_portfolio_metrics_deterministic() -> None:
    state = PortfolioState(
        equity=10_000.0,
        positions=(
            Position(
                symbol="BTCUSDT",
                side="long",
                quantity=2.0,
                entry_price=100.0,
                mark_price=110.0,
                unrealized_pnl=20.0,
            ),
        ),
    )

    values = [portfolio_metrics(state) for _ in range(10)]

    assert all(value == values[0] for value in values)
