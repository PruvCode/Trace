"""Prepare independent declaration probes using syntax patterns, without querying TRACE."""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

QUESTIONS = [
    ("django", "can_fast_delete", "When can rows be deleted without fetching objects first?"),
    ("django", "clear_limits", "How are the upper and lower limits on a query reset?"),
    ("django", "_check_decimal_places_and_max_digits", "Check that decimal places fit within the total digits"),
    ("fastapi", "get_swagger_ui_html", "Build the HTML response for interactive Swagger documentation"),
    ("fastapi", "get_body_size_limit", "How large a request body is allowed?"),
    ("fastapi", "_is_empty_file_input", "Where do we recognize an empty uploaded file?"),
    ("gin", "parseTrustedProxies", "Convert trusted proxy settings into network ranges"),
    ("gin", "RunUnix", "Listen on a Unix domain socket instead of TCP"),
    ("gin", "WriteHeaderNow", "Send the response status before writing the body"),
    ("next.js", "getHostname", "Extract the hostname from the host header"),
    ("next.js", "disableSmoothScrollDuringRouteTransition", "How is smooth scrolling disabled during route navigation?"),
    ("react", "onlyChild", "Require exactly one child element"),
    ("react", "flushActQueue", "Drain pending work in the act queue"),
    ("react", "hasValidKey", "Check whether a supplied element key is valid"),
    ("sqlite", "groupConcatStep", "Append another value to the group concatenation aggregate"),
    ("sqlite", "sqliteDefaultBusyCallback", "Where does a busy database wait before trying again?"),
    ("sqlite", "renameReloadSchema", "Reload the database schema after a rename"),
    ("tokio", "blocking_lock_owned", "Acquire an owned mutex lock in blocking code"),
    ("tokio", "send_replace", "Replace the watched value and return the previous one"),
    ("tokio", "get_or_try_init", "Initialize the cell with a fallible async function"),
]
SECOND_QUESTIONS = [
    ("django", "get_path_to_parent", "Trace the inheritance path to a parent table"),
    ("django", "_perform_date_checks", "How does the model validate dates for uniqueness?"),
    ("fastapi", "deep_dict_update", "How are nested dictionaries merged recursively?"),
    ("fastapi", "is_body_allowed_for_status_code", "Can a response with this HTTP status include content?"),
    ("gin", "DefaultQuery", "Retrieve a query string parameter with a fallback"),
    ("gin", "SaveUploadedFile", "Copy a multipart upload to a local file"),
    ("next.js", "compareRouterStates", "Check if two router states are equal"),
    ("next.js", "normalizePathSep", "Convert Windows paths to forward slashes"),
    ("react", "validateChildKeys", "Warn about missing keys on child elements"),
    ("react", "isValidElement", "How can we tell whether an object is a React element?"),
    ("sqlite", "sqlite3_realloc64", "Resize a memory allocation with a 64 bit length"),
    ("sqlite", "sqlite3PcacheMakeClean", "Remove a page from the dirty list in the cache"),
    ("tokio", "with_max_readers", "Where do we cap simultaneous readers of the lock?"),
    ("tokio", "forget_permits", "Permanently remove permits from the semaphore"),
]
SECOND_NEGATIVES = [
    "How does an airport allocate boarding gates?",
    "Where is the power consumption of a freezer calculated?",
    "Retry delivery of undelivered flower orders",
    "Where are Stripe subscription cancellations scheduled?",
    "How do we normalize a telescope image?",
    "Which function converts distance from miles to kilometers?",
    "Where are humidity and air pressure saved?",
    "How does the compiler compute a mortgage payment?",
    "CelestialParallaxEstimator",
    "GeothermalPowerSensor",
]
PATTERNS = {
    ".py": r"^\s*(?:async )?def (\w+)\(",
    ".go": r"^func (?:\([^)]*\) )?(\w+)\(",
    ".rs": r"^\s*(?:pub(?:\([^)]*\))? )?(?:async )?(?:unsafe )?fn (\w+)[(<]",
    ".js": r"^(?:export (?:default )?)?(?:async )?function (\w+)[(<]",
    ".ts": r"^(?:export (?:default )?)?(?:async )?function (\w+)[(<]",
    ".c": r"^(?:static )?(?:int|void|char|u32|i64|static int) [* ]*(\w+)\(",
}
NEGATIVES = [
    "Where does Cassandra repair a missing partition?",
    "Where are Elasticsearch shard replicas selected?",
    "How does Twilio deliver a call to a phone number?",
    "Where does Snowflake create a warehouse?",
    "Where is the remote thermometer calibration table?",
    "How do we compute a satellite orbit from an observation?",
    "Where is the color profile for inkjet printing?",
    "Where do we record hotel reservation cancellations?",
    "ExternalThermostatBroker",
    "InterplanetaryFlightManifest",
]


def prepare(projects, second=False):
    cases, negatives = [], []
    for root in sorted(projects.iterdir()):
        if not root.is_dir():
            continue
        items = []
        for source in sorted(root.rglob("*")):
            rel = source.relative_to(root).as_posix()
            if (source.suffix not in PATTERNS or source.is_symlink() or not source.is_file()
                    or source.stat().st_size > 256000 or any(k in rel for k in ("test", "examples/", ".git/"))):
                continue
            text = source.read_text(errors="replace")
            if source.suffix == ".py":
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                items.extend((rel, node.lineno, node.name) for node in ast.walk(tree)
                             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and len(node.name) >= 4 and not node.name.startswith("__"))
                continue
            lines = text.splitlines()
            for line, text in enumerate(lines, 1):
                match = re.match(PATTERNS[source.suffix], text)
                if not match or len(match[1]) < 4 or match[1].startswith("__"):
                    continue
                if source.suffix == ".c" and (";" in text or "{" not in " ".join(lines[line-1:line+5]).split(";")[0]):
                    continue
                items.append((rel, line, match[1]))
        counts = Counter((file, name) for file, _, name in items)
        unique = [item for item in items if counts[item[0], item[2]] == 1]
        unique.sort(key=lambda row: hashlib.sha256(str(row).encode()).digest())
        sample = unique[30:50] if second else unique[:30]
        for file, line, name in sample:
            cases.append(dict(repo=root.name, file=file, query=f"{file}::{name}", line=line, kind="exact"))
        negatives.extend(dict(repo=root.name, query=q) for q in (SECOND_NEGATIVES if second else NEGATIVES))
    for repo, name, text in (SECOND_QUESTIONS if second else QUESTIONS):
        possible = [r for r in cases if r["repo"] == repo and r["query"].endswith("::" + name)]
        if len(possible) != 1:
            raise ValueError((repo, name))
        cases.append(possible[0] | dict(query=text, kind="discover"))
    return {"code": cases, "negative": negatives}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("projects", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument('--second', action='store_true')
    args = parser.parse_args()
    data = prepare(args.projects, args.second)
    args.output.write_text(json.dumps(data, indent=2))
    print(Counter(row["repo"] for row in data["code"]))
