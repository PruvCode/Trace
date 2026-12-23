# Isolated setup shared by demo.sh and repeat.sh. Source it.
# OPENCODE_BIN: opencode 2.x binary. TRACE_BIN: directory that holds `trace`.
: "${OPENCODE_BIN:?path to the opencode binary}" "${TRACE_BIN:?directory that holds the trace command}"
MODEL="${MODEL:-opencode/deepseek-v4.1-flash-free}"
VIEW="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/view.py"

demo_profile() {   # $1 = new directory. A throwaway home: your real config and memory are never used.
  local h="$1/home" k
  mkdir -p "$1/bin" "$h"/{data,config,cache,state,tmp}
  ln -sf "$OPENCODE_BIN" "$1/bin/opencode"
  ln -sf "$TRACE_BIN/trace" "$1/bin/trace"
  export HOME="$h" XDG_DATA_HOME="$h/data" XDG_CONFIG_HOME="$h/config" XDG_CACHE_HOME="$h/cache" \
    XDG_STATE_HOME="$h/state" TMPDIR="$h/tmp" PYTHONUTF8=1 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
    OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_LSP_DOWNLOAD=1 OPENCODE_DISABLE_SHARE=1 \
    PATH="$1/bin:$PATH"
}

demo_project() {   # $1 = new directory. A tiny synthetic project. The agent gets file tools only: no shell, no web.
  mkdir -p "$1" && cd "$1" && git init -q
  printf '.agent-memory/\n.trace-service/\n' >> .git/info/exclude
  printf '# payments\nA small client for the bank gateway.\n' > README.md
  printf '{"model":"%s","permission":{"*":"deny","read":"allow","edit":"allow","glob":"allow","grep":"allow","trace-memory_*":"allow"}}\n' "$MODEL" > opencode.json
}

demo_first_run() {   # OpenCode creates its database on its first run, and TRACE capture needs that database
  (demo_project "$1" && opencode run --standalone -m "$MODEL" "Say hi." < /dev/null > /dev/null 2>&1)
}

agent() {   # one new OpenCode process and one new session per call; raw events are kept for checking
  opencode run --standalone --auto --format json -m "$MODEL" "$1" < /dev/null 2>> "$LOGS/stderr.log" \
    | tee "$LOGS/$SESSION.jsonl" | "$PYTHON" "$VIEW"
}
