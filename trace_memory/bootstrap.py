"""Install a registry release or reviewed local wheel outside uvx, then enroll this project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from http.client import HTTPException
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from memory import opencode_plugin, store
from memory.local_directory import local_directory
from memory.opencode_files import integration_marker, require_local_paths
from memory.opencode_service import DISABLED_FILE, LockHandle, get_service
from trace_memory import DISTRIBUTION, __version__, integrations as hosts, project as projects
from trace_memory.native import receipt_path


def register(sub):
    p = sub.add_parser("bootstrap", help="install TRACE permanently and configure this project")
    p.add_argument("--project", default=".")
    select = p.add_mutually_exclusive_group()
    select.add_argument("--agent", action="append", choices=hosts.HOSTS, help="repeat for multiple hosts")
    select.add_argument("--all", action="store_true", help="detect supported project agents")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="confirm the proposed changes")
    mode.add_argument("--non-interactive", action="store_true", help="run project setup without questions")
    p.add_argument("--minilm", action=argparse.BooleanOptionalAction, default=None,
                   help="download MiniLM (22 MB) for better recall, or skip it, without being asked")
    p.add_argument("--preview", action="store_true", help="inspect only, without installing or configuring")
    p.add_argument("--json", action="store_true", help="return machine-readable status")
    p.set_defaults(func=cli)


def check_environment(version=sys.version_info):
    if version < (3, 11):
        raise ValueError("Install Python 3.11 or newer.")
    if not shutil.which("git") or not shutil.which("uv"):
        raise ValueError("Install Git and uv and put both on PATH.")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
        db.execute("SELECT json_valid('{}')")


def _fingerprint(dist):
    """Hash the installed payload, excluding installer-generated wrappers and caches."""
    digest = hashlib.sha256()
    paths = sorted(f.as_posix() for f in dist.files or () if f.parts[0] in {
        "memory", "trace_memory", "agent", "benchmark", "corpus", "scripts"
    } and f.suffix != ".pyc")
    if "trace_memory/cli.py" not in paths or "memory/store.py" not in paths:
        raise ValueError("Incomplete TRACE distribution. Reinstall the package and retry.")
    for path in paths:
        if ".." in Path(path).parts:
            raise ValueError("Invalid TRACE package path.")
        digest.update(path.encode() + b"\0" + hashlib.sha256(dist.locate_file(path).read_bytes()).digest())
    return digest.hexdigest()


def _wheel():
    dist = metadata.distribution(DISTRIBUTION)
    direct = dist.read_text("direct_url.json")
    if direct is None:
        if dist.version != __version__ or "+" in __version__:
            raise ValueError("Expected the same public TRACE version as the running CLI.")
        return None, _fingerprint(dist)
    origin = urlsplit(json.loads(direct).get("url", ""))
    if origin.scheme != "file" or origin.netloc or not origin.path.endswith(".whl"):
        raise ValueError("Use uvx --from /path/to/reviewed.whl trace bootstrap with a local wheel.")
    source = Path(url2pathname(origin.path))
    if not source.is_file() or dist.version != __version__:
        raise ValueError("Restore the original reviewed wheel and retry.")
    # uv's direct_url may have no hash. Compare the archive's full runtime
    # inventory to the installed files, including metadata and entry points.
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with zipfile.ZipFile(source) as wheel:
        names = wheel.namelist()
        expected = {str(f).replace(os.sep, "/") for f in dist.files or ()
                    if f.parts[0] in {"memory", "trace_memory", "agent", "benchmark", "corpus", "scripts"}
                    and f.suffix != ".pyc"}
        if (not expected or len(set(names)) != len(names)
                or {n for n in names if ".dist-info/" not in n} != expected):
            raise ValueError("Wheel contents differ from the running installation.")
        for name in names:
            if not name.endswith(".dist-info/RECORD"):
                if Path(name).is_absolute() or ".." in Path(name).parts or wheel.read(name) != dist.locate_file(name).read_bytes():
                    raise ValueError("Wheel changed after installation. Review it again.")
    return source, digest


def _runtime(source: Path | None, digest: str, *, extra=None):
    prefix = f"{extra}-" if extra else ""
    base = Path.home().resolve()
    root = base / ".trace-memory" / "runtimes" / f"{prefix}{digest[:20]}-py{sys.version_info.major}{sys.version_info.minor}"
    cache = os.environ.get("UV_CACHE_DIR")
    if cache and any(p.resolve().is_relative_to(local_directory(cache)) for p in (root, Path(sys._base_executable))):
        raise ValueError("Use a durable home and Python outside the uv cache.")
    require_local_paths(base, root, root / "install.lock", root / "bin", root / "tools")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    binary = root / "bin" / ("trace.exe" if os.name == "nt" else "trace")
    python = root / "tools" / DISTRIBUTION / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    require_local_paths(base, python.parent, root / "tools" / DISTRIBUTION)
    lock = LockHandle(root / "install.lock")
    if not lock.acquire(wait=60):
        raise ValueError("Another TRACE installation is in progress. Retry shortly.")
    try:
        env = dict(os.environ, UV_TOOL_DIR=str(root / "tools"), UV_TOOL_BIN_DIR=str(root / "bin"))
        if not (binary.is_file() and python.is_file()):
            with tempfile.TemporaryDirectory(dir=root) as folder:
                requirement = f"{DISTRIBUTION}=={__version__}"
                if source is not None:
                    copy = Path(folder) / source.name
                    shutil.copyfile(source, copy)
                    if hashlib.sha256(copy.read_bytes()).hexdigest() != digest:
                        raise ValueError("The wheel changed during setup.")
                    requirement = str(copy)
                if extra:
                    requirement = f"{requirement}[{extra}]" if source else f"{DISTRIBUTION}[{extra}]=={__version__}"
                cmd = ["uv", "--no-config", "tool", "install", "--no-build", "--link-mode", "copy",
                       "--force", "--python", sys._base_executable, requirement]
                result = subprocess.run(cmd, cwd=root, env=env, capture_output=True, timeout=180)
                if result.returncode:
                    raise ValueError("uv tool install failed. Check network access, binary dependencies and disk space. "
                                     "Retry with a local wheelhouse via UV_NO_INDEX and UV_FIND_LINKS.")
        if not binary.resolve().is_relative_to(root):
            raise ValueError("The TRACE executable is outside its persistent runtime.")
        # Verify actual installed bytes before running any registration.
        site = root / "tools" / DISTRIBUTION
        site = site / ("Lib" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}") / "site-packages"
        if source is None:
            installed = list(metadata.distributions(name=DISTRIBUTION, path=[str(site)]))
            if len(installed) != 1 or installed[0].version != __version__ or _fingerprint(installed[0]) != digest:
                raise ValueError("Persistent package differs from the running release. Check the configured package index.")
        else:
            with zipfile.ZipFile(source) as wheel:
                for name in wheel.namelist():
                    if not name.endswith(".dist-info/RECORD") and wheel.read(name) != (site / name).read_bytes():
                        raise ValueError("Persistent runtime differs from the reviewed wheel.")
        probe = subprocess.run([str(binary), "--version"], cwd=root, check=True, capture_output=True, timeout=20)
        if probe.stdout.strip() != f"trace {__version__}".encode():
            raise ValueError("Persistent executable version mismatch.")
        return binary, python
    finally:
        lock.release()
        if not binary.is_file():
            shutil.rmtree(root, ignore_errors=True)  # Nothing was installed, so leave no trace of the attempt.


def _best_runtime(source, digest, minilm):
    """Install the best recall this machine supports. A missing wheel or model must not stop setup."""
    from trace_memory import enrollment

    skipped = {}
    for recall, extra in (("minilm", "semantic"), ("static", "static"), ("keyword", None)):
        if recall == "minilm" and not minilm:
            continue
        try:
            binary, python = _runtime(source, digest, extra=extra)
            if recall == "minilm":
                enrollment.provision()
            return binary, python, recall, skipped
        except (ValueError, OSError, HTTPException, subprocess.SubprocessError) as exc:
            if extra is None:
                raise
            skipped[recall] = str(exc) or type(exc).__name__


def _plan(project: Path, selected):
    plan = {}
    for host in dict.fromkeys(selected or hosts.HOSTS):
        detected = bool(hosts.agent_binary(host))
        if host == "opencode":
            enrolled = hosts._opencode_installed(project)
        else:
            receipt = hosts._receipt(project, host)
            enrolled = bool(receipt)
        if not (selected or detected or enrolled):
            plan[host] = {"status": "not-detected"}
            continue
        if host == "opencode":
            opencode_plugin.check_install_targets(project)
            if (project / "opencode.jsonc").exists():
                raise ValueError("OpenCode requires plain opencode.json. Review the JSONC file first.")
        elif receipt.get("phase") != "pending":
            hosts._plan(project, host, receipt.get("entries", {}), hosts._entries(host, project))
        plan[host] = {"status": "would-configure", "detected": detected}
    return plan


def _targets(project, selected):
    for host in selected:
        if host != "opencode":
            yield receipt_path(project, host)
            yield from (project / name for name in hosts._paths(host))
        else:
            marker = integration_marker(project)
            yield from (project / "opencode.json", opencode_plugin.plugin_path(project),
                        opencode_plugin.plugin_v2_dir(project) / "index.js",
                        project / opencode_plugin.LEGACY_PLUGIN_PATH, marker, marker.parent / DISABLED_FILE)


def _configure(project, selected, report):
    from memory.opencode_files import track_writes

    with hosts._lock(project):
        plan = _plan(project, selected)
        report["agents"] = plan
        active = [h for h in plan if plan[h]["status"] == "would-configure"]
        targets = {p: hosts._read(project, p) for p in _targets(project, active)}
        db = projects.require_local_db(project)
        if db.is_file():
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                schema = conn.execute("PRAGMA user_version").fetchone()[0]
            if schema > store.SCHEMA_VERSION:
                raise ValueError("Newer TRACE database schema. Use a compatible runtime.")
            if schema < store.SCHEMA_VERSION or any(
                hosts._receipt(project, h).get("entries", {}) not in ({}, hosts._entries(h, project))
                for h in active if h != "opencode"
            ) or ("opencode" in active and hosts._opencode_installed(project)
                  and hosts.opencode_runtime(project) != sys.executable):
                from uuid import uuid4
                dest = db.with_name(f"before-upgrade-{uuid4().hex}.db")
                report["backup"] = str(projects.backup_project(project, dest))
        report["stage"] = "initialize"
        hosts._initialize(project)
        with closing(store.connect(db)) as conn:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("SQLite integrity check failed. Restore a verified backup.")
        service = get_service(project) if "opencode" in active else None
        running = service and service.is_running(cleanup_stale=False)
        changes = {}
        try:
            with track_writes(targets, changes):
                for host in active:
                    report["stage"] = f"configure {host}"
                    result = hosts._opencode(project, False) if host == "opencode" else hosts._reconcile(project, host, "install")
                    report["stage"] = f"verify {host}"
                    state = hosts._doctor(project, host)
                    if (result["status"] == "error" or state["status"] != "configured"
                            or not state.get("runtime_current", True)):
                        raise ValueError(f"Registration failed verification for {host}. Check trace doctor.")
                    plan[host].update(status=result["status"], activation="pending host approval or restart")
        except BaseException:
            if service and not running and service.is_running(cleanup_stale=False):
                service.stop(disable=False)
            for host in active:
                plan[host]["status"] = "not-applied"
                plan[host].pop("activation", None)
            report["recovery"] = "review trace doctor before retrying"
            for path, written in reversed(changes.items()):
                hosts._apply(project, [(path, written, targets[path])])
            report["recovery"] = "previous configuration restored"
            raise


def main():
    # Executed only by the verified, persistent Python with isolated imports.
    data = json.load(sys.stdin)
    report = {"stage": "preflight", "version": __version__, "runtime": sys.executable}
    try:
        if data.get("automatic"):
            from trace_memory import enrollment
            enrollment.install(data["automatic"])
        else:
            _configure(projects.resolve_project(None), data["agents"], report)
        report["stage"] = "complete"
    except (Exception, KeyboardInterrupt) as exc:
        report["error"] = str(exc) or "Installation interrupted"
        if isinstance(exc, projects.TraceUserError):
            report["error"] = f"{exc.what}. {exc.why} {exc.how}"
    print(json.dumps(report))


def cli(args):
    report = {"stage": "environment", "version": __version__, "os": platform.system(),
              "architecture": platform.machine(), "python": platform.python_version()}
    try:
        check_environment()
        project = projects.resolve_project(args.project)
        automatic = None
        if not (args.preview or args.non_interactive or args.agent or args.all or args.json):
            from trace_memory import enrollment
            automatic = enrollment.configure(project)
            if automatic and automatic.get("off"):
                print("Automatic hooks disabled.")
                return 0
        projects.require_local_db(project)
        report["stage"] = "preflight"
        report["agents"] = {} if automatic else _plan(project, args.agent)
        if args.preview:
            report["stage"] = "preview"
        else:
            if args.interactive and not automatic:
                names = ", ".join(h for h, info in report["agents"].items() if info["status"] == "would-configure")
                print(f"Create local memory in {project} and configure {names or 'no hosts'}? [y/N]", file=sys.stderr)
                if input().strip().lower() not in ("y", "yes"):
                    raise ValueError("Cancelled. No changes made.")
            from trace_memory import enrollment

            choice = args.minilm
            if choice is None and automatic:
                choice = automatic["semantic"]
            minilm = enrollment.want_minilm(
                choice, ask=not (args.json or args.non_interactive) and sys.stdin.isatty())
            report["stage"] = "runtime"
            binary, python, report["recall"], skipped = _best_runtime(*_wheel(), minilm)
            if skipped:
                report["recall_skipped"] = skipped
            if automatic:
                automatic["semantic"] = report["recall"] == "minilm"
            report["executable"] = str(binary)
            result = subprocess.run([str(python), "-I", "-m", "trace_memory.bootstrap"],
                                    cwd=project, input=json.dumps({"agents": args.agent, "automatic": automatic}).encode(),
                                    stdout=subprocess.PIPE, check=True)
            report.update(json.loads(result.stdout))
    except (Exception, KeyboardInterrupt) as exc:
        report["error"] = str(exc) or "Installation interrupted"
        if isinstance(exc, projects.TraceUserError):
            report["error"] = f"{exc.what}. {exc.why} {exc.how}"
    if args.json:
        print(json.dumps(report, indent=2))
    elif "error" in report:
        print(f"TRACE failed during {report['stage']}. {report['error']}", file=sys.stderr)
        print(report.get("recovery", "Check the package source and project permissions, then retry."), file=sys.stderr)
    else:
        print(f"TRACE Memory {__version__} · {report['stage']}")
        for host, state in report["agents"].items():
            print(f"  {host:14} {state['status']} {state.get('activation', '')}".rstrip())
        if "recall" in report:
            print({"minilm": "Recall: words and meaning, with MiniLM",
                   "static": "Recall: words and some rewording. Recommended: rerun with --minilm for much better recall (22 MB download).",
                   "keyword": "Recall: words only, so reworded questions are missed. Recommended: rerun with --minilm (22 MB download)."}[report["recall"]])
            if "minilm" in report.get("recall_skipped", {}):
                print(f"MiniLM could not be set up: {report['recall_skipped']['minilm']}")
        if "backup" in report:
            print(f"Pre-upgrade snapshot  {report['backup']}")
        if automatic:
            print("Configured", ", ".join(automatic["hosts"]), "for", ", ".join(automatic["roots"]))
            print("Start a fresh session. To revoke, send Disable TRACE automatic memory in an enrolled chat.")
            if "codex" in automatic["hosts"]:
                print("Codex requires its own approval before capture or recall can run, including in codex exec.")
                print("In Codex choose Review hooks. Approve only these UserPromptSubmit and Stop commands:")
                print(enrollment.hook_command(str(python), "codex"))
                if sys.stdin.isatty() and sys.stdout.isatty() and shutil.which("codex"):
                    answer = input("Open Codex now for its normal hook review? [Y/n] ").strip().lower()
                    if answer in ("", "y", "yes"):
                        # Keep first-run review independent of any shared app-server session.
                        help_text = subprocess.run(
                            ["codex", "--help"], capture_output=True, timeout=10, check=True,
                        ).stdout
                        flags = ["--no-daemon"] if b"--no-daemon" in help_text else []
                        return subprocess.call(["codex", *flags], cwd=project)
            return 0
        if "executable" in report:
            import shlex
            print(f"Verified local memory and persistent runtime on {report['os']} {report['architecture']}.")
            exe = report["executable"]
            command = "& '" + exe.replace("'", "''") + "'" if os.name == "nt" else shlex.quote(exe)
            print(f"Verify from this project with {command} doctor")
            print(f"Other MCP hosts: {command} mcp")
            print("Review host permissions and start a fresh session.")
            print(enrollment.NEW_PROJECTS)
    return int("error" in report)


if __name__ == "__main__":
    main()
