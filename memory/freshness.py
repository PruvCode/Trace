"""Does saved memory still match the code it is about?

``assess`` is the one answer for every path that delivers memory. ``check`` compares a single snapshot.

- current: everything TRACE can compare with the working tree is unchanged.
- stale: a linked file changed, moved or is gone. The decision may still hold, but someone has to look.
- unknown: nothing to compare with, or the comparison failed. Never treat this as current.
- not_applicable: the memory names no file, so code changes cannot outdate it.
"""
import ast
import hashlib
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from memory import source_files
from memory.local_directory import local_directory

CURRENT, STALE, UNKNOWN, NOT_APPLICABLE = "current", "stale", "unknown", "not_applicable"
# Shown on the same line as the memory, so that shortening a block can never keep a claim and lose its warning.
LABELS = {STALE: "STALE - check current code", UNKNOWN: "FRESHNESS UNKNOWN - check current code"}
_ABSENT, _UNREADABLE = "absent", "unreadable"
_MAX_REASON = 240


@dataclass(frozen=True)
class Assessment:
    state: str
    reason: str = ""
    detail: str = ""  # How it is stale: "stale", "deleted" or "moved".

    @property
    def label(self) -> str:
        return LABELS.get(self.state, "")


def warn(exc: Exception) -> None:
    """Make an unexpected failure visible without printing saved text or paths."""
    print(f"TRACE could not check whether saved memory is current ({type(exc).__name__})", file=sys.stderr)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _symbol_hash(path, data, symbol):
    from memory import structural

    suffix = Path(path).suffix.lower()
    if not symbol or suffix not in structural.CODE_SUFFIXES:
        return None
    fragment = structural._parse(path, data, suffix)
    name = symbol.split("::")[-1].split(".")[-1]
    matches = [d for d in fragment.definitions if d.name == name]
    if len(matches) != 1:
        return None
    d = matches[0]
    # Include declaration modifiers (for example async) and any Python decorators.
    first = d.line
    if suffix == ".py":
        try:
            tree = ast.parse(data)
        except (SyntaxError, ValueError, RecursionError):
            return None
        for node in ast.walk(tree):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and node.lineno == first and node.name == name and node.decorator_list):
                first = node.decorator_list[0].lineno
                break
    lines = data.split(b"\n")[first - 1:d.end_line]
    return _digest(b"\n".join(lines)) if lines else None


def _project(conn, root):
    if root is None:
        db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
        if db.parent.name != ".agent-memory":
            return None
        root = db.parent.parent
    return Path(root).resolve()


