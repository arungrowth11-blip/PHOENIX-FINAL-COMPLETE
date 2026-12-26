# NEXUS QUANT 0.2.2 — integrated paper-trading release candidate

This GitHub directory is a project status/documentation area only. The executable 0.2.2 source bundle is supplied separately as `NEXUS_QUANT_SOURCE_0.2.2.zip`; it is **not yet byte-exactly imported into this repository**. Do not attempt to run code from this directory.

## Verified local artifacts

- Source bundle: `NEXUS_QUANT_SOURCE_0.2.2.zip`
- SHA-256: `94d2518c782c1a0c0eafb025693ce11c48713a2035d0be513b19a038471a1163`
- Wheel: `NEXUS_QUANT_0.2.2-py3-none-any.whl`
- Wheel SHA-256: `56028e392c3aa25e44e740114a2c4dbb0ca7a811bc0a9c7bcddc8107af676f7e`

## Included engineering controls

- Read-only public market-data adapters for Binance Futures, Bybit and OKX.
- Persistent SQLite paper ledger.
- Risk sizing, daily loss and portfolio heat gates.
- Persistent peak-equity drawdown hard stop (default 8%).
- Exchange-wise circuit breaker: three consecutive request failures trigger a 300-second cooldown.
- Dashboard defaults to loopback binding; remote exposure remains blocked pending authentication/RBAC/TLS/tenant isolation.
- Paper-only operation. There is no live order path in this release.

## Verification (local build environment)

- 44/44 automated tests passed.
- Python compile check passed.
- Offline wheel build, installation and import smoke passed.
- ASGI dashboard/API smoke checks passed.
- Public bind security guard passed.

The runtime used for these tests could not resolve/reach external exchange endpoints. Consequently app-native live connectivity is **not verified**. This release makes no claim of profitability, production deployment, public multi-user security, or million-user scale.

## Repository gate

The PHOENIX source backup and development branches are preserved. An attempted manual import was not checksum-clean and all incomplete transfer fragments have been removed. No GitHub CI run or PR is claimed as passing. Keep this status branch isolated; do not merge it to `main` or enable live trading until a clean source import and the remaining independent deployment/security checks are complete.
