"""File ownership checks shared by the OpenCode installer and teardown."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import os
import shutil
import tempfile
from pathlib import Path


INTEGRATION_DISABLED = "integration.disabled"


def integration_marker(project: Path) -> Path:
    from memory.opencode_service import SERVICE_DIR_NAME

    return project / SERVICE_DIR_NAME / INTEGRATION_DISABLED


def require_local_paths(project: Path, *paths: Path) -> None:
    """Reject links and junctions before touching files in a project."""
    from trace_memory.project import TraceUserError

    for path in paths:
        try:
            local = path.is_relative_to(project) and not path.is_symlink() and path.resolve() == path
        except (OSError, RuntimeError):
            local = False
        if not local:
            raise TraceUserError(
                f"refusing to modify {path}",
                "the integration path is redirected or outside the project.",
                "Use regular project-local files and directories for OpenCode integration.",
            )


_tracking = ContextVar("trace_installer_writes", default=None)


@contextmanager
def track_writes(originals, changes):
    """Track only installer-owned paths, never SQLite files or concurrent edits."""
    token = _tracking.set((originals, changes))
    try:
        yield
    finally:
        _tracking.reset(token)


def _check_original(path):
    state = _tracking.get()
    if state is None or path not in state[0]:
        return None
    originals, changes = state
    if path.is_symlink() or path.resolve() != path or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError(f"Unsafe installation path {path}")
    actual = path.read_bytes().decode() if path.exists() else None
    if actual != changes.get(path, originals[path]):
        raise ValueError(f"Concurrent edit at {path}. Close the host and retry.")
    return changes


def remove_managed(path: Path):
    changes = _check_original(path)
    path.unlink(missing_ok=True)
    if changes is not None:
        changes[path] = None


def atomic_write_text(path: Path, text: str) -> None:
    """Replace a config or plugin without exposing partially written text."""
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, prefix=".trace-", delete=False,
        ) as handle:
            temp = Path(handle.name)
            handle.write(text)
        if path.exists():
            shutil.copymode(path, temp)
        changes = _check_original(path)
        os.replace(temp, path)
        if changes is not None:
            changes[path] = text
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
