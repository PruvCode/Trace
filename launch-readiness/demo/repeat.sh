#!/usr/bin/env bash
# Run the demo N times without typing effects and score every run: repeat.sh N OUT_DIR
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
for n in $(seq "$1"); do
  mkdir -p "$2/$n"
  TYPE_DELAY=0 LOGS="$2/$n" "$HERE/demo.sh" > "$2/$n/screen.txt" 2>&1 || echo "run $n: demo.sh stopped early" >&2
  "${PYTHON:-python3}" "$HERE/check.py" "$2/$n" || echo "run $n: could not be scored" >&2
done
