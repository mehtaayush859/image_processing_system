#!/usr/bin/env bash
# Check a running deployment from the outside: health, HTTPS redirect, security headers, docs off.
#   deploy/prod/smoke.sh https://your-name.dedyn.io
# Add --insecure as a second argument for a local test with Caddy's internal certificate.
set -euo pipefail
[ $# -ge 1 ] || { echo "usage: smoke.sh <https://host[:port]> [--insecure]" >&2; exit 2; }
base=${1%/}
curl_opts=(--silent --show-error --max-time 15)
[ "${2:-}" = "--insecure" ] && curl_opts+=(--insecure)
failed=0

# expect <label> <command...>: passes when the command succeeds.
expect() {
	local label=$1
	shift
	if "$@"; then
		printf '  ok    %s\n' "$label"
	else
		printf '  FAIL  %s\n' "$label"
		failed=1
	fi
}
status() { curl "${curl_opts[@]}" -o /dev/null -w '%{http_code}' "$1" 2>/dev/null || true; }
has() { grep -q "$1" <<<"$headers"; }
lacks() { ! grep -q "$1" <<<"$headers"; }
is() { [ "$1" = "$2" ]; }
is_redirect() { case "$1" in 301 | 302 | 307 | 308) return 0 ;; *) return 1 ;; esac; }

for _ in $(seq 20); do
	[ "$(status "$base/healthz")" = 200 ] && break
	sleep 3
done
expect "/healthz answers 200" is "$(status "$base/healthz")" 200

tls_ok() { curl "${curl_opts[@]}" -o /dev/null "$base/healthz" 2>/dev/null; }
expect "HTTPS certificate is valid" tls_ok
headers=$({ curl "${curl_opts[@]}" -D - -o /dev/null "$base/" 2>/dev/null || true; } | tr -d '\r' | tr '[:upper:]' '[:lower:]')
expect "header content-security-policy" has '^content-security-policy:'
expect "header strict-transport-security" has '^strict-transport-security:'
expect "header x-content-type-options" has '^x-content-type-options: nosniff'
expect "CSP blocks framing" has "frame-ancestors 'none'"
expect "no Server header" lacks '^server:'

# Unknown paths get the web app (client-side routes), so check the content: no schema, no Swagger UI.
body() { curl "${curl_opts[@]}" "$1" 2>/dev/null || true; }
not_in() { ! grep -qi "$1" <<<"$2"; }
expect "API schema is not served" not_in '"openapi"' "$(body "$base/openapi.json")"
expect "Swagger UI is not served" not_in 'swagger-ui' "$(body "$base/docs")"

host=${base#https://}
if [ "$host" = "${host%:*}" ]; then # default port only: a custom https port has no http twin
	expect "http redirects to https" is_redirect "$(status "http://$host/healthz")"
fi

if [ "$failed" = 0 ]; then
	echo "smoke test passed"
else
	echo "smoke test FAILED"
	exit 1
fi
