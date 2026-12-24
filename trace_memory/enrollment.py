"""Explicit, user-scoped enrollment for on-demand host hooks."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
from urllib.request import urlopen

from memory.local_directory import local_directory
from memory.opencode_files import atomic_write_text, require_local_paths
from memory.opencode_service import LockHandle
from trace_memory import integrations

HOME = Path.home().resolve()
BASE = HOME / ".trace-memory"
POLICY = BASE / "automation.json"
MODEL = BASE / "models" / "minilm-1110a24"
HOSTS = {"codex": ("CODEX_HOME", ".codex", "hooks.json"), "claude": ("CLAUDE_CONFIG_DIR", ".claude", "settings.json")}
EVENTS = ("UserPromptSubmit", "Stop")
START = "SessionStart"  # Claude Code only: tells each new, resumed or shortened chat that memory is on.
NEW_PROJECTS = ("Only folders where setup ran are covered. To cover new projects in folders you choose, "
                "run `trace bootstrap` in a terminal without options and choose auto.")


def events(host):
    return (*EVENTS, START) if host == "claude" else EVENTS


def scratch_folder():
    """Where Claude Desktop keeps sessions started without a folder, as <account>/<organization>/<session>."""
    return HOME / "Library" / "Application Support" / "Claude" / "scratch-workspaces"


def configure(project):
    automatic = os.name != "nt"
    print(
        "Enable automatic TRACE for Codex and Claude Code? User hooks will initialize projects under "
        "approved folders, index visible code, save prompts and replies locally without encryption, "
        "and send selected past context to your coding agent and its provider. Redaction is best effort. "
        "To revoke, type Disable TRACE automatic memory in an enrolled chat. Other clients keep project setup.\n"
        "Recommended: auto. New projects in the folders you choose then need no setup. Projects you already set up "
        "keep their own settings."
        if automatic else
        "Automatic setup for new projects needs macOS or Linux. On Windows, set up each project."
    )
    choice = input("Choose auto (recommended), project (only this one), off (revoke), or cancel [cancel]: "
                   if automatic else "Choose project (only this one), or cancel [cancel]: ").strip().lower()
    if choice == "project":
        return None
    if choice == "off":
        require_local_paths(HOME, POLICY)
        revoke()
        return {"off": True}
    if choice != "auto" or os.name == "nt":
        raise ValueError("Automatic hooks require explicit consent and a POSIX host.")
    selected = input("Clients [claude] or codex (needs host hook trust), or both as codex,claude: ").strip() or "claude"
    clients = sorted({x.strip() for x in selected.split(",")})
    if not set(clients) <= HOSTS.keys():
        raise ValueError("Choose codex or claude.")
    print(
        "Enter comma-separated trusted folders. Each child is a workspace unless Git defines a closer root. "
        "Type a project path itself for a single Git repo. A .trace-off file disables a subtree."
    )
    roots = input(f"Folders [{project}]: ").strip() or str(project)
    scratch = scratch_folder()
    if "claude" in clients and scratch.is_dir():
        answer = input("Also cover Claude Desktop sessions started without a folder? Each keeps its own memory, "
                       "which is deleted with the session. [y/N] ").strip().lower()
        if answer not in ("", "yes", "no", "y", "n"):
            raise ValueError("Invalid scope choice")
        if answer in ("y", "yes"):
            roots += f",{scratch}"
    excluded = input("Excluded paths [none]: ")
    single = input("Treat selected non-Git folders as single workspaces instead of containers? [y/N] ").strip().lower()
    if single not in ("", "yes", "no", "y", "n"):
        raise ValueError("Invalid scope choice")

    def paths(raw):
        return [str(local_directory(p.strip())) for p in raw.split(",") if p.strip()]

    roots = paths(roots)
    if not roots or any(
        not Path(p).is_dir() or Path(p) in (HOME, Path(p).parent) or Path(p) in HOME.parents or BASE.is_relative_to(p)
        for p in roots
    ):
        raise ValueError("Select a specific trusted workspace folder.")
    return dict(
        roots=roots,
        single=single in ("y", "yes"),
        excluded=paths(excluded),
        hosts=clients,
        semantic=ask_minilm(),
    )


def ask_minilm():
    answer = input("Recommended: download MiniLM (22 MB, once, from Hugging Face). Without it, recall misses most "
                   "questions worded differently from the original. It runs only on this machine. Download? [Y/n] ").strip().lower()
    if answer not in ("", "y", "yes", "n", "no"):
        raise ValueError("Invalid model choice")
    return answer not in ("n", "no")


def want_minilm(choice, *, ask):
    """An explicit choice wins, then an earlier download, then a question when someone is there to answer."""
    from memory.semantic import MINILM

    if choice is not None:
        return choice
    return (MODEL / MINILM.model_path).is_file() or (ask and ask_minilm())


def provision():
    from memory.semantic import MINILM

    require_local_paths(HOME, MODEL)
    MODEL.mkdir(parents=True, exist_ok=True)
    for name, digest in (
        ("tokenizer.json", MINILM.tokenizer_digest),
        ("onnx/" + MINILM.model_path, MINILM.model_digest),
    ):
        target = MODEL / Path(name).name
        require_local_paths(HOME, target)
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        url = (
            "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/"
            "resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/" + name
        )
        with urlopen(url, timeout=45) as response:
            data = response.read(40 << 20)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("MiniLM checksum mismatch")
        with tempfile.TemporaryDirectory(dir=MODEL) as tmp:
            file = Path(tmp) / "asset"
            file.write_bytes(data)
            file.replace(target)


def hook_command(python, host):
    return shlex.join([python, "-I", "-m", "trace_memory.autonomous", host])


def _settings(host):
    key, default, filename = HOSTS[host]
    folder = Path(os.environ.get(key) or HOME / default)
    if not folder.is_absolute() or not folder.is_relative_to(HOME) or ".." in folder.parts:
        raise ValueError(f"{key} must point inside the user home directory")
    directory = local_directory(folder)
    if directory != folder or directory == HOME:
        raise ValueError(f"Refusing redirected or unscoped {key}")
    return directory / filename


def _entry(command):
    return {"hooks": [{"type": "command", "command": command, "timeout": 15}]}


def revoke():
    """Turn automatic memory off, then take its hooks out of the agents' own settings."""
    policy = integrations._read(HOME, POLICY)
    POLICY.unlink(missing_ok=True)  # First, so capture stops even if a settings file cannot be changed.
    previous = integrations._object(policy or "{}")
    for host, command in previous.get("commands", {}).items():
        path = _settings(host)
        raw = integrations._read(HOME, path)
        doc = integrations._object(raw or "{}")
        hooks = doc.get("hooks", {})
        found = [event for event in events(host) if _entry(command) in hooks.get(event, [])]
        for event in found:
            hooks[event] = [group for group in hooks[event] if group != _entry(command)]
            if not hooks[event]:
                del hooks[event]
        if not found:
            continue
        if not hooks:
            del doc["hooks"]
        if integrations._read(HOME, path) != raw:
            raise ValueError("Host settings changed while hooks were being removed")
        atomic_write_text(path, json.dumps(doc, indent=2) + "\n")


def install(config):
    require_local_paths(HOME, POLICY, BASE / "enroll.lock")
    lock = LockHandle(BASE / "enroll.lock")
    if not lock.acquire():
        raise ValueError("Another enrollment is running")
    try:
        previous = integrations._object(integrations._read(HOME, POLICY) or "{}")
        if config["semantic"]:
            provision()
        config["python"] = sys.executable
        config["commands"] = {}
        edits = []
        for host in config["hosts"]:
            path = _settings(host)
            raw = integrations._read(HOME, path)
            doc = integrations._object(raw or "{}")
            command = hook_command(sys.executable, host)
            config["commands"][host] = command
            for event in events(host):
                groups = doc.setdefault("hooks", {}).setdefault(event, [])
                old = previous.get("commands", {}).get(host)
                for cmd in {old, command} - {None}:
                    if _entry(cmd) in groups:
                        groups.remove(_entry(cmd))
                groups.append(_entry(command))
            edits.append((path, raw, json.dumps(doc, indent=2) + "\n"))
        for path, raw, updated in edits:
            if integrations._read(HOME, path) != raw:
                raise ValueError("Host settings changed during setup")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, updated)
        atomic_write_text(POLICY, json.dumps(config, indent=2))
    finally:
        lock.release()
