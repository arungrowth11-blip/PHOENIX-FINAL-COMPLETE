# PHOENIX FINAL COMPLETE

PHOENIX is a research and paper-trading platform for USDT-margined perpetual futures. Its engineering priority is:

SURVIVAL -> CAPITAL PRESERVATION -> RISK CONTROL -> DATA INTEGRITY -> SYSTEM RELIABILITY -> EXECUTION QUALITY -> EDGE SURVIVAL -> PROFITABILITY

A no-trade / WAIT / UNKNOWN decision is valid and preferred over an unsupported trade.

## Current implementation

- Exchange public-market-data adapters for Bybit, Binance and OKX.
- Canonical candles, symbol mapping, universe ranking and exchange failover.
- OHLCV/ticker/open-interest validation and timestamp handling.
- Deterministic feature indicators and explicit 4h / 1h / 15m / 5m evidence.
- Three-state Gaussian HMM plus rule-based mapping to six operational regimes.
- Position sizing, fractional Kelly, drawdown and empirical CVaR gates.
- Explainable multi-timeframe trend/momentum signal candidates.
- Idempotent paper-only linear-contract ledger.
- Next-confirmed-bar-open backtest harness to avoid same-bar lookahead.

## Safety boundary

This release is paper-only. Live order submission is not implemented. The paper ledger does not yet model exchange margin, liquidation, funding, partial fills, or all exchange-specific contract rules. Backtest outputs are research diagnostics, not evidence of future profitability.

Do not connect exchange trading credentials. Do not deploy against production services. PHOENIX_PROTECTED_PATHS.txt is authoritative for protected host paths.

## Development

Python 3.11 is required.

Install with: python -m pip install -e ".[dev]"
Compile: python -m compileall -q core data exchange features liquidity microstructure models portfolio regime risk strategies execution backtest
Test: pytest -q
Audit: python scripts/vps_audit.py

## Release status

The repository branch is a development snapshot. A successful GitHub upload does not imply that the source is complete, tests pass, the strategy has a validated edge, or the system is production-ready. Review CI and the risk/security review before any deployment decision.


## Read-only decision scan

Run one public-market-data cycle with: python scripts/paper_scan.py --equity 10000 --symbols 5

It checks confirmed 4h/1h/15m/5m candles, explicit instrument metadata, authoritative USDT open interest, HMM/regime, multi-timeframe alignment, liquidity and risk gates. It emits CANDIDATE_ONLY or WAIT. It sends no live or paper orders. See docs/OPERATIONS.md for limits and remaining release gates.
