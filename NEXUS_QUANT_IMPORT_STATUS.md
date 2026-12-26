# NEXUS QUANT 0.2.2 — repository import and verification record

Date: 2026-12-26  
Target repository: `arungrowth11-blip/PHOENIX-FINAL-COMPLETE`  
Target directory: `nexus_quant/`  
Source archive: `NEXUS_QUANT_SOURCE_0.2.2.zip`  
Archive SHA-256: `94d2518c782c1a0c0eafb025693ce11c48713a2035d0be513b19a038471a1163`

## Source integrity and cleanup

- The supplied source ZIP passed its ZIP CRC/integrity check.
- A per-file SHA-256 manifest is included at `nexus_quant/SOURCE_MANIFEST.sha256`.
- The adapter diagnostic requires Binance, Bybit and OKX each to validate live public market metadata and confirmed candles.
- `nexus_quant/scripts/paper_e2e_check.py` performs real public-data scans independently per venue and initializes isolated temporary SQLite paper accounts. It asserts no live or paper orders are submitted.
- Excluded the archived `nexus_quant/data/nexus_quant.sqlite3` runtime database. The application creates its own database on startup.
- Excluded bytecode, `__pycache__`, `.pytest_cache`, build/dist and generated/runtime files.
- The archive's nested `.github` folder was moved to repository-root workflow configuration.
- The PHOENIX source backup is the parent of the import branch and is not modified by the import commit.

## PHOENIX reliability reuse

1. Persistent peak-equity drawdown protection in `nexus_quant/app/paper/portfolio.py`.
2. Per-exchange circuit breaker in `nexus_quant/app/exchange/resilience.py`: three final consecutive scan failures trigger a 300-second cooldown; success resets that venue.

PHOENIX exchange/strategy modules were not imported at runtime because their market-data and timeframe contracts differ. The original PHOENIX backup and development branch remain separate.

## Local verification performed

- Python 3.13.5: 44 tests passed.
- Python compile check passed.
- Offline wheel build, installation and import smoke passed.
- Source ZIP SHA-256 and CRC verified.
- Native live public-data diagnostics were blocked in this build environment by DNS resolution/timeouts for all three exchange hosts.
- Real-data paper E2E initialized local accounts but all exchange scans returned DATA_UNAVAILABLE under the same outbound network restriction. No orders were submitted.

## GitHub Actions gates

Repository-root workflows:
- `.github/workflows/nexus-quant-ci.yml`: Python 3.11, 3.12, 3.13 test matrix, compile, wheel/sdist build.
- `.github/workflows/nexus-quant-live-paper-e2e.yml`: independent live public-data validation for all three venues and real-data scan + isolated paper-account checks.

These gates must complete successfully before release-candidate verification or a draft PR.

## Explicit non-production gates

This is a paper-trading research application, not a live-order execution product. It has no exchange order route or trading credentials. Do not enable live execution.

Not implemented/certified: authentication/RBAC/TLS/tenant isolation for remote use; exchange-specific minimum quantity/lot-size/price precision in paper fills; funding, maintenance margin and liquidation modelling; tested operational backup/restore and observability; strategy out-of-sample profitability. Dashboard remains loopback-only. No production deployment or profitability claim is made.
