# PHOENIX reuse audit for NEXUS QUANT 0.2.2

Reviewed repository: `arungrowth11-blip/PHOENIX-FINAL-COMPLETE`

Reviewed references:
- `main` at `118d16a59918527645309a5f1497ec8f9fb152ad` (README only).
- `phoenix-source-backup-2026-12-25` at `2714382630815c08f0e7750d581d56f8ccc4ce2b`.
- `phoenix-world-class-engine-2026-12-25` at `a5045a4e16ea85d2861a599a5be31e917ece9bb3`.

## Reuse decisions

1. **Peak-to-equity drawdown gate:** adapted from PHOENIX `risk/drawdown.py`. NEXUS now persists peak equity in SQLite and blocks new paper positions once the configured drawdown threshold is reached. Existing positions are not force-liquidated by this gate; the control prevents additional risk and is visible in the account snapshot.
2. **Exchange circuit breaker:** adapted from PHOENIX's documented three-consecutive-final-failure / 300-second cooldown behavior. NEXUS tracks final per-exchange scan failures and resets that exchange after a successful scan. Adapter retries are not counted as separate failures.
3. **Market-data validation:** PHOENIX `data/validator.py` and NEXUS `app/market_data/validation.py` both reject malformed candles, invalid OHLC envelopes, duplicate/out-of-order timestamps and incomplete data. NEXUS already has stronger interval alignment, gap, completed-candle and freshness checks for its 4h/1h/30m contract, so PHOENIX validator code was not copied.
4. **Paper broker:** PHOENIX `execution/paper.py` is in-memory and explicitly excludes persistent margin/funding/liquidation modeling. NEXUS's SQLite ledger, idempotent position identifiers, costs, mark/stop/target handling and risk limits are better suited to this application; no replacement was made.
5. **Exchange adapters:** PHOENIX adapters provide additional weighted rate-limit/retry ideas, but their canonical schema/timeframes differ. NEXUS adapters are retained to avoid a risky mixed-schema refactor. NEXUS already has bounded retries, jitter, timeouts and per-request concurrency limits.
6. **Strategy/timeframes:** PHOENIX's 4h/1h/15m/5m signal contract differs from NEXUS's confirmed 4h/1h/30m data contract. It was not merged.

## Main/backup treatment

The `main` branch contributes no application code beyond the repository README. The PHOENIX source backup remains unchanged. NEXUS stays isolated under its own directory/branch. PHOENIX source modules are not imported at runtime; only the two small risk/resilience concepts above were adapted and retested in NEXUS.
