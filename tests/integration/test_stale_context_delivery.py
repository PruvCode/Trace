"""Memory that no longer matches the code must reach an agent with a warning, on every delivery path.

The hook tests start the installed hook programs with a real Git repository and a real database. No model runs.
"""

import json
import os
import re
import subprocess
import sys
from contextlib import closing

import pytest

from memory import context_engine, engineering_brief, episodic, store
from trace_memory import project

DECISION = "Payment retries must stop after 3 attempts."
ASK = "Continue the payment retries work in payments.py"
CODE = "def charge():\n    return retry(times=3)\n"
CHANGED = CODE.replace("3", "9")
WARNED = re.compile(r"^.*STALE.*Payment retries must stop after 3 attempts", re.M)
PLAIN = re.compile(r"^(?!.*(?:STALE|UNKNOWN)).*Payment retries must stop after 3 attempts", re.M)


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("CONTEXT_DELIVERY_MODE", "RENDERER", "MODEL_ID", "CONTEXT_BUDGET", "SEMANTIC_MODEL_DIR", "CODE_MODEL_DIR"):
        monkeypatch.delenv(f"TRACE_{name}", raising=False)
    home = tmp_path.resolve()
    root = home / "projects" / "shop"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / "payments.py").write_text(CODE, encoding="utf-8")
    (root / ".gitignore").write_text(".agent-memory/\n.trace-service/\n.claude/\n.codex/\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Add payments")
    return root


def remember(root, text=DECISION, **fields):
    """The same call `trace record` makes."""
    payload = {"status": "verified", **fields.pop("payload", {})}
    return project.record_user_event(root, type=fields.pop("type", "decision"), message=text, payload=payload,
                                **{"file": "payments.py", **fields})["id"]


def deliver(root, renderer="r2", query=ASK, budget=256):
    config = context_engine.ContextDeliveryConfig(mode="adaptive", renderer=renderer, budget_tokens=budget)
    with closing(store.connect(project.db_path(root))) as conn:
        return context_engine.deliver_context(conn, root, query=query, config=config)


def brief(root, query=ASK, budget=256):
    with closing(store.connect(project.db_path(root))) as conn:
        return engineering_brief.build_brief(conn, root, query=query, budget_tokens=budget)


