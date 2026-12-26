# NEXUS QUANT — Engineering Roadmap

This roadmap is ordered by risk reduction, not by feature count. A phase is complete only when its evidence is recorded in `docs/VERIFICATION.md`.

## P0 — Live-data adapter correctness
- Obtain native runtime responses from Binance USD-M, Bybit V5 Linear and OKX USDT swaps.
- Store sanitized response-shape fixtures (without secrets) for adapter parity tests.
- Verify symbol metadata, 24h quote-volume units, quote timestamps, bid/ask, candle order, candle confirmation and rate-limit headers per venue.
- Test failover under timeout, 403/451, 429, 5xx, malformed JSON and stale timestamps.

## P1 — Canonical market data and scanner resilience
- Strengthen schema/versioned validation and exchange clock-skew controls.
- Verify no cross-venue series mixing, duplicate scan acceptance, stale candidate reuse or hidden fallback to test data.
- Add deterministic replay of captured real candles, including corrupted and partial-data cases.

## P2 — Derivatives accounting fidelity
- Implement exchange contract specifications, lot/tick/min-notional constraints.
- Model funding payments by timestamp and sign, maker/taker fee schedules, spread and size-dependent market impact.
- Implement isolated-margin maintenance tiers, liquidation prices and liquidation events before any leverage above 1x is simulated.
- Add portfolio correlation/sector concentration, gross/net exposure and aggregate stress loss controls.

## P3 — Strategy evidence
- Run chronological walk-forward and untouched out-of-sample evaluations.
- Include fees, slippage, funding, delisted instruments, survivorship bias, missing data and realistic execution constraints.
- Report return, volatility, max drawdown, profit factor, expectancy, tail loss, turnover and confidence intervals.
- Keep a strategy in research state when results are negative, unstable or statistically weak.

## P4 — Multi-user security
- Implement authentication, role-based permissions, per-user/tenant data isolation, CSRF/session protections, secure cookies, TLS and rate limiting.
- Add immutable audit trails, key rotation, backup/restore tests, security scanning and incident response procedures.
- Keep remote binding disabled until this phase is independently verified.

## P5 — Operational reliability
- Add structured logs, metrics, tracing, dependency health, clock-drift monitoring, durable alerting and restart recovery.
- Test database migration, backup/restore, disk-full behaviour, process kill/restart and exchange outage recovery.
- Add documented SLOs, runbooks and incident drills.

## P6 — Explicit live-trading gate
- This is not included in v0.2.2 and is not implied by any prior phase passing.
- Requires separate explicit user approval, security review, exchange-specific order validation, idempotent order state, reconciliation, kill switch, rate/risk limits and a long-duration shadow-paper record.
