#!/usr/bin/env bash
# Create the server's env file from env.example with fresh random secrets. Run once, as root:
#   sudo deploy/prod/gen-secrets.sh
# It never prints a secret and refuses to overwrite an existing file.
set -euo pipefail
. "$(dirname "$0")/common.sh"

[ -e "$ENV_FILE" ] && die "$ENV_FILE exists; edit it instead (sudo nano $ENV_FILE)"
umask 077
mkdir -p "$(dirname "$ENV_FILE")"
tmp=$(mktemp "$(dirname "$ENV_FILE")/.env.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cp "$REPO_DIR/deploy/prod/env.example" "$tmp"
# Hex only: safe inside the database URLs without escaping.
for name in SIGHTGUARD_API_KEY_PEPPER SIGHTGUARD_DB_ADMIN_PASSWORD SIGHTGUARD_DB_APP_PASSWORD \
	SIGHTGUARD_DB_WORKER_PASSWORD; do
	value=$(openssl rand -hex 32)
	sed -i.bak "s/^$name=.*/$name=$value/" "$tmp"
done
rm -f "$tmp.bak"
chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"
trap - EXIT

backup_key=$(dirname "$ENV_FILE")/backup.key
if [ ! -e "$backup_key" ]; then
	openssl rand -hex 32 >"$backup_key"
	chmod 600 "$backup_key"
fi
say "wrote $ENV_FILE and $backup_key (mode 600)"
say "next: sudo nano $ENV_FILE  -> fill SIGHTGUARD_DOMAIN, ACME_EMAIL and the SIGHTGUARD_MAIL__* lines"
say "copy $backup_key to your password manager: without it the backups cannot be decrypted"