@pytest.mark.parametrize("renderer", ["r0", "r1", "r2", "r3", "r4", "r5"])
def test_every_renderer_warns_after_the_code_changed(repo, renderer):
    project.init_project(repo)
    remember(repo)
    before = deliver(repo, renderer).raw_text
    assert DECISION[:-1] in before and "STALE" not in before
    (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
    after = deliver(repo, renderer).raw_text
    assert "STALE" in after and DECISION[:-1] in after
    if renderer == "r4":
        data = json.loads(after)
        assert data["required"] == [] and data["check_first"][0]["warning"].startswith("STALE")
    else:
        assert WARNED.search(after) and not PLAIN.search(after)


def test_adaptive_delivery_agrees_with_the_engineering_brief(repo):
    project.init_project(repo)
    number = remember(repo)
    (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
    with closing(store.connect(project.db_path(repo))) as conn:
        item = next(i for i in context_engine.compile_memory_items(conn, repo, query=ASK)[0] if i.stable_id == f"event:{number}")
    assert item.status == "stale"
    assert WARNED.search(brief(repo).text)
    assert WARNED.search(deliver(repo).framed_block)


@pytest.mark.parametrize("renderer", ["r1", "r2"])
def test_a_replaced_decision_is_not_delivered_as_active(repo, renderer):
    project.init_project(repo)
    old = remember(repo)
    remember(repo, "Payment retries must stop after 5 attempts.", payload={"supersedes": [old]})
    result = deliver(repo, renderer)
    assert "5 attempts" in result.raw_text and "3 attempts" not in result.raw_text
    assert result.stats["omitted_superseded"] == 1


@pytest.mark.parametrize("renderer", ["r1", "r2"])
def test_a_finding_about_changed_code_is_not_delivered_as_a_fact(repo, renderer):
    project.init_project(repo)
    remember(repo, "Payment retries live in charge and use 3 attempts.", type="observation")
    remember(repo, "Payment retries must be logged.", file=None)
    assert "live in charge" in deliver(repo, renderer).raw_text
    (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
    after = deliver(repo, renderer).raw_text
    assert "live in charge" not in after and "must be logged" in after


# --- The real hook programs -----------------------------------------------------------------------------------------

def automatic(root):
    """Approve this folder for automatic memory, as `trace bootstrap` does, and return its environment."""
    home = root.parent.parent
    (home / ".trace-memory").mkdir(exist_ok=True)
    (home / ".trace-memory" / "automation.json").write_text(json.dumps(
        {"hosts": ["codex", "claude"], "roots": [str(root.parent)], "excluded": [], "semantic": False, "python": sys.executable}))
    return {**{k: v for k, v in os.environ.items() if not k.startswith(("TRACE_", "CLAUDE", "CODEX", "ANTHROPIC"))},
            "HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.getcwd(), "PYTHONSAFEPATH": "1"}


def hook(root, env, host, session, prompt=ASK, model="unknown", mode="auto"):
    command = ([sys.executable, "-m", "trace_memory.autonomous", host] if mode == "auto" else
               [sys.executable, "-m", "trace_memory.native", "hook", host, str(root), "UserPromptSubmit"])
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": session, "cwd": str(root), "prompt": prompt, "model": model}
    done = subprocess.run(command, input=json.dumps(payload), capture_output=True, text=True, cwd=root, env=env, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout).get("hookSpecificOutput", {}).get("additionalContext", "")


@pytest.mark.skipif(sys.platform == "win32", reason="automatic setup does not support Windows")
@pytest.mark.parametrize("host", ["claude", "codex"])
@pytest.mark.parametrize("model", ["unknown", "opencode/muse-ember-1.1-free"], ids=["r2", "r1"])
def test_the_automatic_hook_warns_about_changed_code(repo, host, model):
    env = automatic(repo)
    hook(repo, env, host, "first", "hello there", model)  # Creates the project's memory.
    db = next((repo / ".agent-memory").rglob("memory.db"))
    with closing(store.connect(db)) as conn:
        episodic.record_event(conn, type="decision", repo="shop", file="payments.py", project_root=repo,
                              payload={"message": DECISION, "status": "verified"})
    assert PLAIN.search(hook(repo, env, host, "before", model=model))
    (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
    after = hook(repo, env, host, "after", model=model)
    assert WARNED.search(after), after
    assert not PLAIN.search(after), after


@pytest.mark.skipif(sys.platform == "win32", reason="automatic setup does not support Windows")
@pytest.mark.parametrize("model", ["unknown", "opencode/muse-ember-1.1-free"], ids=["r2", "r1"])
def test_one_chat_hears_about_every_change(repo, model):
    """Unchanged memory is sent once, but the last thing a chat was told must stay true."""
    env = automatic(repo)
    hook(repo, env, "claude", "first", "hello there", model)
    with closing(store.connect(next((repo / ".agent-memory").rglob("memory.db")))) as conn:
        episodic.record_event(conn, type="decision", repo="shop", file="payments.py", project_root=repo,
                              payload={"message": DECISION, "status": "verified"})

    def told():
        return hook(repo, env, "claude", "same chat", model=model)

    assert PLAIN.search(told())
    assert DECISION[:-1] not in told()  # Nothing changed, so it is not repeated.
    for _ in range(2):
        (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
        assert WARNED.search(told())
        assert DECISION[:-1] not in told()
        (repo / "payments.py").write_text(CODE, encoding="utf-8")
        assert PLAIN.search(told())


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_the_project_hook_warns_about_changed_code(repo, host):
    project.init_project(repo)
    env = automatic(repo)
    subprocess.run([sys.executable, "-m", "trace_memory.cli", "install", "--agent", host, "--project", str(repo)],
                   check=True, capture_output=True, env=env, cwd=repo)
    remember(repo)
    assert PLAIN.search(hook(repo, env, host, "same chat", mode="project"))
    for _ in range(2):
        (repo / "payments.py").write_text(CHANGED, encoding="utf-8")
        assert WARNED.search(hook(repo, env, host, "same chat", mode="project"))
        (repo / "payments.py").write_text(CODE, encoding="utf-8")
        assert PLAIN.search(hook(repo, env, host, "same chat", mode="project"))
