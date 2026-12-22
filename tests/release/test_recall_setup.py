"""Setup offers MiniLM, falls back when it cannot be installed, and hooks then use it without configuration."""
import json
import sys
from contextlib import closing

import pytest

from memory import dialogue, semantic, store
from trace_memory import bootstrap, enrollment, native, project
from trace_memory.cli import main


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """Pretend to run from a runtime that setup installed with MiniLM."""
    base = tmp_path / "home" / ".trace-memory"
    model = base / "models" / "minilm-1110a24"
    model.mkdir(parents=True)
    (model / semantic.MINILM.model_path).write_bytes(b"model")
    (model / "tokenizer.json").write_bytes(b"{}")
    prefix = base / "runtimes" / "semantic-abc-py312" / "tools" / "trace-recall"
    prefix.mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR", raising=False)
    semantic._runtime_folder.cache_clear()
    yield model
    semantic._runtime_folder.cache_clear()


@pytest.mark.parametrize("minilm,broken,expected,tried", [
    (True, (), "minilm", ["semantic"]),
    (True, ("semantic",), "static", ["semantic", "static"]),
    (True, ("download",), "static", ["semantic", "static"]),
    (True, ("semantic", "static"), "keyword", ["semantic", "static", None]),
    (False, (), "static", ["static"]),
    (False, ("static",), "keyword", ["static", None]),
])
def test_setup_falls_back_to_what_the_machine_supports(monkeypatch, minilm, broken, expected, tried):
    calls = []

    def install(source, digest, *, extra=None):
        calls.append(extra)
        if extra in broken:
            raise ValueError("no wheel")
        return "trace", "python"

    def download():
        if "download" in broken:
            raise OSError("offline")

    monkeypatch.setattr(bootstrap, "_runtime", install)
    monkeypatch.setattr(enrollment, "provision", download)
    *_, recall, skipped = bootstrap._best_runtime(None, "digest", minilm)
    assert (recall, calls) == (expected, tried) and len(skipped) == len(tried) - 1


def test_a_normal_install_that_fails_still_reports_the_error(monkeypatch):
    def install(*args, **kwargs):
        raise ValueError("disk full")

    monkeypatch.setattr(bootstrap, "_runtime", install)
    with pytest.raises(ValueError, match="disk full"):
        bootstrap._best_runtime(None, "digest", False)


def test_a_failed_install_leaves_no_runtime_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **kw: type("R", (), {"returncode": 1})())
    with pytest.raises(ValueError, match="uv tool install failed"):
        bootstrap._runtime(None, "digest", extra="static")
    assert not list((tmp_path / ".trace-memory" / "runtimes").iterdir())


def test_minilm_is_offered_once_and_never_assumed(tmp_path, monkeypatch):
    monkeypatch.setattr(enrollment, "MODEL", tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked without a person present"))
    assert enrollment.want_minilm(None, ask=False) is False
    assert enrollment.want_minilm(True, ask=True) is True
    for answer, expected in (("", True), ("n", False)):
        monkeypatch.setattr("builtins.input", lambda prompt, answer=answer: answer)
        assert enrollment.want_minilm(None, ask=True) is expected
    (tmp_path / semantic.MINILM.model_path).touch()
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked again"))
    assert enrollment.want_minilm(None, ask=True) is True
    assert enrollment.want_minilm(False, ask=True) is False


@pytest.mark.parametrize("flags,wanted", [([], False), (["--minilm"], True)])
def test_automation_downloads_nothing_unless_told_to(tmp_path, monkeypatch, capsys, flags, wanted):
    seen = []
    monkeypatch.setattr(enrollment, "MODEL", tmp_path / "models")
    monkeypatch.setattr(bootstrap, "check_environment", lambda: None)
    monkeypatch.setattr(bootstrap, "_wheel", lambda: (None, "digest"))
    monkeypatch.setattr(bootstrap, "_best_runtime", lambda source, digest, minilm: (
        seen.append(minilm) or ("trace", sys.executable, "static", {})))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("asked in automation"))
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **kw: type("R", (), {"stdout": b'{"stage":"complete"}'})())
    root = tmp_path / "app"
    root.mkdir()
    assert main(["bootstrap", "--project", str(root), "--non-interactive", "--json", *flags]) == 0
    assert seen == [wanted] and json.loads(capsys.readouterr().out)["recall"] == "static"


