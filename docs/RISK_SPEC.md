# PHOENIX Risk Specification

Risk gates are evaluated before any paper order is constructed. Missing or insufficient evidence returns a blocked result.

## Controls in this branch

- risk/capital.py: risk-budget position sizing, notional cap and bounded fractional Kelly.
- risk/drawdown.py: peak-to-current equity drawdown stop.
- risk/cvar.py: empirical historical CVaR using decimal returns and minimum sample size.
- risk/gates.py: combines drawdown, CVaR and position-size checks.

## Important semantics

- Percent parameters use percentage points: 0.5 means 0.5%.
- CVaR needs at least 30 finite observations by default.
- A failed or unavailable risk gate produces quantity zero.
- Position size is a quantity of the base asset and is not a margin estimate.
- The paper ledger in this release does not model liquidation, maintenance margin, funding, borrow, exchange risk tiers or partial fills.

## Required future controls

Portfolio heat, correlation, volatility scaling, stress scenarios, gap/slippage stress, liquidity capacity, concentration limits, kill-switch governance and independent risk review must be integrated before any real-money consideration.
