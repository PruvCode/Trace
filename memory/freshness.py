"""Compare linked evidence with the working tree, including same-timestamp edits."""
import ast
import hashlib
from pathlib import Path

from memory import source_files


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


def capture(conn, root, event_id, event):
    if not event["file"] or event["source"] != "agent" or event["commit"]:
        return
    if root is None:
        db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
        if db.parent.name != ".agent-memory":
            return
        root = db.parent.parent
    path = event["file"].replace("\\", "/")
    try:
        data = source_files.read_source(root.resolve(), path)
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


def check(conn, root, event_id, file):
    """None means a legacy row with no content snapshot."""
    if not root or not file or not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_snapshots'"
    ).fetchone():
        return None
    row = conn.execute("SELECT * FROM event_snapshots WHERE event_id=?", (event_id,)).fetchone()
    if row is None:
        return None
    path = file.replace("\\", "/")
    root = root.absolute()
    try:
        try:
            data = source_files.read_source(root, path, raise_missing=True)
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
