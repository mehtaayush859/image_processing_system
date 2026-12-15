#!/usr/bin/env bash
# Encrypted backup of the database and the uploaded images, kept for 7 days in SG_DATA_DIR/backups.
# Run as root (cron does it nightly; see the runbook):  sudo deploy/prod/backup.sh
# Copy them off the server too: a backup on the same disk does not survive losing the VM.
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file

key=$(dirname "$ENV_FILE")/backup.key
[ -r "$key" ] || die "missing $key (gen-secrets.sh creates it)"
data_dir=$(env_value SG_DATA_DIR)
data_dir=${data_dir:-/srv/sightguard}
out="$data_dir/backups"
install -d -m 700 "$out"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
umask 077

# GnuPG symmetric AES-256 with an integrity check (a tampered or truncated file fails to decrypt).
encrypt() { gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$key" --symmetric --cipher-algo AES256 --output -; }

say "database → $out/db-$stamp.dump.gpg"
dc exec -T db pg_dump -U sightguard_admin -d sightguard --format=custom | encrypt >"$out/db-$stamp.dump.gpg"
say "images → $out/blobs-$stamp.tar.gz.gpg"
tar -C "$data_dir" -czf - blobs | encrypt >"$out/blobs-$stamp.tar.gz.gpg"

find "$out" -name '*.gpg' -mtime +7 -delete
say "backups kept: $(find "$out" -name '*.gpg' | wc -l | tr -d ' ') files, $(du -sh "$out" | cut -f1)"
