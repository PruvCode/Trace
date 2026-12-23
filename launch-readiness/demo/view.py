"""Print OpenCode's JSON events in a short form. Text and numbers are printed as received."""

import json
import sys
import textwrap

DIM, BLUE, OFF = "\033[2m", "\033[36m", "\033[0m"


def show(text, first, rest="  "):
    for line in text.strip().splitlines():
        if line.strip():
            print(textwrap.fill(line, 84, initial_indent=first, subsequent_indent=rest), flush=True)


def show_lookups():
    """Reads and searches are counted, not listed, to keep the screen short."""
    if lookups:
        print(f"{BLUE}  > {OFF}{', '.join(sorted(set(lookups)))}: {len(lookups)} calls", flush=True)
        lookups.clear()


started = False
lookups = []
requests = []
for raw in sys.stdin:
    try:
        event = json.loads(raw)
    except ValueError:
        continue
    part = event.get("part", {})
    if not started and event.get("sessionID"):
        started = True
        print(f"{DIM}  session {event['sessionID']}{OFF}", flush=True)
    if event.get("type") == "tool_use":
        if part.get("tool") in ("read", "glob", "grep"):
            lookups.append(part["tool"])
            continue
        show_lookups()
        state = part.get("state", {})
        given = state.get("input", {})
        detail = given.get("message") or given.get("filePath") or given.get("path") or given.get("pattern") or ""
        detail = str(detail).rsplit("/", 1)[-1] if str(detail).startswith("/") else str(detail)
        failed = " (failed)" if state.get("status") == "error" else ""
        show(f"{part.get('tool')}{failed}  {detail}", f"{BLUE}  > {OFF}", "    ")
    elif event.get("type") == "text":
        show_lookups()
        show(part.get("text", ""), "  ")
    elif event.get("type") == "step_finish":
        used = part.get("tokens", {})
        cache = used.get("cache", {})
        requests.append(used.get("input", 0) + cache.get("read", 0) + cache.get("write", 0))
show_lookups()
if requests:
    print(f"{DIM}  input tokens reported by OpenCode: {requests[0]:,} in the first request, "
          f"{sum(requests):,} over {len(requests)}{OFF}", flush=True)
