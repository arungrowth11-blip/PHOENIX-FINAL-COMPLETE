# Security policy

## Current security boundary

NEXUS QUANT 0.2.2 is a local research and paper-trading application. It contains no authenticated exchange order API, signing key storage, withdrawal path, or live execution route.

- The application refuses non-loopback binds. Do not expose it to the public internet.
- Exchange adapters use unauthenticated public market-data endpoints only.
- No API keys, credentials, tokens, or `.env` files belong in Git.
- SQLite paper state is local and should be backed up with the application stopped or via a SQLite-consistent backup.
- The HTTP API is unauthenticated and is not multi-tenant. This is intentional fail-closed behavior, not a supported public deployment mode.

## Before any multi-user deployment

A separate security release must implement and independently test authentication, role-based authorization, per-user/tenant database isolation, CSRF/session protections, secure cookie policy, TLS termination, rate limits, audit-log integrity, secret rotation, backup/restore and incident response. Remote binding must remain disabled until those gates are complete.

## Reporting vulnerabilities

Do not publish credentials, personal information, exchange account details, or exploit payloads in public issues. Use the repository's private vulnerability reporting channel where available.
