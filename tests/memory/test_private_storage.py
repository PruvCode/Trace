"""Stored conversations are readable only by the account that owns the project."""

import os
import stat

import pytest

from memory import store
from trace_memory import project

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")


def modes(root):
    folder = root / ".agent-memory"
    return [stat.S_IMODE(path.stat().st_mode) for path in (folder, folder / "memory.db")]


def test_a_new_database_is_private_whatever_the_umask(tmp_path):
    previous = os.umask(0)
    try:
        project.init_project(tmp_path)
    finally:
        os.umask(previous)
    assert modes(tmp_path) == [0o700, 0o600]


def test_a_database_from_an_older_version_becomes_private(tmp_path):
    project.init_project(tmp_path)
    (tmp_path / ".agent-memory").chmod(0o755)
    (tmp_path / ".agent-memory" / "memory.db").chmod(0o644)
    store.connect(project.db_path(tmp_path)).close()
    assert modes(tmp_path) == [0o700, 0o600]
