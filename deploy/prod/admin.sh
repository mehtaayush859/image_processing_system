#!/usr/bin/env bash
# Operator commands, run in a one-off container with the admin database role:
#   sudo deploy/prod/admin.sh access list                    # pending requests and open invites
#   sudo deploy/prod/admin.sh access invite someone@example.com   # approve + email them
#   sudo deploy/prod/admin.sh access revoke someone@example.com
#   sudo deploy/prod/admin.sh users list | disable EMAIL | enable EMAIL | delete EMAIL --yes
#   sudo deploy/prod/admin.sh assets remove ASSET_ID         # take one image down
#   sudo deploy/prod/admin.sh assets rescan ASSET_ID | --quarantined   # scan quarantined images again
#   sudo deploy/prod/admin.sh reviews list                   # owners' open review requests
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file
[[ $# -gt 0 ]] || die "usage: admin.sh access|users|assets|reviews ... (see the comments at the top)"
dc run --rm --no-deps admin "$@"
