# Shared by the deploy/prod scripts (sourced, not run). Override the env file with SG_ENV_FILE.
REPO_DIR=$(cd "$(dirname "$0")/../.." && pwd)
ENV_FILE=${SG_ENV_FILE:-/etc/sightguard/sightguard.env}

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
say() { printf '==> %s\n' "$*"; }

# Read one variable from the env file without sourcing it (values are data, never shell code).
env_value() {
	sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1
}

dc() {
	docker compose -f "$REPO_DIR/deploy/prod/compose.yaml" --env-file "$ENV_FILE" "$@"
}

need_env_file() {
	[ -r "$ENV_FILE" ] || die "cannot read $ENV_FILE (run gen-secrets.sh first, and use sudo)"
}
