# NEXUS QUANT 0.2.2 — verification record

Date: 2026-12-26

## Local build evidence

- Python test suite: 44 passed.
- Python compile check: passed.
- Offline wheel build: passed.
- Wheel installation and import smoke: passed.
- ASGI health/dashboard/state/positions smoke checks: passed.
- Remote-bind security guard: passed.
- Source ZIP SHA-256: `94d2518c782c1a0c0eafb025693ce11c48713a2035d0be513b19a038471a1163`.
- Wheel SHA-256: `56028e392c3aa25e44e740114a2c4dbb0ca7a811bc0a9c7bcddc8107af676f7e`.

## PHOENIX reuse

Only suitable reliability concepts were ported: persistent peak-to-equity drawdown hard stop and exchange circuit breaker after three consecutive failures with a 300-second cooldown. NEXUS's SQLite paper ledger was retained because the older PHOENIX paper broker was in-memory and weaker for restart-safe accounting.

## Repository status

The branch is isolated from `main`, the PHOENIX backup branch and the older development branch. The manual archive transfer did not pass byte-exact SHA verification; its fragments and invalid CI workflow were removed. The 0.2.2 source bundle is supplied as a separate verified artifact, not as executable code in this repository. GitHub CI and PR checks are pending, not passed.

## External/runtime limitations

Outbound DNS/network access in the local test environment prevented live exchange endpoint verification. No deployment host was provisioned. Authentication/RBAC/TLS and tenant isolation for remote multi-user use are not implemented. No live order execution is available or enabled.

## Safety

Paper-only. Never enable live orders from this release. A candidate signal is not evidence of edge or future profitability.
