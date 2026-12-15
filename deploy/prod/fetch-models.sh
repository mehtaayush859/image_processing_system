#!/usr/bin/env bash
# Download the pinned models (CLIP for search, DeBERTa for the scanner; ~1.3 GB, SHA-256 verified) into
# SG_DATA_DIR/models, using the built image. Run once as root, and again only when the pins change:
#   sudo deploy/prod/fetch-models.sh
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file

data_dir=$(env_value SG_DATA_DIR)
data_dir=${data_dir:-/srv/sightguard}
install -d -o 10001 -g 10001 -m 750 "$data_dir/models" "$data_dir/blobs"
say "building the image if needed"
dc build api
say "fetching models into $data_dir/models"
dc run --rm models
say "done"
