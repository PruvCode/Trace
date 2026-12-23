from pathlib import Path
from types import SimpleNamespace

import pytest

from trace_memory import bootstrap


def registry(tmp_path, monkeypatch):
    paths = [Path("trace_memory/cli.py"), Path("memory/store.py")]
    for path in paths:
        (tmp_path / path).parent.mkdir()
        (tmp_path / path).write_text("original")
    dist = SimpleNamespace(files=paths, version=bootstrap.__version__,
                           read_text=lambda _: None, locate_file=lambda p: tmp_path / p)
    monkeypatch.setattr(bootstrap.metadata, "distribution", lambda _: dist)
    return dist


def test_registry_release_requires_matching_payload(tmp_path, monkeypatch):
    dist = registry(tmp_path, monkeypatch)
    path, digest = bootstrap._wheel()
    assert path is None
    (tmp_path / dist.files[0]).write_text("modified")
    assert bootstrap._fingerprint(dist) != digest
    dist.files.clear()
    with pytest.raises(ValueError, match="Incomplete"):
        bootstrap._wheel()


def test_registry_rejects_mismatched_version_and_editable(tmp_path, monkeypatch):
    dist = registry(tmp_path, monkeypatch)
    dist.version = "0.0.0"
    with pytest.raises(ValueError, match="same public"):
        bootstrap._wheel()
    dist.read_text = lambda _: '{"url":"file:///source","dir_info":{"editable":true}}'
    with pytest.raises(ValueError, match="local wheel"):
        bootstrap._wheel()


def test_publication_waits_only_for_missing_package(monkeypatch):
    from unittest.mock import Mock

    from scripts import verify_registry

    sleep = Mock()
    monkeypatch.setattr(verify_registry.time, "sleep", sleep)
    missing = RuntimeError("trace-recall was not found in the package registry")
    run = Mock(side_effect=[missing, "installed"])
    cmd = ["uvx", "--from", "trace-recall", "trace", "bootstrap"]
    assert verify_registry.production_bootstrap(run, cmd) == "installed"
    assert run.call_count == 2
    run.assert_called_with(*cmd, stdin="project\n")
    sleep.assert_called_once_with(10)

    run = Mock(side_effect=RuntimeError("invalid wheel"))
    with pytest.raises(RuntimeError, match="invalid wheel"):
        verify_registry.production_bootstrap(run, cmd)
    run.assert_called_once_with(*cmd, stdin="project\n")

    run = Mock(side_effect=missing)
    with pytest.raises(RuntimeError, match="not found"):
        verify_registry.production_bootstrap(run, cmd)
    assert run.call_count == 7


def test_each_installer_waits_for_the_new_version(monkeypatch):
    from unittest.mock import Mock

    from scripts import verify_registry

    sleep = Mock()
    monkeypatch.setattr(verify_registry.time, "sleep", sleep)
    missing = RuntimeError("No matching distribution found for trace-recall==9.9.9")

    run = Mock(side_effect=[missing, "installed"])
    assert verify_registry.production_install(run, "pip", "install", "trace-recall==9.9.9", extra={"A": "1"}) == "installed"
    run.assert_called_with("pip", "install", "trace-recall==9.9.9", extra={"A": "1"})
    sleep.assert_called_once_with(10)

    run = Mock(side_effect=missing)
    with pytest.raises(RuntimeError, match="No matching distribution"):
        verify_registry.production_install(run, "pip", "install", "trace-recall==9.9.9")
    assert run.call_count == 7
