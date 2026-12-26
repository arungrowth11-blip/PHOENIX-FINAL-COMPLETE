# NEXUS QUANT 0.2.1 — repository integration record

- Integrated as a single isolated application package under `nexus_quant/`.
- Source archive is the canonical payload for this commit; it contains 62 entries and excludes generated SQLite state, Python bytecode, and test caches.
- The PHOENIX backup branch, PHOENIX development branch, existing draft PR #2, and default `main` branch are left untouched.
- Local verification on 2026-12-26: Python 3.13.5, `pytest -q`: 38 passed.
- Source/package checks: source manifest and package metadata reviewed; source scan found no embedded API keys or private-key blocks.
- GitHub Actions: a path-scoped CI workflow has been added. It runs the test suite and builds the package on Python 3.11, 3.12, and 3.13; CI results are pending the GitHub run.
- No live exchange connection, production deployment, or profitability has been claimed. The runtime used for local tests did not establish direct public exchange connectivity.
- Execution boundary: paper only; no real order pathway. Do not enable live trading in this release.
