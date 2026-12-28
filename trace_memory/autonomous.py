"""Short-lived global hook and detached index refresh for approved projects."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

from memory import context_engine, context_manager, decisions, dialogue, store, source_files, synthetic
from memory.local_directory import local_directory
from memory.opencode_files import atomic_write_text, require_local_paths
from memory.opencode_service import LockHandle
from memory.task_library import local_git
from trace_memory import enrollment as en, native


def switched_off(path, config, host):
    """Whether the user kept this folder out of automatic memory."""
    return any(path.is_relative_to(p) for p in config["excluded"]) or any(
        (p / flag).exists() for p in (path, *path.parents) for flag in (".trace-off", f".trace-off-{host}"))


def session_folder(cwd, host):
    """A chat belongs to the folder it started in, so moving elsewhere must not save it in another project."""
    start = native.start_folder(host)
    if start and any(native.receipt_path(p, host).exists() for p in (Path(start), *Path(start).parents)):
        return start  # That project's own hooks save this chat.
    if start is None or scope(start, host) is None or not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return cwd
    config = en.integrations._object(en.integrations._read(en.HOME, en.POLICY) or "{}")
    try:
        path = local_directory(cwd)
    except (ValueError, OSError):
        return start if Path(cwd) == Path(cwd).parent else cwd  # Only the filesystem root is known to be harmless.
    return cwd if switched_off(path, config, host) else start


def scope(cwd, host, python=None):
    if not en.POLICY.is_file() or not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return
    config = en.integrations._object(en.integrations._read(en.HOME, en.POLICY) or "{}")
    if host not in config.get("hosts", []) or config["python"] != (python or sys.executable):
        return
    try:
        path = local_directory(cwd)
    except (ValueError, OSError):
        return
    if any(part in source_files.SKIP_DIRS for part in path.parts):
        return
    if not path.is_dir() or path.is_relative_to(en.BASE) or any(path.is_relative_to(p) for p in config["excluded"]):
        return
    roots = [Path(p) for p in config["roots"] if path.is_relative_to(p)]
    if not roots:
        return
    base = max(roots, key=lambda p: len(p.parts))
    chain = [p for p in (path, *path.parents) if p.is_relative_to(base)]
    if any((p / flag).exists() for p in chain for flag in (".trace-off", f".trace-off-{host}")):
        return
    root = next((p for p in chain if (p / ".git").exists() or (p / ".trace-root").is_file()), None)
    scratch = en.scratch_folder()
    if root is None and path.is_relative_to(scratch) and len(path.relative_to(scratch).parts) >= 3:
        session = scratch.joinpath(*path.relative_to(scratch).parts[:3])
        root = session if session in chain[:-1] else None
    elif root is None and path.is_relative_to(scratch) and path != base:
        return  # An account or organization folder holds many unrelated sessions.
    if root is None and config.get("single"):
        root = base
    if root is None:
        if path == base:
            return
        root = chain[-2]
    if root == en.HOME or native.receipt_path(root, host).exists():
        return
    if (root / ".git").exists() and local_git(root, "ls-files", "--", ".agent-memory"):
        return
    return root, config


def identity(root):
    info = root.stat()
    branch = "folder"
    if (root / ".git").exists():
        try:
            branch = local_git(root, "symbolic-ref", "--short", "-q", "HEAD").strip().decode()
        except ValueError:
            branch = local_git(root, "rev-parse", "HEAD").strip().decode()
    birth = getattr(info, "st_birthtime_ns", getattr(info, "st_birthtime", ""))
    return hashlib.sha256(f"{info.st_dev}:{info.st_ino}:{birth}:{branch}".encode()).hexdigest()


def active_path(root):
    """Resolve the same database in fresh CLI calls and long-running MCP servers."""
    folder = root / ".agent-memory"
    marker = folder / "initial-scope"
    if not os.path.lexists(marker):
        return folder / "memory.db"
    require_local_paths(root, folder, marker)
    if en.POLICY.is_file():
        policy = en.integrations._object(en.integrations._read(en.HOME, en.POLICY) or "{}")
        exclusions = tuple(map(Path, policy["excluded"]))
        if any(root.is_relative_to(path) for path in exclusions):
            raise ValueError("TRACE project is excluded")
        source_files.set_auto_scope(root, exclusions)
    initial = en.integrations._read(root, marker)
    key = identity(root)
    return folder / ("memory.db" if initial == key else key + ".db")


def database(root, key):
    folder = root / ".agent-memory"
    marker = folder / "initial-scope"
    ignore = folder / ".gitignore"
    require_local_paths(root, folder, marker, ignore)
    folder.mkdir(mode=0o700, exist_ok=True)
    if not ignore.exists():
        atomic_write_text(ignore, "*\n")
    if (root / ".git").exists():
        local_git(root, "check-ignore", "-q", ".agent-memory/memory.db")
    if not marker.exists():
        atomic_write_text(marker, key)
    db = store.require_local_storage(root, active_path(root))
    if identity(root) != key:
        raise ValueError("Workspace changed during activation")
    if not db.exists() or db.stat().st_size == 0:
        with closing(store.connect(db)) as conn:
            store.init_schema(conn)
        state = db.with_suffix(".index.json")
        require_local_paths(root, state)
        state.unlink(missing_ok=True)
    return db


def refresh(root, db, config, key, host=None):
    from memory import lookup, semantic, structural
    import resource

    def allowed():
        if host is not None and scope(str(root), host) != (root, config):
            return False
        return en.POLICY.is_file() and key == identity(root) and not (root / ".trace-off").exists()

    started = time.monotonic()
    state = db.with_suffix(".index.json")
    guard = db.with_suffix(".worker")
    require_local_paths(root, state, guard)
    lock = LockHandle(guard)
    if not lock.acquire(wait=1):
        return
    try:
        if hasattr(os, "nice"):
            os.nice(10)
        try:
            previous = json.loads(en.integrations._read(root, state) or "{}")
        except json.JSONDecodeError:
            previous = {}
        atomic_write_text(state, json.dumps({"status": "indexing", "pid": os.getpid()}))
        source_files.set_auto_scope(root, tuple(map(Path, config["excluded"])))
        for attempt in range(3):
            if not allowed():
                return
            stamp = structural.get_current_fingerprint(root)
            if not allowed():
                return
            with closing(store.connect(db)) as conn:
                latest = conn.execute("SELECT max(id) FROM transcript_messages").fetchone()[0]
                event_id = conn.execute("SELECT max(id) FROM events").fetchone()[0]
            if previous.get("stamp") != stamp:
                structural.index_workspace(root, db)
                if not allowed():
                    return
            with closing(store.connect(db)) as conn:
                embed = config["semantic"] or semantic.packaged()
                if embed and (
                    previous.get("event_id") != event_id
                    or previous.get("latest") != latest
                    or previous.get("stamp") != stamp
                    or not previous.get("semantic")
                ):
                    try:
                        semantic.rebuild(conn, root, transcripts=True)
                    except ValueError as exc:
                        if "changed during embedding" not in str(exc) or attempt == 2:
                            raise
                        time.sleep(0.25)
                        continue
                elif previous.get("stamp") != stamp:
                    lookup.rebuild_terms(conn, root)
                after = conn.execute("SELECT max(id) FROM transcript_messages").fetchone()[0]
            previous = dict(status="ready", stamp=stamp, latest=latest, event_id=event_id, semantic=embed)
            if latest == after and allowed() and structural.get_current_fingerprint(root) == stamp:
                previous["peak_rss"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                previous["elapsed_ms"] = round(1000 * (time.monotonic() - started))
                atomic_write_text(state, json.dumps(previous))
                return
        atomic_write_text(state, '{"status":"pending"}')
    except Exception as exc:
        atomic_write_text(state, json.dumps(dict(status="retry", error=type(exc).__name__)))
    finally:
        lock.release()


def evidence(root, db, text, session):
    """Keep exact code, optional semantic discovery and history on their existing routes."""
    from memory import git_events, lookup, query_intelligence, redact, synthetic
    import re

    query = redact.redact_text(text)[:2000]
    block = dialogue.deliver(db, session, query)
    eng = query_intelligence.analyze(query)
    route, _ = context_manager.assess_activation(eng, has_relevant_memory=bool(block))
    if route == "BYPASS":
        return block
    detail = {}
    history = re.search(r"\b(commits?|git history|who changed|last changed)\b", query, re.I)
    code = (
        eng.symbols
        or eng.mentioned_paths
        or re.search(
            r"\b(implementation|function|defined|callers?|dependencies|imports?|stack trace|where in|which file)\b",
            query,
            re.I,
        )
    )
    if not (history or code):
        return block
    try:
        if history and (root / ".git").exists() and not source_files.auto_exclusions:
            detail["commits"] = [
                item["sha"][:12]
                for item in git_events.get_git_history(
                    root, path=next(iter(eng.mentioned_paths), None), limit=3, max_commits=3
                )
            ]
        if code:
            with closing(store.connect(db)) as conn:
                rows, confidence = lookup.ranked_file_candidates(conn, root, query, limit=4)
                detail["confidence"] = confidence["status"]
                detail["locations"] = [
                    {k: r[k] for k in ("path", "symbol", "lines", "channels")}
                    for r in rows
                    if source_files.regular_file(root, r["path"])
                ][:3]
    except (ValueError, OSError, KeyError, sqlite3.Error):
        return block
    extra = synthetic.render_evidence(redact.redact_value(detail))
    combined = (block + "\n" + extra).strip()
    return combined if len(combined) <= dialogue.MAX_CONTEXT_CHARS else block


def unavailable(cwd, host):
    """Why automatic memory does not run here, or nothing when project setup already covers the folder."""
    config = en.integrations._object(en.integrations._read(en.HOME, en.POLICY) or "{}")
    if host not in config.get("hosts", []) or not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return ""
    path = Path(cwd).resolve()
    if any(native.receipt_path(p, host).exists() for p in (path, *path.parents)):
        return ""
    if switched_off(path, config, host):
        return "the user turned it off for this folder, so nothing is saved or recalled."
    if any(path.is_relative_to(p) for p in config["roots"]):
        return "this folder cannot hold project memory, so nothing is saved or recalled. `trace doctor` checks the setup."
    return ("this folder is outside the folders the user approved, so nothing is saved or recalled. "
            "Only the user can add it, by running `trace bootstrap` in a terminal.")


def coverage(project, host):
    """Automatic memory for ``trace doctor``: is it on, are its hooks still there and does it cover this folder?"""
    if not en.POLICY.is_file():
        return {"status": "off", "detail": en.NEW_PROJECTS}
    config = en.integrations._object(en.integrations._read(en.HOME, en.POLICY) or "{}")
    if host not in config.get("hosts", []):
        return {"status": "off", "detail": en.NEW_PROJECTS}
    hooks = en.integrations._object(en.integrations._read(en.HOME, en._settings(host)) or "{}").get("hooks", {})
    entry = en._entry(config["commands"][host])
    missing = [event for event in en.events(host) if entry not in hooks.get(event, [])]
    if missing or not Path(config["python"]).is_file():
        return {"status": "hooks-missing" if missing else "runtime-missing", "missing": missing,
                "detail": "Run `trace bootstrap` in a terminal and choose auto to repair this."}
    selected = scope(str(project), host, config["python"])
    if selected:
        return {"status": "covers-this-folder", "workspace": str(selected[0])}
    reason = unavailable(str(project), host)
    return {"status": "not-covered" if reason else "project-setup", **({"detail": reason} if reason else {})}


def _reply(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}} if text else {}


def handle(host, payload):
    event = payload.get("hook_event_name")
    session = native._identifier(payload.get("session_id"))
    if not session or event not in en.events(host) or payload.get("agent_id") or payload.get("agent_type"):
        return {}
    payload = {**payload, "cwd": session_folder(payload.get("cwd"), host)}
    if event == en.START:
        selected = scope(payload["cwd"], host)
        if not selected:
            return {}
        status = dialogue.availability(active_path(selected[0]), f"{host}:{session}")
        return _reply(event, f"{status}\n\n{dialogue.INTRODUCTION}")
    stopped = event == "Stop"
    text = native._text(payload.get("last_assistant_message" if stopped else "prompt"))
    if not text.strip() or payload.get("stop_hook_active"):
        return {}
    selected = scope(payload.get("cwd"), host)
    named = not stopped and dialogue.names_trace(text)
    if not selected:
        reason = unavailable(payload["cwd"], host) if named else ""
        return _reply(event, dialogue.availability(None, reason=reason)) if reason else {}
    root, config = selected
    if not stopped and text.strip().casefold() == "disable trace automatic memory":
        en.revoke()
        return {}
    key = identity(root)
    source_files.set_auto_scope(root, tuple(map(Path, config["excluded"])))
    if config["semantic"]:
        os.environ["TRACE_SEMANTIC_MODEL_DIR"] = str(en.MODEL)
    else:
        os.environ.pop("TRACE_SEMANTIC_MODEL_DIR", None)
    os.environ.pop("TRACE_CODE_MODEL_DIR", None)
    os.environ["TRACE_CONTEXT_DELIVERY_MODE"] = "adaptive"
    model = payload.get("model")
    if isinstance(model, dict):
        model = model.get("id")
    if not model and host == "claude":
        model = os.environ.get("ANTHROPIC_MODEL")
    os.environ["TRACE_MODEL_ID"] = native._identifier(model) or "unknown"
    profile = context_engine.resolve_model_profile(os.environ["TRACE_MODEL_ID"])
    os.environ["TRACE_CONTEXT_BUDGET"] = str(profile.validated_budget)
    os.environ["TRACE_RENDERER"] = profile.preferred_renderer
    session = host + ":" + session
    guard = root / ".agent-memory" / "activation.lock"
    require_local_paths(root, guard)
    lock = LockHandle(guard)
    if not lock.acquire(wait=3):
        return {}
    try:
        if scope(payload["cwd"], host) != selected or key != identity(root):
            return {}
        db = database(root, key)
        turn = native._identifier(payload.get("turn_id") or payload.get("prompt_id"))
        if scope(payload["cwd"], host) != selected or key != identity(root):
            return {}
        if not stopped:
            decisions.before_turn(db, session)
        (dialogue.capture_mid_turn if stopped else dialogue.open_turn)(db, host, session, turn, payload)
        dialogue.capture(db, host, session, "assistant" if stopped else "user", text, turn)
    finally:
        lock.release()
    subprocess.Popen(
        [sys.executable, "-I", "-m", "trace_memory.autonomous", "worker", host, key],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=root,
        start_new_session=True,
    )
    if stopped:
        decisions.after_turn(db, root, session)
        return {}
    from memory import semantic

    started = time.monotonic()
    block = evidence(root, db, text, session)
    metrics = db.with_suffix(".recall.json")
    require_local_paths(root, metrics)
    atomic_write_text(
        metrics,
        json.dumps(
            dict(
                elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                model_loaded=bool(semantic._open_model.cache_info().currsize),
                model_supplied=os.environ["TRACE_MODEL_ID"] != "unknown",
                profile=profile.model_id,
                budget_tokens=profile.validated_budget,
                renderer=profile.preferred_renderer,
                chars=len(block),
            )
        ),
    )
    if scope(payload["cwd"], host) != selected or identity(root) != key:
        return {}
    # Claude Code already got the introduction when the chat started.
    notice = "\n\n".join(filter(None, [dialogue.availability(db, session) if named else "",
                                       dialogue.notices(db, session, text, introduce=host != "claude")]))
    if not block or len(block) > dialogue.MAX_CONTEXT_CHARS:
        return _reply(event, notice)
    epoch = os.environ["TRACE_MODEL_ID"] or "unknown"
    card = {"code": block}
    with closing(store.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # ``deliver`` already left out what this chat knows. A memory it sends again changed since, for example became
        # current again, and an identical older block must not hide that.
        fresh = [card] if block.startswith(synthetic.SYNTHETIC_LABEL) else context_manager.filter_delta(
            conn, root, session, epoch, [card])[0]
        if not fresh:
            return _reply(event, notice)
        context_manager.record_delivered(conn, root, session, epoch, fresh)
    return _reply(event, f"{block}\n\n{notice}".strip())


def main():
    os.umask(0o077)
    worker = sys.argv[1] == "worker"
    client = sys.argv[2] if worker else sys.argv[1]
    host = next((name for name in en.HOSTS if name == client), None)
    if host is None:
        print("{}")
        return
    if worker:
        signal.alarm(300)
        key = sys.argv[3]
        cwd = Path.cwd()
        selected = scope(str(cwd), host)
        if selected and selected[0] == cwd and identity(cwd) == key:
            root, config = selected
            refresh(root, database(root, key), config, key, host)
        return
    try:
        raw = sys.stdin.buffer.read(native.MAX_PAYLOAD_BYTES + 1)
        result = handle(host, json.loads(raw)) if len(raw) <= native.MAX_PAYLOAD_BYTES else {}
    except Exception as exc:
        print("TRACE unavailable:", type(exc).__name__, file=sys.stderr)
        result = {}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
