"""Event-driven backtest harness with next-bar-open fills and no lookahead."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Literal, Sequence

from execution.paper import PaperBroker, PaperFill, PaperOrder


@dataclass(frozen=True, slots=True)
class BacktestBar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    confirmed: bool = True

    def __post_init__(self) -> None:
        values = (self.open, self.high, self.low, self.close, self.volume)
        if not self.symbol.strip() or not all(math.isfinite(v) for v in values):
            raise ValueError("bar fields must be finite and symbol non-empty")
        if min(self.open, self.high, self.low, self.close) <= 0 or self.volume < 0:
            raise ValueError("invalid OHLCV values")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close) or self.high < self.low:
            raise ValueError("impossible OHLC relationship")
        if not self.confirmed:
            raise ValueError("backtest accepts confirmed bars only")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timezone.utc.utcoffset(self.timestamp):
            raise ValueError("bar timestamp must be UTC")


@dataclass(frozen=True, slots=True)
class BacktestIntent:
    side: Literal["buy", "sell"]
    quantity: float

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell") or not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("invalid backtest order intent")


@dataclass(frozen=True, slots=True)
class BacktestResult:
    fills: tuple[PaperFill, ...]
    equity_curve: tuple[tuple[datetime, float], ...]
    final_equity: float
    max_drawdown_pct: float


StrategyFunction = Callable[[tuple[BacktestBar, ...]], BacktestIntent | None]


class BacktestEngine:
    """Call strategy on history through bar i; execute only at bar i+1 open."""

    def __init__(self, starting_equity: float, fee_rate: float = 0.0004, slippage_bps: float = 1.0):
        self.starting_equity = starting_equity
        self.fee_rate = fee_rate
        self.slippage_bps = slippage_bps

    def run(self, bars: Sequence[BacktestBar], strategy: StrategyFunction) -> BacktestResult:
        if len(bars) < 2:
            raise ValueError("at least two bars are required")
        symbols = {bar.symbol for bar in bars}
        timestamps = [bar.timestamp for bar in bars]
        if len(symbols) != 1 or timestamps != sorted(timestamps) or len(set(timestamps)) != len(timestamps):
            raise ValueError("bars must be one symbol in strictly increasing time order")

        broker = PaperBroker(self.starting_equity, self.fee_rate, self.slippage_bps)
        curve: list[tuple[datetime, float]] = [(bars[0].timestamp, self.starting_equity)]
        for index in range(len(bars) - 1):
            history = tuple(bars[: index + 1])
            intent = strategy(history)
            fill_bar = bars[index + 1]
            if intent is not None:
                order = PaperOrder(
                    order_id=f"bt-{index}-{fill_bar.timestamp.isoformat()}",
                    symbol=fill_bar.symbol,
                    side=intent.side,
                    quantity=intent.quantity,
                    reference_price=fill_bar.open,
                    timestamp=fill_bar.timestamp,
                )
                broker.submit(order)
            equity = broker.mark_to_market({fill_bar.symbol: fill_bar.close})
            if equity is None:
                raise RuntimeError("mark-to-market evidence unavailable")
            curve.append((fill_bar.timestamp, equity))

        peak = self.starting_equity
        max_dd = 0.0
        for _, equity in curve:
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak * 100.0)
        return BacktestResult(tuple(broker.fills), tuple(curve), curve[-1][1], max_dd)
