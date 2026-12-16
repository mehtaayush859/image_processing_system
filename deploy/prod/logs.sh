#!/usr/bin/env bash
# Follow the logs:  sudo deploy/prod/logs.sh [api|worker|caddy|db]
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file
dc logs --tail 200 -f "$@"
