"""Score one demo run from its raw logs: check.py LOGS_DIR. Prints one JSON line."""

import json
import re
import sys
from pathlib import Path

logs = Path(sys.argv[1])


def session(name):
    text, tools, requests, ids = [], [], [], set()
    for raw in (logs / f"{name}.jsonl").read_text().splitlines():
        event = json.loads(raw)
        part = event.get("part", {})
        ids.add(event.get("sessionID"))
        if event["type"] == "text":
            text.append(part["text"])
        elif event["type"] == "tool_use":
            tools.append((part["tool"], part["state"]))
        elif event["type"] == "step_finish":
            used = part["tokens"]
            requests.append(used["input"] + used["cache"]["read"] + used["cache"]["write"])
    return {"id": ids, "text": " ".join(text), "tools": tools, "requests": requests}


def constants(name):
    path = logs / name
    if not path.exists():
        return None
    code = path.read_text()
    found = [re.search(rf"^{key}\s*(?::\s*\w+\s*)?=\s*(.+)", code, re.M) for key in ("ATTEMPTS", "WAIT_SECONDS")]
    return [[int(n) for n in re.findall(r"\d+", m.group(1).split("#")[0])] if m else [] for m in found]


one, two, without = session("one"), session("two"), session("without")
decision = next((s["input"].get("message", "") for t, s in one["tools"]
                 if t.endswith("record_event") and s["status"] == "completed"), "")
preview = (logs / "preview.txt").read_text()
numbers = {int(n) for n in re.findall(r"\d+", decision)}
kept = constants("with.py")
print(json.dumps({
    "decision_recorded_by_agent": bool(decision),
    "decision_in_preview": bool(decision) and decision[:40] in preview,
    "new_session": one["id"].isdisjoint(two["id"]),
    "code_follows_decision": bool(kept) and all(kept) and set(kept[0] + kept[1]) <= numbers,
    "trace_tools_called_in_session_two": sum("trace" in t for t, _ in two["tools"]),
    "with_trace": kept, "without_trace": constants("without.py"),
    "decision": decision, "without_reply": without["text"][:200],
    "first_request_tokens": [two["requests"][0], without["requests"][0]],
    "session_tokens": [sum(two["requests"]), sum(without["requests"])],
    "requests": [len(two["requests"]), len(without["requests"])],
}))
