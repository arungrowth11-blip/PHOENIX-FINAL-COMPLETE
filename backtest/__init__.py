"""Research-grade backtest primitives; fills occur at next confirmed bar open."""
from .engine import BacktestBar, BacktestEngine, BacktestIntent, BacktestResult

__all__ = ["BacktestBar", "BacktestEngine", "BacktestIntent", "BacktestResult"]
