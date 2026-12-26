# Derivatives accounting boundary — NEXUS 0.3.0

## Supported product

The calculation library currently supports linear, USDT-settled perpetual contracts only. Inverse, quanto, options, portfolio margin and cross-margin offsets are rejected rather than approximated.

## Contract units

A derivative order quantity is expressed in exchange contracts/lots, not assumed to be base-asset units. Every instrument must supply its verified base units per contract, price tick, quantity step, minimum quantity, minimum notional and source timestamp. In particular, OKX linear swap notional uses contracts × ctVal (base currency) × price. Quantities are rounded down to the exchange lot step using Decimal arithmetic; prices are rounded directionally to the instrument tick.

## Funding

A positive funding rate means a long pays and a short receives. Funding cashflow is calculated from contract notional at the funding-time mark. Historical funding replay requires a mark price for every funding timestamp. Missing mark data is a hard error; the engine does not use the current mark as a historical substitute.

## Isolated maintenance margin and liquidation

A position must be assigned an exchange-published maintenance tier. Tier selection is by notional ceiling. The isolated linear liquidation estimate includes initial margin, signed unrealised PnL, accumulated funding, maintenance deduction and an estimated close fee. This is a transparent calculation model, not an exact emulation of an exchange matching/liquidation engine.

Cross-margin is not represented by the isolated formula. Cross-margin requires a complete account portfolio, haircuts, collateral eligibility, other positions and liabilities, and exchange account-specific risk tiers. It is explicitly unsupported.

## Exchange data availability

- Bybit publishes instrument quantity/price constraints and public risk-limit tiers.
- OKX publishes instrument tickSz/lotSz/minSz/ctVal and public position tiers.
- Binance USD-M publishes contract filters and public premium-index funding data. Its leverage-bracket maintenance-tier endpoint is authenticated USER_DATA; it must be queried using a read-only API key or provided as a verified, timestamped tier schedule. No maintenance tier is invented when that authenticated data is unavailable.

## Release requirement

No paper position may use a generic 1-contract=1-base shortcut where the exchange spec is absent. A venue/instrument may be enabled for derivative paper simulation only when its contract spec and complete tier schedule are present, fresh and source-attributed.
