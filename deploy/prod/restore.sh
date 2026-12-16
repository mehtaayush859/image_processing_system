#!/usr/bin/env bash
# Restore a backup made by backup.sh. Replaces the current database and images.
#   sudo deploy/prod/restore.sh /srv/sightguard/backups/db-<stamp>.dump.gpg /srv/sightguard/backups/blobs-<stamp>.tar.gz.gpg
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file
[ $# -eq 2 ] || die "usage: restore.sh <db-*.dump.gpg> <blobs-*.tar.gz.gpg>"
db_file=$1
blobs_file=$2
[ -r "$db_file" ] && [ -r "$blobs_file" ] || die "cannot read the backup files"
key=$(dirname "$ENV_FILE")/backup.key
data_dir=$(env_value SG_DATA_DIR)
data_dir=${data_dir:-/srv/sightguard}

decrypt() { gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$key" --decrypt; }

printf 'This REPLACES the live database and images. Type RESTORE to continue: '
read -r answer
[ "$answer" = RESTORE ] || die "cancelled"

say "stopping the API and the worker"
dc stop api worker caddy
dc up -d --wait db
say "restoring the database"
decrypt <"$db_file" | dc exec -T db pg_restore -U sightguard_admin -d sightguard --clean --if-exists --no-owner --single-transaction
say "restoring the images"
rm -rf "$data_dir/blobs.restoring"
mkdir -p "$data_dir/blobs.restoring"
decrypt <"$blobs_file" | tar -C "$data_dir/blobs.restoring" -xzf -
rm -rf "$data_dir/blobs.old"
mv "$data_dir/blobs" "$data_dir/blobs.old"
mv "$data_dir/blobs.restoring/blobs" "$data_dir/blobs"
rmdir "$data_dir/blobs.restoring"
chown -R 10001:10001 "$data_dir/blobs"
say "starting again"
dc up -d --wait api worker caddy
say "restored. The previous images are in $data_dir/blobs.old until you delete them"
