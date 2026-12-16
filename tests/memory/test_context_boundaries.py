import pytest

from memory import contextual_reranker, stacktrace
from memory.context_engine import ContextDeliveryConfig
from memory.local_directory import local_directory


def test_directory_settings(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert local_directory("~/models") == tmp_path.resolve() / "models"
    assert local_directory(tmp_path) == tmp_path.resolve()
    for folder in (tmp_path.anchor, str(tmp_path / "..")):
        with pytest.raises(ValueError):
            local_directory(folder)
        monkeypatch.setenv("TRACE_CROSS_ENCODER_DIR", folder)
        assert contextual_reranker.configured_root() is None


def test_config_cannot_be_redirected(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACE_CONTEXT_DELIVERY_MODE", raising=False)
    monkeypatch.delenv("TRACE_RENDERER", raising=False)
    root = tmp_path / "repo"
    (root / ".agent-memory").mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"mode":"adaptive"}')
    try:
        (root / ".agent-memory/context_delivery.json").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    assert ContextDeliveryConfig.from_env(root).mode == "legacy"


def test_js_frame_rejects_long_invalid_path():
    assert not stacktrace.parse("at " + "!/" * 12000).frames
    frame = stacktrace.parse("at async main (src/app.js:17:2)").frames[0]
    assert (frame.function, frame.line, frame.column) == ("async main", 17, 2)
