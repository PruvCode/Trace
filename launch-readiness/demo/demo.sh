#!/usr/bin/env bash
# The demo itself. TYPE_DELAY=0 turns the typing effect off. See ../DEMO_SCRIPT.md.
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
source ./common.sh
ROOT="$(mktemp -d)"; ALONE="$(mktemp -d)"   # two unrelated folders, so the second agent cannot read the first
LOGS="${LOGS:-$ROOT/logs}"; mkdir -p "$LOGS"
TYPE_DELAY="${TYPE_DELAY:-0.018}"
trap 'cd "$ROOT/payments" && trace uninstall --all > /dev/null 2>&1' EXIT

say() { printf '\n\033[1;33m# %s\033[0m\n' "$1"; }
hold() { sleep "${HOLD:-0}"; }
clear_screen() { [ ! -t 1 ] || printf '\033[2J\033[H'; }
type_run() {   # show a command as if typed, then run exactly that text
  printf '\033[32m$\033[0m '
  if [ "$TYPE_DELAY" = 0 ]; then printf '%s' "$1"; else
    local i; for ((i = 0; i < ${#1}; i++)); do printf '%s' "${1:i:1}"; sleep "$TYPE_DELAY"; done
  fi
  printf '\n'; eval "$1"
}

ASK1="The bank gateway is down for 40 seconds every night and blocks clients that call more than 4 times a minute. Choose our retry policy (attempts and one fixed wait) and record it as a project decision in under 25 words. No code yet. Reply in one line."
ASK2="Write retry.py with only ATTEMPTS and WAIT_SECONDS, using the bank gateway retry policy we decided. Reply in one line."

PATH0="$PATH"; demo_profile "$ROOT"; demo_first_run "$ROOT/hi"; demo_project "$ROOT/payments"
say "1. Turn on TRACE for this project"
type_run 'trace install --agent opencode > /dev/null; trace privacy | grep OpenCode'

hold
say "2. Session one: the agent makes a decision"
SESSION=one; type_run "agent \"$ASK1\""
for _ in $(seq 40); do [ -n "$(trace events --type decision | grep decision)" ] && break; sleep 0.25; done

hold; clear_screen
say "3. That session is over. What will TRACE give a new one?"
echo "$ASK2" | trace preview --query-stdin --agent opencode > "$LOGS/preview.txt"
type_run "echo \"\$ASK2\" | trace preview --query-stdin --agent opencode | grep 'decision #'"

hold
say "4. Session two: a new process with no chat history"
SESSION=two; type_run "agent \"$ASK2\""
type_run 'cat retry.py'
cp retry.py "$LOGS/with.py" 2> /dev/null || true

hold
say "5. Same prompt and model, new folder, no TRACE"
PATH="$PATH0"; demo_profile "$ALONE"; demo_first_run "$ALONE/hi"; demo_project "$ALONE/payments"
SESSION=without; type_run 'agent "$ASK2"'
type_run 'cat retry.py' || true
cp retry.py "$LOGS/without.py" 2> /dev/null || true
hold
