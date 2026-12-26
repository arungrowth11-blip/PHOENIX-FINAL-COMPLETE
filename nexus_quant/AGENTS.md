# NEXUS QUANT — Engineering Rules

These rules are persistent project requirements for every future change.

## Project isolation
- NEXUS QUANT is a standalone application. Do not import, copy, patch, deploy, or otherwise modify PHOENIX, ApexQuant, crypto_bot, MovieBox, or unrelated production services as part of NEXUS work.
- Keep all NEXUS application logic inside this project. Preserve the separation between exchange adapters, canonical market data, strategy, scanner, paper accounting, API and UI.
- Prefer small, reviewable pull requests with one coherent engineering objective. Never force-push shared branches or merge a pull request without explicit user instruction.

## Zero-cost constraint
- The total additional setup and operating budget is INR 0.
- Do not enable paid APIs, market-data subscriptions, cloud GPU, paid CI runners, paid hosting, paid databases, or metered automation/browser services.
- Use public unauthenticated market-data endpoints and free CI facilities only. Before adopting any service, verify that the proposed usage has no paid requirement, no card requirement and no automatic upgrade path.
- Never silently substitute a paid provider or paid fallback.

## Data integrity
- Never label fixtures, synthetic candles, cached stale data, or examples as live market data.
- Test fixtures must live under tests and be explicitly synthetic.
- Any real exchange check must call the corresponding public adapter and preserve sanitized response summaries.
- A partial or uncertain dataset must produce WAIT / DATA_UNAVAILABLE, never a trade candidate.
- Do not silently mix candles from multiple venues into one signal.

## Execution and risk
- Paper trading is the only permitted execution mode in this project.
- No live orders, cancel/replace, leverage setting, transfer or withdrawal functions.
- Keep exchange credentials out of the application and repository.
- Risk controls must fail closed on missing, stale, non-finite, malformed or inconsistent input.
- Daily loss and drawdown state must survive application restart.
- A candidate signal is never an order.

## Code quality
- Use typed, exchange-independent models.
- Keep adapters read-only and bounded by timeouts, retries and concurrency limits.
- Persist paper-account mutations transactionally.
- Never claim a mocked exchange test is a live exchange integration test.
- Keep generated databases, bytecode, cache and build artifacts out of Git.

## Verification and release gates
- Run the complete test suite and compile check after every meaningful change.
- Verify the built wheel contains templates and static assets, and run an installed-package smoke test.
- Distinguish unit/contract tests, real public endpoint checks, historical candle replay, paper simulation, and production deployment evidence. They prove different things.
- Do not claim live connectivity unless the application's own adapter successfully completed the endpoint calls from the stated runtime.
- Do not call the system production-ready merely because CI passes. Security, multi-user isolation, venue rules, derivatives margin/liquidation, backups, observability and operational recovery require their own evidence.
- No user laptop installation or manual test should be required when the same check can be run in the available build/CI environment.

## Work continuation
- Future work should continue from the latest committed version and tackle the highest-priority open acceptance gate; do not restart architecture or reintroduce PHOENIX parity work.
- Do not claim background work is continuing between active sessions. Leave a durable status, evidence report and next-gate list in the repository.
