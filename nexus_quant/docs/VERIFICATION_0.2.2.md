# NEXUS QUANT 0.2.2 — verification record

Date: 2026-12-26
Operating mode: public read-only market data + persistent paper trading only.

## Tests and build checks

- Python 3.13.5: `python -m pytest -q` — **44 passed**.
- `python -m compileall -q app tests scripts` — passed.
- Offline wheel build: `python -m pip wheel --no-deps --no-build-isolation -w dist .` — passed.
- Installed wheel import and package metadata (`nexus-quant==0.2.2`) — passed.
- ASGI smoke: `/api/health`, dashboard `/`, `/api/state`, paper account, paper positions — HTTP 200.
- Health endpoint reports `PAPER_ONLY`, `live_trading=false`, `exchange_order_routes=false`.
- Remote bind test: `HOST=0.0.0.0` rejected before serving requests — passed.
- Risk regressions: persistent daily equity baseline, peak drawdown tracking, daily-loss and drawdown entry locks — passed.
- Resilience regressions: 3 final exchange scan failures open a 300-second per-exchange circuit; success resets it — passed.
- Paper mark refresh test: a fresh market quote triggered a simulated stop and closed the paper position — passed.

## External verification limits

The in-container public endpoint check on 2026-12-26 could not establish direct reachability to Binance, Bybit or OKX: Binance/OKX requests timed out and Bybit DNS resolution failed. No exchange credentials were used and no orders were sent. Exchange adapters' parsing/validation behavior is covered by tests, but live data connectivity from the eventual deployment host remains unverified.

The GitHub Actions matrix for Python 3.11/3.12/3.13 is configured separately; it must actually complete green before claiming that matrix passed.

## Not certified

- Live execution or real orders (not implemented).
- Multi-user/public deployment; authentication, authorization, TLS, tenant isolation and operational secret management remain incomplete.
- Funding, maintenance margin, liquidation and exchange-specific min quantity/lot-size simulation are incomplete.
- Strategy profitability, performance under realistic out-of-sample costs, or scale.

This is a paper-trading research build, not a production exchange execution system or a promise of profit.
