# Release notes — NEXUS QUANT 0.2.2

- Added SQLite-persisted peak-equity tracking and a configurable drawdown hard stop for new paper positions (`MAX_DRAWDOWN_PCT`, default 8%).
- Added per-exchange circuit breakers: three final scan failures pause that venue for 300 seconds; a successful scan resets only that venue.
- Added automatic paper mark/stop/target refresh every 30 seconds while paper positions are open. A missing/stale/crossed quote is not used to invent a fill; the previous mark is retained.
- Reused selected PHOENIX risk/resilience concepts without copying legacy execution code or mixing the incompatible 4h/1h/15m/5m strategy contract. See `PHOENIX_INTEGRATION_AUDIT.md`.
- Retained loopback-only dashboard binding and no exchange order routes.
- Test suite expanded from 38 to 44 tests.
