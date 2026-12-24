#!/usr/bin/env bash
# Download a pinned language model for Ask into the "ollama" volume (M15). Run once per model as root:
#   sudo deploy/prod/fetch-llm.sh llama3.2:3b     # the default (SIGHTGUARD_LLM__MODEL)
#   sudo deploy/prod/fetch-llm.sh qwen3:1.7b      # the lighter backup
# Only the models below are accepted, and the downloaded manifest must match its pinned SHA-256
# (Ollama checks every weight file against the manifest). The download runs in a one-off container
# on its own network; the served model container has no internet access.
set -euo pipefail
. "$(dirname "$0")/common.sh"
need_env_file

# model → SHA-256 of its registry.ollama.ai manifest (checked 2026-12-24; llama3.2:3b matches the
# model evaluated on the VM in docs/local-model-report.md). A case, not an array: works in any bash.
MODELS="llama3.2:3b qwen3:1.7b"
pin_of() {
	case $1 in
	llama3.2:3b) echo a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72 ;;
	qwen3:1.7b) echo 8f68893c685c3ddff2aa3fffce2aa60a30bb2da65ca488b61fff134a4d1730e7 ;;
	*) return 1 ;;
	esac
}
[ $# -eq 1 ] || die "usage: fetch-llm.sh MODEL (one of: $MODELS)"
model=$1
pin=$(pin_of "$model") || die "$model is not pinned (one of: $MODELS)"
name=${model%%:*}
tag=${model#*:}

say "downloading $model (about 2 GB)"
# The script is fixed text; the model reaches it only as environment values, never as shell code.
# shellcheck disable=SC2016 # single quotes on purpose: the container's shell expands these
dc --profile llm-pull run --rm -e SG_MODEL="$model" -e SG_NAME="$name" -e SG_TAG="$tag" \
	-e SG_SHA256="$pin" ollama-pull '
	set -eu
	ollama serve >/tmp/serve.log 2>&1 &
	i=0
	until ollama list >/dev/null 2>&1; do
		i=$((i + 1)); [ "$i" -le 30 ] || { cat /tmp/serve.log; exit 1; }; sleep 1
	done
	ollama pull "$SG_MODEL"
	# Ollama keeps the registry manifest as a blob and lists it in the manifest it writes. Check
	# that blob against the pin, and that the stored manifest names exactly its layers.
	manifest="/root/.ollama/models/manifests/registry.ollama.ai/library/$SG_NAME/$SG_TAG"
	original="/root/.ollama/models/blobs/sha256-$SG_SHA256"
	digests() { grep -o "sha256:[0-9a-f]\{64\}" "$1" | grep -v "$SG_SHA256" | sort; }
	if [ ! -f "$original" ] ||
		[ "$(sha256sum "$original" | cut -d" " -f1)" != "$SG_SHA256" ] ||
		[ "$(digests "$original")" != "$(digests "$manifest")" ]; then
		echo "$SG_MODEL does not match its pinned manifest: removing it" >&2
		ollama rm "$SG_MODEL" >/dev/null
		exit 1
	fi
	echo "verified $SG_MODEL (manifest sha256:$SG_SHA256)"
'
say "done. Use it with SIGHTGUARD_LLM__PROVIDER=ollama and SIGHTGUARD_LLM__MODEL=$model, then deploy.sh"
