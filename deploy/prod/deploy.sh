#!/usr/bin/env bash
# Build and (re)start the stack from the current checkout. Run as root from anywhere:
#   sudo deploy/prod/deploy.sh            # deploy what is checked out
#   sudo deploy/prod/deploy.sh --pull     # first git pull --ff-only origin main
# Order: backup (if a database exists) → build → db → migrate → api + worker → caddy → smoke test.
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file

for name in SIGHTGUARD_DOMAIN ACME_EMAIL SIGHTGUARD_API_KEY_PEPPER SIGHTGUARD_DB_APP_PASSWORD \
	SIGHTGUARD_MAIL__USERNAME SIGHTGUARD_MAIL__PASSWORD SIGHTGUARD_MAIL__FROM_ADDRESS \
	SIGHTGUARD_WEB__CONTACT_EMAIL; do
	[ -n "$(env_value "$name")" ] || die "$name is empty in $ENV_FILE"
done

if [ "${1:-}" = "--pull" ]; then
	say "updating the checkout"
	git -C "$REPO_DIR" pull --ff-only origin main
fi
say "deploying $(git -C "$REPO_DIR" rev-parse --short HEAD)"

data_dir=$(env_value SG_DATA_DIR)
data_dir=${data_dir:-/srv/sightguard}
[ -n "$(ls -A "$data_dir/models" 2>/dev/null)" ] || die "no models in $data_dir/models: run sudo deploy/prod/fetch-models.sh first"

if grep -qx db <<<"$(dc ps --status running --services 2>/dev/null)"; then
	say "backup before changing anything"
	"$REPO_DIR/deploy/prod/backup.sh"
fi

say "building the image (fresh base images and OS updates)"
dc build --pull api
say "starting the database"
dc up -d --wait db
say "applying migrations"
dc run --rm migrate
say "starting the API and the worker"
dc up -d --wait api worker
say "starting Caddy"
dc up -d --wait caddy

port=$(env_value SG_HTTPS_PORT)
smoke_args=()
# Local staging only: Caddy's internal certificate for "localhost" is not publicly trusted.
[ "$(env_value SIGHTGUARD_DOMAIN)" = localhost ] && smoke_args+=(--insecure)
"$REPO_DIR/deploy/prod/smoke.sh" "https://$(env_value SIGHTGUARD_DOMAIN)${port:+:$port}" "${smoke_args[@]}"
say "deployed. Logs: sudo deploy/prod/logs.sh"
