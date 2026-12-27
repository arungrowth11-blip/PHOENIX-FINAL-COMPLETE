# NEXUS QUANT VPS deployment — GitHub Secrets and one-time setup

Target host configured in the workflow: `ubuntu@161.118.175.19:22`.

The workflow is manual-only and deploys only the fixed NEXUS release branch. Before it reaches SSH, all 3 Python CI jobs must pass. It then builds an immutable image for the VPS architecture, takes a SQLite snapshot of the existing release, bootstraps the initial owner only on an empty identity database, performs a Binance Spot + USD-M Futures signed read-only smoke test from the VPS egress IP, starts the new release and checks public HTTPS plus the unauthenticated API boundary. A failed native Binance check, internal health check, TLS check or auth boundary blocks release and triggers rollback where a previous release exists.

## Required GitHub repository secrets

Open the repository **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret name | Contents |
|---|---|
| `VPS_SSH_PRIVATE_KEY` | Private SSH key whose matching public key is already in `/home/ubuntu/.ssh/authorized_keys` on the VPS. Do not use a password. |
| `VPS_SSH_KNOWN_HOSTS` | A complete known-hosts line for `161.118.175.19`, e.g. `161.118.175.19 ssh-ed25519 AAAA...`. Obtain the host public key from a trusted server console/administrator and verify its SHA-256 fingerprint independently before saving it. Do not trust an unverified `ssh-keyscan` result. |
| `NEXUS_DOMAIN` | The DNS name you control and have pointed to `161.118.175.19`. The workflow will require a valid public TLS certificate for this name. |
| `SESSION_SECRET` | At least 64 hexadecimal characters (32 random bytes). Keep it stable between deployments; changing it invalidates sessions and affects the session pepper. |
| `NEXUS_ADMIN_EMAIL` | Initial NEXUS workspace owner email. |
| `NEXUS_ADMIN_PASSWORD` | Initial owner password, at least 12 characters. Used only when the system identity store has no workspace yet. The bootstrap password file is removed on the VPS after bootstrap. |
| `BINANCE_API_KEY` | Binance API key with Spot and USDⓈ-M Futures read-only permissions, IP-restricted to `161.118.175.19`. |
| `BINANCE_API_SECRET` | Matching Binance API secret. Never commit it or place it in a chat. |

Do not enable Spot/Futures trading, withdrawals, universal transfer, margin borrowing or other write permissions. Keep Binance IP restriction enabled and confirm the whitelist contains exactly the VPS public egress IP. If the VPS egress IP changes, update Binance's whitelist and this deployment configuration before deploying.

## VPS prerequisites

The workflow expects:
- Ubuntu with passwordless `sudo` for the `ubuntu` user.
- Docker Engine and Docker Compose plugin installed and working with `sudo -n docker`.
- SSH public-key authentication for the matching private key.
- A domain with DNS pointing to the VPS.
- Inbound TCP 80 and 443 available for Caddy ACME certificate issue/renewal.
- Enough free disk for the immutable image, current/previous releases, SQLite volumes and backup archives.

The workflow does not install Docker, change firewall rules, alter SSH daemon policy or reset existing server configuration. It fails closed if the prerequisites are absent. Only Caddy publishes host ports 80/443; the NEXUS app port 8080 is not host-published.

## Run the deployment

After all secrets are present, open **Actions → NEXUS QUANT — approved VPS deployment → Run workflow**. The workflow is manual; it is not triggered automatically by normal pushes. Configure GitHub Environment `production` with required reviewers in **Settings → Environments** if you want an additional approval gate.

The successful workflow must report:
1. Python 3.11, 3.12 and 3.13 test matrix green.
2. SSH host-key verification and Docker/Compose preflight passed.
3. Immutable image built and uploaded.
4. Existing DB snapshot completed (on upgrades).
5. Initial owner bootstrapped once (first deployment only).
6. Binance Spot ping, market data, signed account read; USDⓈ-M Futures ping, mark/index/funding, instrument filters, signed account and signed leverage tiers all passed from the VPS.
7. Internal application health is `ok` and `PAPER_ONLY`.
8. Public HTTPS certificate and health check pass.
9. Unauthenticated `/api/state` returns HTTP 401.

The smoke script only issues HTTP GET requests. It does not call place/cancel/modify order endpoints and prints no account balances, API keys, secrets or signatures.

## What a green deployment does not prove

- It does not make the system a live-trading system. The application remains paper-only.
- It verifies Binance native read-only endpoints, but Spot candles are not yet integrated as a separate scanner source or fused into a Futures prediction model.
- It does not bypass or override regional eligibility restrictions. A Binance HTTP 403/451 remains a deployment blocker.
- It does not prove Bybit availability; Bybit is not part of this Binance smoke check.
- A container-start/health pass is not a substitute for a full penetration test, independent off-host backup copy, restore drill or long-duration paper run.
- The first successful TLS check depends on DNS and inbound ports already being correct.
