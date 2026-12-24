"""Install and reconcile TRACE's entries without taking over host settings."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from pathlib import Path

from memory.local_directory import local_directory
from memory.opencode_files import remove_managed
from memory.opencode_files import atomic_write_text, integration_marker, require_local_paths
from memory.opencode_service import DISABLED_FILE, LockHandle, default_opencode_db_path, get_service
from trace_memory import project as projects
from trace_memory.native import HOOK_HOSTS, privacy_state, receipt_path
from trace_memory.project import require_local_db

HOSTS = (*HOOK_HOSTS, "opencode")
NAME = "trace-memory"
BEGIN = "# BEGIN TRACE MEMORY (managed)"
END = "# END TRACE MEMORY (managed)"
BLOCK = re.compile(r"(?m)^" + re.escape(BEGIN) + r"\r?\n.*?^" + re.escape(END) + r"(?:\r?\n|$)", re.S)
CONFIG_LIMIT = 2 * 1024 * 1024


def agent_binary(host: str) -> str | None:
    names = ("agy", "antigravity", "antigravity-ide") if host == "antigravity" else (host,)
    # Desktop executables often aren't on PATH.
    candidates = [shutil.which(name) for name in names]
    if host == "antigravity":
        if os.name == "nt":
            local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
            programs = local / "Programs"
            candidates.append(str(local / "agy/bin/agy.exe"))
            candidates += [str(programs / folder / f"{folder}.exe") for folder in ("Antigravity", "Antigravity IDE")]
        elif sys.platform == "darwin":
            candidates += [
                str(base / f"{name}.app/Contents/MacOS/{name}")
                for base in (Path("/Applications"), Path.home() / "Applications")
                for name in ("Antigravity", "Antigravity IDE")
            ]
    return next((os.path.abspath(path) for path in candidates if path and Path(path).is_file()), None)


def _read(project: Path, path: Path) -> str | None:
    require_local_paths(project, path)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"expected regular configuration file at {path}")
    with path.open("rb") as handle:
        contents = handle.read(CONFIG_LIMIT + 1)
    if len(contents) > CONFIG_LIMIT:
        raise ValueError(f"configuration exceeds {CONFIG_LIMIT} bytes at {path}")
    return contents.decode("utf-8")


def _object(raw: str) -> dict:
    def unique(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("duplicate JSON configuration key")
        return out

    def reject_constant(_value):
        raise ValueError("invalid JSON constant")

    value = json.loads(raw or "{}", object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("configuration must be a JSON object")
    return value


def _json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def _dict(value: object, key: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be a JSON object")
    return value


def _command(mode: str, host: str, project: Path) -> list[str]:
    return [sys.executable, "-I", "-m", "trace_memory.native", mode, host, str(project)]


def mcp_entry(project: Path, host: str = "mcp") -> dict:
    command, *args = _command("mcp", host, project)
    return {"command": command, "args": args}


def _hook(host: str, event: str, project: Path) -> dict:
    command, *args = [*_command("hook", host, project), event]
    handler = {"type": "command", "timeout": 10}
    if host == "claude":
        return {**handler, "command": command, "args": args}
    if os.name != "nt":
        return {**handler, "command": shlex.join([command, *args])}
    if host == "codex":
        # The default Windows shell for supported Codex releases is PowerShell.
        quoted = ["'" + re.sub(r"['\u2018-\u201b]", lambda match: match[0] * 2, part) + "'"
                  for part in (command, *args)]
        return {**handler, "command": "& " + " ".join(quoted)}
    # Antigravity documents a shell string, but does not document which Windows shell it uses.
    # Forward slashes and double quotes work with both cmd and bash. Reject shell expansions.
    command, *args = (part.replace("\\", "/") for part in (command, *args))
    if any(re.search(r'[%!$"`\\\r\n]', part) for part in (command, *args)):
        raise ValueError("Antigravity hook paths on Windows cannot contain shell expansion characters")
    return {**handler, "command": " ".join(f'"{part}"' for part in (command, *args))}


def _paths(host: str) -> tuple[str, str]:
    return {
        "codex": (".codex/hooks.json", ".codex/config.toml"),
        "claude": (".claude/settings.local.json", ".mcp.json"),
        "antigravity": (".agents/hooks.json", ".agents/mcp_config.json"),
    }[host]


def _entries(host: str, project: Path) -> dict:
    events = ("PreInvocation",) if host == "antigravity" else ("UserPromptSubmit", "Stop")
    hooks = {event: [_hook(host, event, project)] for event in events}
    if host != "antigravity":
        hooks = {event: {"hooks": handlers} for event, handlers in hooks.items()}
    mcp = mcp_entry(project, host)
    if host == "codex":
        mcp = (f"[mcp_servers.{NAME}]\n"
               f"command = {json.dumps(mcp['command'], ensure_ascii=False)}\n"
               f"args = {json.dumps(mcp['args'], ensure_ascii=False)}\n")
    elif host == "claude":
        mcp["type"] = "stdio"
    return {"hooks": hooks, "mcp": mcp}


def _edit_toml(raw: str | None, before: str | None, after: str | None) -> str | None:
    original = raw or ""
    old = tomllib.loads(original)
    blocks = list(BLOCK.finditer(original))
    block = blocks[0] if len(blocks) == 1 else None
    servers = old.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise ValueError("mcp_servers must be a TOML table")
    actual = None
    if block:
        for candidate in (before, after):
            if candidate and block.group().replace("\r\n", "\n") == BEGIN + "\n" + candidate + END + "\n":
                actual = candidate
                break
    if (bool(blocks) != bool(actual) or (NAME in servers) != bool(actual)
            or (actual and servers[NAME] != tomllib.loads(actual)["mcp_servers"][NAME])):
        raise ValueError("the Codex TRACE server entry conflicts with an existing or edited entry")
    if actual == after:
        return raw
    # Keep all original bytes and line endings outside TRACE's marked section.
    newline = "\r\n" if "\r\n" in original else "\n"
    replacement = (BEGIN + "\n" + after + END + "\n").replace("\n", newline) if after else ""
    if block:
        changed = original[:block.start()] + replacement + original[block.end():]
    else:
        changed = original + (newline if original and not original.endswith("\n") else "") + replacement
    effective = tomllib.loads(changed)
    # A marker could occur inside a multiline TOML value. Check the full semantic diff.
    expected = tomllib.loads(original)
    if after:
        expected.setdefault("mcp_servers", {})[NAME] = tomllib.loads(after)["mcp_servers"][NAME]
    else:
        del expected["mcp_servers"][NAME]
        if not expected["mcp_servers"] and "mcp_servers" not in effective:
            del expected["mcp_servers"]
    if expected != effective:
        raise ValueError("the generated TOML would alter settings outside TRACE")
    return changed


def _edit_json(raw: str | None, host: str, kind: str, before: dict | None, after: dict | None) -> str | None:
    config = _object(raw or "")
    if kind == "hooks" and host != "antigravity":
        hooks = _dict(config.get("hooks", {}), "hooks")
        for event in sorted(set(before or ()) | set(after or ())):
            groups = hooks.get(event, [])
            if not isinstance(groups, list):
                raise ValueError(f"{event} must be a hook list")
            old, new = (before or {}).get(event), (after or {}).get(event)
            owned = [group for group in groups if group is not None and (group == old or group == new)]
            # Catch hand-edited TRACE handlers, including edits to a handler's enclosing group.
            for group in groups:
                if group not in owned and re.search(r"trace_memory\.native.*hook", json.dumps(group)):
                    raise ValueError(f"TRACE {event} handler was edited")
            if len(owned) > 1:
                raise ValueError(f"multiple TRACE {event} handlers")
            if owned != ([new] if new else []):
                if owned:
                    index = groups.index(owned[0])
                    groups[index:index + 1] = [new] if new else []
                elif new:
                    groups.append(new)
                if groups:
                    hooks[event] = groups
                else:
                    hooks.pop(event, None)
        if hooks:
            config["hooks"] = hooks
        elif before:
            config.pop("hooks", None)
    else:
        scope = _dict(config.get("mcpServers", {}), "mcpServers") if kind == "mcp" else config
        if NAME in scope and scope[NAME] != before and scope[NAME] != after:
            raise ValueError("the trace-memory entry conflicts with an existing or edited entry")
        if after:
            scope[NAME] = after
        else:
            scope.pop(NAME, None)
        if kind == "mcp":
            if scope:
                config["mcpServers"] = scope
            elif before:
                config.pop("mcpServers", None)
    return raw if config == _object(raw or "") else _json(config)


def _plan(project: Path, host: str, before: dict, after: dict, created: set[str] | None = None) -> list:
    edits = []
    for kind, name in zip(("hooks", "mcp"), _paths(host), strict=True):
        path = project / name
        raw = _read(project, path)
        old, new = before.get(kind), after.get(kind)
        try:
            if path.suffix == ".toml":
                updated = _edit_toml(raw, old, new)
            else:
                updated = _edit_json(raw, host, kind, old, new)
            if not after and name in (created or ()) and updated is not None:
                empty = not updated.strip() if path.suffix == ".toml" else not _object(updated)
                if empty:
                    updated = None
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        edits.append((path, raw, updated))
    return edits


def _receipt(project: Path, host: str) -> dict:
    raw = _read(project, receipt_path(project, host))
    if raw is None:
        return {}
    data = _object(raw)
    created = data.get("created_files", [])
    if (data.get("host") != host or data.get("project") != str(project)
            or data.get("phase") not in ("installed", "pending")
            or not isinstance(data.get("entries"), dict)
            or not isinstance(data.get("target"), dict)
            or not isinstance(data.get("previous"), dict)
            or not isinstance(created, list) or any(name not in _paths(host) for name in created)):
        raise ValueError(f"invalid or moved TRACE {host} receipt")
    return data


def _apply(project: Path, edits: list) -> None:
    for path, original, updated in edits:
        if original != updated:
            if _read(project, path) != original:
                raise ValueError(f"{path} changed during setup. Retry after closing the host.")
            if updated is None:
                remove_managed(path)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(path, updated)


def _save(project: Path, host: str, phase: str, entries: dict, target: dict, previous: dict,
          created: set[str]) -> None:
    path = receipt_path(project, host)
    require_local_paths(project, path)
    atomic_write_text(path, _json({
        "host": host, "project": str(project), "phase": phase,
        "entries": entries, "target": target, "previous": previous, "created_files": sorted(created),
    }))


def _reconcile(project: Path, host: str, action: str) -> dict:
    receipt = _receipt(project, host)
    created = set(receipt.get("created_files", []))
    if receipt.get("phase") == "pending":
        # Resume a partially applied change, then apply the requested operation.
        _apply(project, _plan(project, host, receipt["entries"], receipt["target"], created))
        if not receipt["target"]:
            remove_managed(receipt_path(project, host))
        else:
            _save(project, host, "installed", receipt["target"], {}, receipt["previous"], created)
        receipt = _receipt(project, host)
        created = set(receipt.get("created_files", []))
    before = receipt.get("entries", {})
    if action != "install" and not before:
        return {"status": "absent"}
    if action == "rollback":
        after = receipt["previous"]
        if after:
            previous = tomllib.loads(after["mcp"])["mcp_servers"][NAME] if host == "codex" else after["mcp"]
            if not Path(previous["command"]).is_file():
                raise ValueError("Previous runtime is missing. Reinstall the reviewed prior wheel and run trace update.")
    else:
        after = {} if action == "uninstall" else _entries(host, project)
    edits = _plan(project, host, before, after, created)
    same = before == after and all(old == new for _, old, new in edits)
    if same:
        if after and not require_local_db(project).is_file():
            _initialize(project)
        return {"status": "unchanged", "files": list(_paths(host))}
    if after:
        _initialize(project)
        created.update(path.relative_to(project).as_posix() for path, old, new in edits
                       if old is None and new is not None)
    previous = before if action in ("install", "update") and before != after else receipt.get("previous", {})
    if action == "rollback":
        previous = {}
    _save(project, host, "pending", before, after, previous, created)
    _apply(project, edits)
    if not after:
        remove_managed(receipt_path(project, host))
    else:
        _save(project, host, "installed", after, {}, previous, created)
    return {"status": "configured" if after else "removed", "files": list(_paths(host))}


def _initialize(project: Path) -> None:
    from contextlib import closing
    from memory import store

    db = require_local_db(project)
    if not db.is_file():
        db.parent.mkdir(mode=0o700, exist_ok=True)
        # The file is private on POSIX. Windows uses the directory's inherited ACL.
        fd = os.open(db, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    with closing(store.connect(db)) as conn:
        store.init_schema(conn)


@contextmanager
def _lock(project: Path):
    path = receipt_path(project, "codex").with_name("integration.lock")
    _read(project, path)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    lock = LockHandle(path)
    if not lock.acquire(wait=3):
        raise ValueError("another TRACE installer is working in this project")
    try:
        yield
    finally:
        lock.release()


def _opencode_config(project: Path) -> dict:
    return _object(_read(project, project / "opencode.json") or "")


def _opencode_installed(project: Path) -> bool:
    from memory.opencode_plugin import is_owned_plugin, is_trace_plugin_entry, plugin_path, plugin_v2_dir
    from memory.opencode_transparent import _is_trace_mcp

    config = _opencode_config(project)
    for target in (plugin_path(project), plugin_v2_dir(project) / "index.js"):
        require_local_paths(project, target)
        if target.is_file() and is_owned_plugin(target):
            return True
    if any(is_trace_plugin_entry(entry) for key in ("plugin", "plugins")
           if isinstance(config.get(key), list) for entry in config[key]):
        return True
    mcp = config.get("mcp")
    if not isinstance(mcp, dict):
        return False
    servers = mcp.get("servers")
    return _is_trace_mcp(mcp.get(NAME)) or (isinstance(servers, dict) and _is_trace_mcp(servers.get(NAME)))


def opencode_runtime(project):
    from memory.opencode_transparent import _is_trace_mcp

    config = _opencode_config(project)
    mcp = config.get("mcp", {})
    if isinstance(mcp, dict):
        for scope in (mcp, mcp.get("servers")):
            if isinstance(scope, dict) and _is_trace_mcp(scope.get(NAME)):
                return scope[NAME]["command"][0]
    # Plugin-only OpenCode installations intentionally omit the MCP server.
    # Read only the generated constant. Never execute the plugin for discovery.
    from memory import opencode_plugin as plugin

    for key, entry, target in (
        ("plugin", plugin.plugin_uri(project), plugin.plugin_path(project)),
        ("plugins", plugin.plugin_v2_entry(), plugin.plugin_v2_dir(project) / "index.js"),
    ):
        entries = config.get(key)
        if isinstance(entries, list) and entry in entries:
            raw = _read(project, target)
            if raw and plugin.is_owned_plugin(target):
                match = re.search(r"^const TRACE_PYTHON = (.+);$", raw, re.MULTILINE)
                if match:
                    runtime = json.loads(match[1])
                    if isinstance(runtime, str) and Path(runtime).is_absolute():
                        return runtime
    return None


def _opencode_major(project: Path) -> int | None:
    path = agent_binary("opencode")
    if not path or Path(path).resolve().is_relative_to(project):
        return None
    try:
        result = subprocess.run(
            [path, "--version"], cwd=sys.base_prefix, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=6, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(rb"(?m)^(?:opencode v?)?(\d+)\.\d+\.\d+", result.stdout)
    if match and int(match[1]) not in (1, 2):
        raise ValueError("OpenCode integration supports major versions 1 and 2")
    return int(match[1]) if match else None


def _opencode(project: Path, remove: bool) -> dict:
    if remove:
        if not _opencode_installed(project):
            return {"status": "absent"}
        result = projects.teardown_opencode(project)
        failed = result["config"]["status"] in ("kept", "not-attempted")
        return {"status": "error" if failed else "removed", **result}
    _opencode_config(project)
    major = _opencode_major(project)
    require_local_db(project)
    result = projects.setup_opencode_transparent(project, major=major, preserve_pause=True)
    monitoring = result["monitoring"]
    # The first host launch creates opencode.db; the native plugin starts capture on demand.
    if monitoring["status"] in ("started", "already_running", "disabled"):
        status = "configured"
    else:
        status = "awaiting-first-run" if not default_opencode_db_path().exists() else "error"
    return {"status": status, **result}


def _hooks_disabled(project: Path) -> str | None:
    """Name the Claude Code setting that keeps TRACE's hooks from running."""
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    managed = {"darwin": "/Library/Application Support/ClaudeCode", "win32": "C:/Program Files/ClaudeCode"}
    policy = Path(managed.get(sys.platform, "/etc/claude-code")) / "managed-settings.json"
    found = None
    for path in (user / "settings.json", project / ".claude/settings.json", project / ".claude/settings.local.json", policy):
        try:
            data = _object(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if path == policy and data.get("allowManagedHooksOnly") is True:
            return f"allowManagedHooksOnly in {path}"
        if isinstance(data.get("disableAllHooks"), bool):  # The last file that sets it wins.
            found = f"disableAllHooks in {path}" if data["disableAllHooks"] else None
    return found


def _doctor(project: Path, host: str) -> dict:
    binary = agent_binary(host)
    if host == "opencode":
        if not _opencode_installed(project):
            return {"status": "absent", "binary": binary}
        service = get_service(project)
        runtime = opencode_runtime(project)
        status = "drift" if not runtime else ("configured" if Path(runtime).is_file() else "runtime-missing")
        return {"status": status, "binary": binary, "runtime": runtime, "runtime_current": runtime == sys.executable,
                "capture": service.status(cleanup_stale=False)["status"],
                "recall_disabled": integration_marker(project).exists(),
                "capture_disabled": (integration_marker(project).parent / DISABLED_FILE).exists()}
    receipt = _receipt(project, host)
    if not receipt:
        from memory import worktrees

        main = worktrees.main_checkout(project)
        hint = {"detail": f"This is a linked worktree of {main}, which has its own TRACE setup. Run `trace bootstrap` here "
                          "too. `trace worktrees on` shares conversations between them."
                } if main and receipt_path(main, host).is_file() else {}
        return {"status": "absent", "binary": binary, **hint}
    if receipt["phase"] == "pending":
        return {"status": "pending", "binary": binary}
    entries = receipt["entries"]
    drift = any(old != new for _, old, new in _plan(project, host, entries, entries))
    runtime = tomllib.loads(entries["mcp"])["mcp_servers"][NAME] if host == "codex" else entries["mcp"]
    executable = Path(runtime["command"])
    if not executable.is_file():
        status = "runtime-missing"
    elif not require_local_db(project).is_file():
        status = "memory-missing"
    else:
        status = "drift" if drift else "configured"
    blocked = _hooks_disabled(project) if host == "claude" else None
    state = privacy_state(project, host)
    if blocked and status == "configured":
        status = "hooks-disabled"
        state.update(capture="off in Claude Code", recall="off in Claude Code", detail=f"Claude Code hooks are off: {blocked}.")
    return {"status": status, "binary": binary, "files": list(_paths(host)), "approval": "check in host",
            "runtime": str(executable), "runtime_current": entries == _entries(host, project),
            **state}


def integration_status(project: Path, host: str) -> dict:
    try:
        return _doctor(project, host)
    except (OSError, ValueError, KeyError, TypeError, projects.TraceUserError) as exc:
        return {"status": "error", "detail": str(exc)}


def temporary_runtime() -> bool:
    prefix = Path(sys.prefix).resolve()
    cache = os.environ.get("UV_CACHE_DIR")
    try:
        cached = bool(cache and prefix.is_relative_to(local_directory(cache)))
    except (ValueError, OSError, RuntimeError):
        return True
    return (prefix.parent.name.startswith(("archive-v", "environments-v"))
            or cached)


def _semantic_status() -> dict:
    from importlib.util import find_spec
    from memory import semantic

    result = {}
    for name, var, filename in (("minilm", "TRACE_SEMANTIC_MODEL_DIR", "model_quint8_avx2.onnx"),
                                ("coderank", "TRACE_CODE_MODEL_DIR", "onnx/model.onnx")):
        folder = os.environ.get(var) or (semantic._runtime_folder() if name == "minilm" else None)
        try:
            root = local_directory(folder) if folder else None
        except (ValueError, OSError, RuntimeError):
            root = None
        if not root or not all((root / f).is_file() for f in (filename, "tokenizer.json")):
            result[name] = "assets-missing"
        elif any(find_spec(package) is None for package in ("tokenizers", "numpy", "onnxruntime")):
            result[name] = "dependencies-missing"
        else:
            result[name] = "files-present-unverified"
    return result


def cli(args) -> int:
    project = projects.resolve_project(args.project)
    action = args.command
    if action in ("install", "update") and temporary_runtime():
        print(_json({"status": "error", "detail": "Temporary uv runtime. Run uvx --from WHEEL trace bootstrap."}))
        return 1
    remove = action in ("uninstall", "rollback")
    hosts = tuple(dict.fromkeys(args.agent or HOSTS))
    results = {}
    if action == "doctor":
        results["semantic"] = {"status": "optional", **_semantic_status()}
        try:
            db = require_local_db(project)
            results["memory"] = {"status": "present" if db.is_file() else "absent", "path": str(db)}
        except (OSError, ValueError, projects.TraceUserError) as exc:
            results["memory"] = {"status": "error", "detail": str(exc)}

        from trace_memory import autonomous

        for host in hosts:
            if host in ("claude", "codex"):
                try:
                    state = autonomous.coverage(project, host)
                    blocked = _hooks_disabled(project) if host == "claude" and state["status"] != "off" else None
                    if blocked:
                        state = {"status": "hooks-disabled", "detail": f"Claude Code hooks are off: {blocked}."}
                except (OSError, ValueError, KeyError, TypeError, projects.TraceUserError) as exc:
                    state = {"status": "error", "detail": str(exc)}
                results[f"automatic_{host}"] = state

    def process():
        for host in hosts:
            try:
                if action == "doctor":
                    result = integration_status(project, host)
                elif (not args.agent and action == "install" and not agent_binary(host)
                      and not (_opencode_installed(project) if host == "opencode" else _receipt(project, host))):
                    result = {"status": "not-detected"}
                elif action == "update" and not (_opencode_installed(project) if host == "opencode"
                                                  else _receipt(project, host)):
                    result = {"status": "absent"}
                else:
                    result = _opencode(project, remove) if host == "opencode" else _reconcile(project, host, action)
            except (OSError, ValueError, KeyError, TypeError, projects.TraceUserError) as exc:
                result = {"status": "error", "detail": str(exc)}
            results[host] = result

    if action == "doctor" or (remove and not receipt_path(project, "codex").parent.exists()):
        process()
    else:
        with _lock(project):
            process()
    problems = {"error", "pending", "drift", "runtime-missing", "memory-missing", "hooks-disabled", "hooks-missing"}
    failed = any(result["status"] in problems for result in results.values())
    if action in ("doctor", "install"):
        hint = projects.gitignore_hint(project)
        if hint:
            results["git_privacy"] = {"status": "warning", "detail": hint}
    print(_json(results), end="")
    return int(failed)
