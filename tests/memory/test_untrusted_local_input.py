"""A cloned repository and pasted text are untrusted: no writes through links, no runaway patterns."""

import subprocess
import sys

import pytest

from memory import opencode_service as service_mod
from memory import search_routing, stacktrace


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
@pytest.mark.parametrize("linked", ["folder", "file"])
def test_service_log_does_not_follow_a_link_out_of_the_project(tmp_path, linked):
    project, outside = tmp_path.resolve() / "repo", tmp_path.resolve() / "outside"
    project.mkdir()
    outside.mkdir()
    target = outside / "service.log"
    target.write_text("mine\n")
    folder = project / ".trace-service"
    if linked == "folder":
        folder.symlink_to(outside)
    else:
        folder.mkdir()
        (folder / "service.log").symlink_to(target)
    opencode = tmp_path / "opencode.db"
    opencode.touch()
    service = service_mod.get_service(project, opencode_db_path=opencode)

    assert service.ensure_running()["status"] == "error"

    assert target.read_text() == "mine\n"
    assert [path.name for path in outside.iterdir()] == ["service.log"]


def test_service_log_still_records_errors_in_the_project(tmp_path):
    service = service_mod.get_service(tmp_path, opencode_db_path=tmp_path / "opencode.db")
    service._log("capture error")
    assert "capture error" in (tmp_path / ".trace-service" / "service.log").read_text()


def test_long_runs_of_blank_lines_do_not_stall_parsing():
    # A separate process, so a runaway pattern fails the test instead of hanging it.
    code = ("from memory import search_routing, stacktrace\n"
            "text = 'why does this fail' + '\\n' * 60_000 + 'please'\n"
            "stacktrace.parse(text)\nsearch_routing.parse(text)\n")
    subprocess.run([sys.executable, "-c", code], check=True, timeout=10)


def test_blank_lines_before_frames_and_fields_are_still_recognized():
    python = stacktrace.parse('x\n\n\n  File "app/a.py", line 3, in run\n\nValueError: bad value')
    assert [(f.raw_file, f.function, f.line) for f in python.frames] == [("app/a.py", "run", 3)]
    assert "bad value" in python.error_messages
    native = stacktrace.parse("\n\n  #0 0x00ff in main at src/app.c:12\n")
    assert [(f.raw_file, f.function, f.line) for f in native.frames] == [("src/app.c", "main", 12)]
    # A "field:" line marks pasted text, where AND is a word rather than a search operator.
    assert not search_routing.parse("notes\n\n\n  owner: queue AND jobs").literal
    assert search_routing.parse("notes\n\n\n  owner queue AND jobs").literal
