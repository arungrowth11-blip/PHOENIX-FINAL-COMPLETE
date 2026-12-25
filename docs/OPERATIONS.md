# PHOENIX read-only scan runbook

## Run

From the repository root:

    python -m pip install -e ".[dev]"
    python scripts/paper_scan.py --equity 10000 --symbols 5

The scan uses public GET market-data endpoints only. Do not add exchange trading credentials.

## Execution boundary

- No live orders are sent.
- No paper orders are submitted by this scanner.
- Both order counters are always zero.
- A CANDIDATE_ONLY result is a research signal, not an order or proof of profitability.
- The existing PaperBroker remains isolated to tests/backtests and is not imported by this runtime.

## Fail-closed data and decision checks

The scanner requires explicit tradable USDT-perpetual instrument metadata, 24-hour USDT quote volume, authoritative USDT open interest (never inferred from native OI), fresh ticker timestamps, trusted exchange server time, continuous confirmed candles for 4h/1h/15m/5m, a converged HMM, explicit regime classification, four-timeframe alignment, valid best bid/ask, and passing risk gates. Missing/stale/ambiguous data results in WAIT or DATA_UNAVAILABLE.

The CVaR input is a historical underlying-market-return proxy, not validated strategy-equity returns. Drawdown is checked against the scan's reference equity, not a persistent account history. These are declared limitations.

## Remaining release gates

This is a read-only decision engine, not a production execution app. It has no dashboard/mobile UI, persistent paper portfolio, automatic stop/target management, funding/margin/liquidation model, cross-symbol portfolio heat, or verified original-VPS-source parity. Do not enable live trading.
