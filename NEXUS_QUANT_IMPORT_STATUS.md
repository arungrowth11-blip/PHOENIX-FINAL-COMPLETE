# NEXUS QUANT 0.2.2 — repository import and verification record

Date: 2026-12-26  
Target repository: `arungrowth11-blip/PHOENIX-FINAL-COMPLETE`  
Target directory: `nexus_quant/`  
Source archive: `NEXUS_QUANT_SOURCE_0.2.2.zip`  
Archive SHA-256: `94d2518c782c1a0c0eafb025693ce11c48713a2035d0be513b19a038471a1163`

## Source integrity and cleanup

- The supplied source ZIP passed its ZIP CRC/integrity check; archive SHA-256: `94d2518c782c1a0c0eafb025693ce11c48713a2035d0be513b19a038471a1163`.
- `nexus_quant/SOURCE_MANIFEST.sha256` contains 49 per-file SHA-256 entries covering every other file in the clean NEXUS tree. The manifest itself is excluded from its own hash list.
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
- Local container native exchange requests were blocked by DNS resolution/timeouts; this was separately checked on GitHub-hosted runners using the application's own adapters.
- GitHub public-data run `51944974688`: OKX adapter passed with 558 USDT linear swap markets and 79 confirmed bars for each of 4h/1h/30m. Binance returned HTTP 451 with an official restricted-location eligibility response; Bybit returned HTTP 403 with a CloudFront country block response.
- The same run's paper-only E2E created isolated accounts on all three venues. OKX completed a real-data scan of 1 symbol (0 candidates, correctly no entry); Binance and Bybit returned DATA_UNAVAILABLE. All results reported zero live orders and zero paper orders.
- The first E2E attempt had a shell pipeline that masked nonzero diagnostic exit codes. That was fixed with `pipefail`, both diagnostics are now always recorded, and a combined three-venue gate correctly returns failure when any venue is blocked. The latest corrected run is `51944974688` (failure by design due to the two venue access restrictions), not a pass.
- No data was substituted, no location restrictions were bypassed, and no orders were submitted.

## GitHub Actions gates

Repository-root workflows:
- `.github/workflows/nexus-quant-ci.yml`: Python 3.11, 3.12, 3.13 test matrix, compile, wheel/sdist build.
- `.github/workflows/nexus-quant-live-paper-e2e.yml`: independent live public-data validation for all three venues and real-data scan + isolated paper-account checks.

GitHub CI run `51945104546` passed on source commit `095dde4232d9b89d99293c1c3d8e19e650619477`: Python 3.11, 3.12 and 3.13 each reported 44 passed; wheel and sdist package build passed.
- Corrected real exchange + paper E2E run `51945104544` completed **failure** on the strict release gate: Binance HTTP 451 (official restricted-location eligibility response); Bybit HTTP 403 (CloudFront country block); OKX passed with 558 markets and 79 closed candles per 4h/1h/30m.
- The matching paper scan reported Binance and Bybit `DATA_UNAVAILABLE`; OKX `SCAN_COMPLETE` for 1 symbol with 0 candidates. All three paper accounts initialized, and zero live / zero paper orders were submitted.
- The E2E workflow now runs both diagnostics even after the first error, preserves exit codes with `pipefail`, and fails the combined gate unless every venue passes. No exchange restriction was bypassed.
- Because the requested three-venue public-data gate is not green, **no draft PR has been opened**. The clean source-import branch remains unmerged and isolated.

## Explicit non-production gates

This is a paper-trading research application, not a live-order execution product. It has no exchange order route or trading credentials. Do not enable live execution.

Not implemented/certified: authentication/RBAC/TLS/tenant isolation for remote use; exchange-specific minimum quantity/lot-size/price precision in paper fills; funding, maintenance margin and liquidation modelling; tested operational backup/restore and observability; strategy out-of-sample profitability. Dashboard remains loopback-only. No production deployment or profitability claim is made.
