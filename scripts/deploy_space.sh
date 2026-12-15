#!/usr/bin/env bash
# Build the console Space folder and upload it to the HF Space CONSOLE_SPACE_ID. You run this.
#   make deploy-console     (reads .env: CONSOLE_SPACE_ID, HF_TOKEN with write access)
set -euo pipefail
cd "$(dirname "$0")/.."
: "${CONSOLE_SPACE_ID:?set CONSOLE_SPACE_ID in .env, e.g. you/fincrime-console}"
OUT=build/space
uv run python scripts/build_space.py "$OUT" >/dev/null
echo "Uploading $(find "$OUT" -type f | wc -l | tr -d ' ') files to $CONSOLE_SPACE_ID"
uv run hf upload "$CONSOLE_SPACE_ID" "$OUT" . --repo-type space \
  --commit-message "Deploy console Space from bank-platform v3"
