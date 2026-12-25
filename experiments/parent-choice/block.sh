#!/bin/bash
# The last step before the sandbox: one block (NAME, PROBLEM, SEED) in awf. The only script that runs next to a key.
set -euo pipefail

if [ -n "${AWF_AUTH_TYPE:-}" ]; then
  [ -z "${ANTHROPIC_API_KEY:-}" ] || { echo "Set the secret or the federation, not both" >&2; exit 1; }
  unset ANTHROPIC_API_KEY
  [ -n "${AWF_AUTH_ANTHROPIC_WORKSPACE_ID:-}" ] || unset AWF_AUTH_ANTHROPIC_WORKSPACE_ID
else
  [ -n "${ANTHROPIC_API_KEY:-}" ] || { echo "No key and no federation in this environment" >&2; exit 1; }
  unset "${!AWF_AUTH_@}"
fi

out="$GITHUB_WORKSPACE/run/results/$NAME"
python="${pythonLocation:?}/bin/python"
env -u ANTHROPIC_API_KEY "$python" "$KIT/plan.py" awf "$out/awf"
# exec, because bash would read on in this file after awf, and the sandbox can write to it
exec awf --config "$out/awf/awf.json" --image-tag "$IMAGES" --container-workdir "$GITHUB_WORKSPACE" -- \
  /usr/bin/env "LD_LIBRARY_PATH=$pythonLocation/lib" "PC_BOX=$GITHUB_WORKSPACE/run/box" "PC_COMMIT=$GITHUB_SHA" \
  "$python" "$GITHUB_WORKSPACE/$KIT/run.py" "$PROBLEM" "$SEED" "$out"
