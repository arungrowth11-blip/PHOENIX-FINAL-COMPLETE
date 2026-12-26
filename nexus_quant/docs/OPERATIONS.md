# Operations and risk notes

## Runtime boundary

- Python 3.11+; default bind is `127.0.0.1`.
- Public unauthenticated market-data endpoints only.
- No exchange credentials, signing code, order endpoints or withdrawal endpoints are present.
- The app has no authentication or multi-user authorization. Keep it on localhost or behind a separately secured private access layer; do not bind it to a public interface as-is.
- SQLite uses WAL mode and a persisted paper ledger. Back up the database before manual file operations.

## Scanner behaviour

1. Exchanges are attempted in the configured priority order.
2. Each scan uses one exchange only; candle series are never blended between venues.
3. Only live USDT linear perpetual instruments are eligible.
4. Ticker timestamps must be present and fresh. Quote bid/ask must be non-crossed.
5. Confirmed 4H/1H/30m bars must pass common timestamp, OHLC, spacing and staleness validation.
6. If an exchange has no valid symbol data, the scanner fails over. If all providers fail, status is `DATA_UNAVAILABLE` and there are no decisions.

## Paper portfolio

- Default reference equity: 10,000 USDT.
- Default max risk per idea: 0.50% of current equity.
- Default daily loss stop: 2.00% of the persisted UTC-day starting equity snapshot.
- Default max notional per position: 10% of equity.
- Default maximum total portfolio stop-risk: 1.50% of initial reference equity.
- Default max open positions: 5.
- Default maximum simulated leverage: 1x.
- Entry/exit fee and adverse-slippage estimates are deducted from simulated PnL and included in conservative pre-trade risk sizing.
- Paper opening requires a recent completed scan, a currently tradable market, fresh timestamped bid/ask, and a current market price within the configured drift threshold from the signal reference price.
- Stops and targets are simulated by the mark endpoint using executable bid/ask. The app does not place exchange orders or guarantee stop execution.

## Explicitly unmodelled in v0.2.2

Funding cashflows, maintenance-margin tiers, liquidation price/engine, exchange quantity/price filters, maker/taker account-specific fee tiers, cross-margin offsets, correlation-aware portfolio risk, partial fills, order-book depth impact, outages during an exit, authentication/RBAC, and deployment observability are not implemented. The paper portfolio is therefore a conservative research simulator, not an exchange-faithful derivatives clearing model.

## Production acceptance gates

Before any live deployment discussion, require: (1) native application connectivity to every intended exchange from the target host; (2) adapter parity tests against captured live responses; (3) multi-day paper run with immutable logs; (4) walk-forward and out-of-sample backtests including fees/funding/slippage; (5) full derivatives margin/liquidation model; (6) auth, TLS, secret management, monitoring, backup/restore and incident playbooks. Live order routing remains intentionally absent.

## v0.2.2 risk and paper monitoring

- `MAX_DRAWDOWN_PCT=8.0` persists peak paper equity in SQLite and blocks new paper entries at/above the limit.
- `PAPER_MARK_INTERVAL_SECONDS=30` refreshes open paper positions automatically. The worker fetches the public market universe once per exchange per cycle, then updates positions only when ticker time and two-sided quotes are fresh and valid.
- An exchange that fails three final scan attempts is skipped for 300 seconds; other venues remain eligible.
- Marking may fail during network outages; the application preserves the last known mark and records a failed refresh rather than fabricating a fill.