def capture(conn, root, event_id, event):
    if event["source"] != "agent" or (root := _project(conn, root)) is None:
        return
    _capture_changed(conn, root, event_id, event)
    if not event["file"] or event["commit"]:
        return
    path = event["file"].replace("\\", "/")
    try:
        data = source_files.read_source(root, path)
        if data is None:
            return
        symbol_hash = _symbol_hash(path, data, event["symbol"])
    except (ValueError, OSError, RuntimeError):
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS event_snapshots (
        event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
        digest TEXT NOT NULL, symbol TEXT, symbol_digest TEXT
    )""")
    conn.execute("INSERT INTO event_snapshots VALUES (?,?,?,?)",
                 (event_id, _digest(data), event["symbol"], symbol_hash))


def _changed(payload) -> dict:
    changed = payload.get("changed") if isinstance(payload, dict) else None
    return changed if isinstance(changed, dict) else {}


def _changed_files(payload) -> list[str]:
    files = _changed(payload).get("files")
    return [name for name in files if isinstance(name, str)] if isinstance(files, list) else []


def _capture_changed(conn, root, event_id, event):
    """Snapshot the files that changed when an automatically saved decision was made."""
    files = _changed_files(event["payload"])
    if not files:
        return
    # A decision can be saved after its chat ended. A file edited since then no longer shows what was decided.
    try:
        until = datetime.fromisoformat(event["timestamp"]).timestamp() + 2
    except (ValueError, OSError, OverflowError):
        return
    rows = []
    for name in files:
        try:
            data = source_files.read_source(root, name, raise_missing=True)
            if data is not None and (root / name).stat().st_mtime > until:
                continue
            rows.append((event_id, name, _UNREADABLE if data is None else _digest(data)))
        except FileNotFoundError:
            rows.append((event_id, name, _ABSENT))
        except (ValueError, OSError, RuntimeError):
            continue
    conn.execute("""CREATE TABLE IF NOT EXISTS event_file_snapshots (
        event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
        path TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY (event_id, path)
    )""")
    conn.executemany("INSERT OR REPLACE INTO event_file_snapshots VALUES (?,?,?)", rows)


def _has_table(conn, name) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def carry(conn, old_id, new_id):
    """A reviewed decision keeps its original snapshots. Confirming a decision does not check the code."""
    for table, columns in (("event_snapshots", "digest, symbol, symbol_digest"), ("event_file_snapshots", "path, digest")):
        if _has_table(conn, table):
            conn.execute(f"DELETE FROM {table} WHERE event_id=?", (new_id,))
            conn.execute(f"INSERT INTO {table} (event_id, {columns}) SELECT ?, {columns} FROM {table} WHERE event_id=?",
                         (new_id, old_id))


def check(conn, root, event_id, file):
    """None means a legacy row with no content snapshot."""
    if not root or not file or not _has_table(conn, "event_snapshots"):
        return None
    row = conn.execute("SELECT * FROM event_snapshots WHERE event_id=?", (event_id,)).fetchone()
    return None if row is None else _compare(conn, Path(root).resolve(), file.replace("\\", "/"), row, source_files.read_source)


def _compare(conn, root, path, row, read):
    try:
        try:
            data = read(root, path, raise_missing=True)
        except FileNotFoundError:
            matches = conn.execute("SELECT file FROM structural_fragments WHERE source_hash=? LIMIT 2",
                                   (row["digest"],)).fetchall()
            if len(matches) == 1 and matches[0][0] != path:
                other = source_files.read_source(root, matches[0][0])
                if other is not None and _digest(other) == row["digest"]:
                    return "moved", f"may be stale: {path} moved to {matches[0][0]}"
            return "deleted", f"may be stale: {path} no longer exists"
        if data is None:
            return "unknown", f"freshness unknown: {path} is unavailable"
        if _digest(data) == row["digest"]:
            return "current", None
        if row["symbol_digest"] and _symbol_hash(path, data, row["symbol"]) == row["symbol_digest"]:
            return "current", None
        return "stale", f"may be stale: {path} changed after this was recorded"
    except (ValueError, OSError, RuntimeError):
        return "unknown", f"freshness unknown: {path} is unavailable"


# --- One answer per memory ------------------------------------------------------------------------------------------

def _git_keys(event) -> list[tuple[str, str]]:
    keys = [(link["commit"], link["path"]) for link in event.evidence or []
            if link.get("type") == "git" and link.get("commit") and link.get("path")]
    if event.commit and event.file:
        keys.append((event.commit, event.file.replace("\\", "/")))
    return list(dict.fromkeys(keys))


def _rows(conn, table, ids) -> list:
    if not _has_table(conn, table):
        return []
    return conn.execute(f"SELECT * FROM {table} WHERE event_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)).fetchall()


def assess(conn, root, events) -> dict[int, Assessment]:
    """The freshness of each event. Never raises: whatever cannot be established is unknown, not current."""
    events = list(events)
    linked = [e for e in events if e.file or _git_keys(e) or _changed_files(e.payload)]
    result = {e.id: Assessment(NOT_APPLICABLE) for e in events}
    if not linked:
        return result
    result.update({e.id: Assessment(UNKNOWN, "the freshness check failed") for e in linked})
    try:
        root = local_directory(root) if root else None
        if root is None or not root.is_dir():
            return {**result, **{e.id: Assessment(UNKNOWN, "the project folder is unavailable") for e in linked}}
        ids = [e.id for e in linked]
        snapshots = {row["event_id"]: row for row in _rows(conn, "event_snapshots", ids)}
        files: dict[int, dict[str, str]] = {}
        for row in _rows(conn, "event_file_snapshots", ids):
            files.setdefault(row["event_id"], {})[row["path"]] = row["digest"]
        states = _git_states(root, list(dict.fromkeys(key for e in linked for key in _git_keys(e))))
    except (sqlite3.Error, OSError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
        warn(exc)
        return result
    read = _reader()
    failed = None
    for event in linked:
        try:
            result[event.id] = _combine(_evidence(conn, root, event, snapshots.get(event.id), files.get(event.id, {}), states, read))
        except Exception as exc:  # noqa: BLE001 - one bad row stays unknown and must not hide the others
            failed = exc
    if failed is not None:
        warn(failed)
    return result


def _reader():
    """Many decisions name the same file. Read it once per request."""
    cache = {}

    def read(root, path, *, raise_missing=False):
        if path not in cache:
            try:
                cache[path] = source_files.read_source(root, path, raise_missing=True)
            except (OSError, ValueError, RuntimeError) as exc:
                cache[path] = exc
        if isinstance(cache[path], Exception):
            raise cache[path]
        return cache[path]
    return read


def _git_states(root, keys) -> dict:
    if not keys:
        return {}
    from memory import evidence

    return {key: evidence.freshness(root, key[1], value) for key, value in evidence.git_objects(root, keys).items()}


def _evidence(conn, root, event, snapshot, files, git_states, read):
    """Every comparison TRACE can make for one event, as (state, reason) pairs."""
    path = event.file.replace("\\", "/") if event.file else None
    if snapshot is not None and path:
        yield _compare(conn, root, path, snapshot, read)
    elif path and not event.commit:
        yield _without_snapshot(root, event, path)
    for commit, name in _git_keys(event):
        if name in files and name in _changed_files(event.payload):
            continue  # The agent went on editing after this commit. The saved copy is what was decided.
        state = git_states.get((commit, name), UNKNOWN)
        yield state, {STALE: f"may be stale: {name} changed since commit {commit[:12]}",
                      UNKNOWN: f"freshness unknown: {name} cannot be compared with commit {commit[:12]}"}.get(state)
    for name in _changed_files(event.payload):
        yield _compare_changed(root, name, files.get(name), read)
    if _changed(event.payload).get("more_files"):
        yield UNKNOWN, "freshness unknown: more files changed with this decision than TRACE compares"


def _compare_changed(root, name, digest, read):
    if digest is None:
        return UNKNOWN, f"freshness unknown: {name} was not saved with this decision"
    try:
        data = read(root, name, raise_missing=True)
    except FileNotFoundError:
        return (CURRENT, None) if digest == _ABSENT else ("deleted", f"may be stale: {name} no longer exists")
    except (OSError, ValueError, RuntimeError):
        data = None
    if digest == _ABSENT:
        return STALE, f"may be stale: {name} was created again after this was recorded"
    if data is None or digest == _UNREADABLE:
        return UNKNOWN, f"freshness unknown: {name} is unavailable"
    return (CURRENT, None) if _digest(data) == digest else (STALE, f"may be stale: {name} changed after this was recorded")


def _without_snapshot(root, event, path):
    """Events from before snapshots, or whose file could not be read then. Only the file's age is known."""
    try:
        info = source_files.regular_file(root, path, raise_missing=True)
        if info is None:
            return UNKNOWN, f"freshness unknown: {path} is unavailable"
        recorded = datetime.fromisoformat(event.timestamp)
        recorded = recorded if recorded.tzinfo else recorded.replace(tzinfo=timezone.utc)
        if info.st_mtime > recorded.timestamp() + 1:
            return STALE, f"may be stale: {path} changed after this was recorded"
    except FileNotFoundError:
        return "deleted", f"may be stale: {path} no longer exists"
    except (OSError, ValueError, RuntimeError, TypeError):
        pass
    return UNKNOWN, f"freshness unknown: no snapshot of {path} was saved"


def _combine(found) -> Assessment:
    found = list(found)
    for states in (("stale", "deleted", "moved"), (UNKNOWN,)):
        for state, reason in found:
            if state in states:
                reason = " ".join((reason or "").split())[:_MAX_REASON]
                return Assessment(UNKNOWN, reason) if state == UNKNOWN else Assessment(STALE, reason, state)
    # Anything other than a finished comparison is a mistake in this module, never proof of being current.
    return Assessment(CURRENT) if found and all(state == CURRENT for state, _ in found) else Assessment(UNKNOWN)
