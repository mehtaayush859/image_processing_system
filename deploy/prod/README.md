# Production deployment (one Ubuntu VM)

Docker Compose stack: **Caddy** (automatic HTTPS from Let's Encrypt; the only service with public ports) →
**API** (`sightguard-rest`, also serves the web app) → **Postgres + pgvector**, and the **ingest worker**. The
database and worker sit on an internal network with no internet access. Settings and secrets come from one
root-only env file, `/etc/sightguard/sightguard.env` (template: `env.example`). Tested on arm64 (Oracle Ampere).

Before you start: a VM with ports 80 and 443 open in the cloud firewall, a hostname whose A record points at it,
and SMTP credentials for sign-in emails.

```bash
sudo git clone https://github.com/mehtaayush859/image_processing_system.git /opt/sightguard
cd /opt/sightguard
sudo deploy/prod/setup-server.sh      # Docker, auto security updates, swap, SSH keys-only, firewall, backup cron
sudo deploy/prod/gen-secrets.sh       # env file + backup key with fresh random secrets (never printed)
sudo nano /etc/sightguard/sightguard.env   # fill SIGHTGUARD_DOMAIN, ACME_EMAIL, SIGHTGUARD_MAIL__*, CONTACT_EMAIL
sudo deploy/prod/fetch-models.sh      # pinned CLIP + DeBERTa models, SHA-256 verified (~1.3 GB)
sudo deploy/prod/deploy.sh            # backup → build → migrate → start → smoke test
sudo deploy/prod/admin.sh access invite you@example.com   # sign-up is invite-only: invite yourself first
```

| Script | Purpose |
|---|---|
| `deploy.sh [--pull]` | (optionally `git pull --ff-only`), back up, build, migrate, restart, run `smoke.sh` |
| `smoke.sh https://host` | health, certificate, security headers, no API schema or Swagger, http→https |
| `backup.sh` | `pg_dump` + uploaded images, GnuPG AES-256 with the backup key, kept 7 days (nightly via cron) |
| `restore.sh <db> <blobs>` | replace the database and images from a backup (asks for confirmation) |
| `logs.sh [service]` | follow logs |
| `admin.sh access\|users\|assets ...` | operator commands on the admin DB role: `access list\|invite\|revoke`, `users list\|disable\|enable\|delete --yes`, `assets remove ID` |

Copy backups and `/etc/sightguard/backup.key` off the server: without the key, backups cannot be decrypted.
Defaults suit a 12 GB VM (`SG_*_MEM`); the LLM is off (`SIGHTGUARD_LLM__PROVIDER=none`) until you evaluate a
model ([Production checklist → Models](../../guides/production.md#models)).
