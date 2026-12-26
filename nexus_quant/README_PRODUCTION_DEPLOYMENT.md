# NEXUS QUANT 0.3.0 — private HTTPS deployment package

This package deploys a PAPER-ONLY research terminal. It has no live order, cancel, transfer or withdrawal API. The application container is private; Caddy is the only public ingress.

## Prerequisites

- Authorised Linux host with Docker Engine and Docker Compose plugin.
- A domain you control, with DNS A/AAAA records pointing to the host.
- Inbound TCP 80 and 443 available to Caddy; UDP 443 is optional for HTTP/3.
- Persistent Docker volumes and an operator-controlled backup destination.
- A high-entropy SESSION_SECRET stored only in the host's protected .env.production.
- Exchanges must be legally and contractually available from the deployment jurisdiction. No VPN/proxy bypass is provided.

The app port 8080 is not published to the host. Do not publish it or bypass Caddy.

## Configuration and secrets

Copy .env.production.example to .env.production on the deployment host. Replace the domain, session secret and initial owner email. Keep the real file outside Git. Generate the owner password interactively during bootstrap. Do not store API credentials or secrets in this repository.

Binance funding rates and contract filters are public; leverage-bracket maintenance tiers require a signed USER_DATA endpoint. A dedicated read-only key may be injected through the host secret manager. It must not have trading, transfer, withdrawal or universal permissions. Without it, Binance derivative paper opening fails closed.

## One-time bootstrap and start

Build the image and start the private service with Compose. Run the one-time owner bootstrap interactively inside the app container using the provided bootstrap_admin.py script. It prompts for the initial password, stores only an Argon2 hash and refuses a second bootstrap. Start/retain Caddy after DNS is correct; Caddy obtains certificates automatically over ACME. Confirm that the login page and health endpoint are reachable only through HTTPS.

Owner accounts can provision isolated workspaces. Each tenant uses a UUID-named SQLite database. Authenticated server-side session identity chooses the tenant database; no client-supplied tenant ID can switch workspaces.

## TLS and reverse proxy

Caddy terminates public TLS. Its backend IP is statically pinned and is the only trusted forwarded-header source. The app refuses unauthenticated remote binding. Caddy requires working DNS and inbound port 80/443 to issue/renew certificates; a config file alone is not proof of a valid deployed certificate.

## Data, backups and recovery

- Identity and tenant databases live in the nexus-data volume.
- Verified SQLite online snapshots are written to nexus-backups every 24 hours.
- Snapshot creation uses SQLite's online backup API, per-file SHA-256, SQLite integrity checking and atomic archive publication.
- Retention keeps the configured number of local archives.
- Local backups are not off-host disaster recovery. The operator must copy encrypted archives to a separately controlled location under the site's retention policy; no paid or external service is preconfigured.
- Restore requires a new, empty destination and verifies manifest, checksums and SQLite integrity. It never overwrites active DB files.
- Perform and record restore drills before calling RPO/RTO objectives met.

## Monitoring

/api/health reports identity database health and the paper-only execution boundary. /metrics is protected by admin role in authenticated mode and emits low-cardinality Prometheus metrics. JSON logs go to container stdout. Configure host-level log collection, disk-space alerts, backup-copy alerts and independent uptime monitoring. No paid monitoring account is assumed.

## Acceptance limits

- App-level Argon2 authentication, roles, CSRF, secure cookies, server-side sessions, tenant-scoped DB selection and TLS proxy config are implemented, but the deployed host still needs HTTPS validation, external security testing, secret-rotation and restore drills.
- Bybit/OKX public contract, tier and funding endpoints are implemented; their availability and response parity require target-region verification.
- Binance maintenance tiers need signed read-only USER_DATA access. Without it, the venue is unavailable for derivative paper entries.
- Funding cashflow is posted only when funding history and a historical mark-price candle at the funding minute are both available. Missing mark data remains pending, never inferred.
- Only USDT linear isolated-margin contracts are modelled. Cross margin, inverse contracts, partial fills, order-book impact and venue-specific liquidation engine edge cases are not certified.
- This is not an exchange-execution system and is not certified for real money or profitability.
