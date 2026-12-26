# NEXUS QUANT — integrated paper-trading application

This directory contains the versioned NEXUS QUANT source distribution and its checksum. The application is isolated from the legacy PHOENIX implementation; the PHOENIX source backup and the existing PHOENIX research PR are not modified by this branch.

## Source
- `NEXUS_QUANT_SOURCE_0.2.1.tar.gz` — complete Python source, dashboard assets, documentation, tests, and workflows.
- `SHA256SUMS.txt` — integrity checksum for the archive.

The source archive deliberately excludes local SQLite runtime state, Python bytecode, and pytest cache. Its project root is `nexus_quant/`.

## Local run (Python 3.11+)
1. Extract the source archive.
2. Open the extracted `nexus_quant/` directory.
3. Create a virtual environment and install `python -m pip install -e '.[dev]'`.
4. Start with `python -m app.main`.
5. Open `http://127.0.0.1:8080`.

## Safety and release status
Paper-only. Public market-data adapters are read-only; the current build has no live order placement or exchange account credential workflow. The dashboard defaults to loopback binding and remote access is blocked pending authentication, authorization, TLS, and tenant isolation. A candidate signal is not a trade recommendation or proof of profitability.

The source passed 38 tests locally on Python 3.13.5 during packaging. GitHub Actions matrix verification will run for Python 3.11, 3.12, and 3.13 after this branch's pull request is opened. External exchange connectivity from the application runtime has not been validated in this environment; diagnostics must fail closed when network access is blocked.