def test_only_a_runtime_installed_for_minilm_uses_the_download(runtime, monkeypatch):
    assert semantic._spec("transcript") == (semantic.MINILM, str(runtime))
    monkeypatch.setattr(sys, "prefix", sys.prefix.replace("semantic-", "static-"))
    semantic._runtime_folder.cache_clear()
    assert semantic._spec("transcript")[1] != str(runtime)


def test_replies_are_embedded_in_the_background_and_prompts_never_wait(runtime, tmp_path, monkeypatch):
    root = tmp_path / "app"
    root.mkdir()
    project.init_project(root)
    started = []
    monkeypatch.setattr(semantic, "index_conversations_later", started.append)
    payload = dict(session_id="s", cwd=str(root), prompt_id="1", prompt="Pick a queue.", last_assistant_message="Redis.")
    native.dispatch("claude", "UserPromptSubmit", root, {**payload, "hook_event_name": "UserPromptSubmit"})
    assert not started
    native.dispatch("claude", "Stop", root, {**payload, "hook_event_name": "Stop"})
    assert started == [project.db_path(root)]


def test_indexing_embeds_new_messages_once_and_drops_deleted_ones(runtime, tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    seen = []

    class Encoder:
        def encode(self, texts):
            seen.extend(texts)
            return np.ones((len(texts), semantic.MINILM.dimension), dtype="<f4")

    monkeypatch.setattr(semantic, "_model", lambda kind: Encoder())
    root = tmp_path / "app"
    root.mkdir()
    (root / "app.py").write_text("def main():\n    return 1\n")
    project.init_project(root)
    project.index_semantics(root)
    db = project.db_path(root)
    dialogue.capture(db, "test", "a", "user", "Use Redis for the queue.", "1")
    seen.clear()
    with closing(store.connect(db)) as conn:
        def tokens():
            return [tuple(row) for row in conn.execute("SELECT token FROM code_vector_snapshot")]

        before = tokens()
        semantic.main(db)
        dialogue.capture(db, "test", "a", "assistant", "Key AKIA" + "IOSFODNN7EXAMPLE saved.", "1")
        semantic.main(db)
        assert len(seen) == 2 and "IOSFODNN7EXAMPLE" not in " ".join(seen)
        assert before and tokens() == before
        conn.execute("DELETE FROM transcript_messages WHERE content LIKE 'Use Redis%'")
        conn.commit()
        assert semantic.index_conversations(conn) == 0
        kinds = [row[0] for row in conn.execute("SELECT kind FROM semantic_vectors ORDER BY kind")]
    assert kinds.count("transcript") == 1 and "code" in kinds


def test_opencode_capture_embeds_after_the_conversation_pauses(runtime, tmp_path, monkeypatch):
    from memory import opencode_service

    service = opencode_service.get_service(tmp_path)
    passes, started = iter([True, True, False, False]), []

    def capture(state):
        try:
            return next(passes)
        except StopIteration:
            service._running = False
            return False

    monkeypatch.setattr(opencode_service, "POLL_SECONDS", 0)
    monkeypatch.setattr(opencode_service.signal, "signal", lambda *a: None)
    monkeypatch.setattr(service, "capture_pass", capture)
    for name in ("_save_cursors", "_write_status", "_log", "_remove_pid"):
        monkeypatch.setattr(service, name, lambda *a, **kw: None)
    monkeypatch.setattr(service, "_status_payload", lambda *a, **kw: {})
    monkeypatch.setattr(semantic, "index_conversations_later", started.append)
    service._run_monitor_loop(opencode_service._CaptureState(cursors={}))
    assert started == [service.trace_db_path]
