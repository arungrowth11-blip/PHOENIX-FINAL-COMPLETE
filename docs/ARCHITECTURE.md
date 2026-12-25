# PHOENIX FINAL Architecture

## Operating hierarchy

1. SURVIVAL
2. CAPITAL PRESERVATION
3. RISK CONTROL
4. DATA INTEGRITY
5. SYSTEM RELIABILITY
6. EXECUTION QUALITY
7. EDGE SURVIVAL
8. PROFITABILITY

WAIT, CASH, NO TRADE and UNKNOWN are valid system outcomes.

## Current data-to-decision path

1. Exchange adapters retrieve public market data only.
2. Candle and ticker validators reject malformed, stale or incomplete evidence.
3. Universe ranking and exchange failover select eligible market-data sources.
4. Feature calculations use confirmed OHLCV candles.
5. Four-hour macro, one-hour trend, fifteen-minute signal and five-minute entry evidence are explicitly time ordered.
6. A three-state Gaussian HMM estimates hidden return states.
7. ADX, EMA slope and relative volatility rules map hidden states into CRISIS, HIGH_VOLATILITY, CHOP, MEAN_REVERSION, BREAKOUT or TREND.
8. Strategy emits a candidate signal only; it does not submit orders.
9. Drawdown, CVaR and capital sizing gates must approve a non-zero position size.
10. The paper broker applies configured fees and slippage with idempotent order IDs.
11. Backtests execute a decision only at the next bar open, never the same bar used to form the decision.

## Explicit non-goals in this release

- Live order submission.
- Exchange private endpoints or credential storage.
- Production deployment or service orchestration.
- Exchange margin, liquidation and funding model.
- Claims of profitable edge without out-of-sample and walk-forward evidence.
- Mobile/web UI and Telegram operations.

These are separate engineering milestones and must not be represented as implemented.
