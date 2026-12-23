#!/usr/bin/env bash
# Record one real run, score it, and render it: record.sh OUT_DIR
# PYTHON must have asciinema 2.4, pyte and Pillow installed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$1"
LOGS="$1" HOLD="${HOLD:-2}" "$PYTHON" -m asciinema rec --quiet --overwrite --cols 90 --rows 28 --env TERM \
  -c "$HERE/demo.sh" "$1/demo.cast"
"$PYTHON" "$HERE/check.py" "$1"
"$PYTHON" "$HERE/render.py" "$1/demo.cast" "$1/demo.gif" --max-wait "${MAX_WAIT:-1.6}" \
  --footer "Real run, waits shortened.  agent = opencode run, ${MODEL:-opencode/deepseek-v4.1-flash-free}"
