from contextlib import closing
import os

from memory import episodic, freshness, session_context, store, structural
from trace_memory import project


def test_symbol_snapshot_edit_move_and_delete(tmp_path):
    file = tmp_path / "app.py"
    code = "def charge(): return 1\ndef update(): return 2\n"
    file.write_text(code)
    project.init_project(tmp_path)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        key = episodic.record_event(conn, type="decision", repo="demo", file=file.name, symbol="charge",
                                    payload={"message": "billing rounding choice"})

        def status():
            return freshness.check(conn, tmp_path, key, file.name)[0]

        assert status() == "current"
        stamp = file.stat().st_mtime_ns
        file.write_text("# comment\n" + code.replace("2", "3"))
        assert status() == "current"
        for prefix in ("async ", "@cached\n"):
            file.write_text(prefix + code)
            assert status() == "stale"
        file.write_text(code.replace("charge", "renamed"))
        os.utime(file, ns=(stamp, stamp))
        assert status() == "stale"
        assert "may be stale" in session_context.search_context(conn, "billing", project_root=tmp_path)[0]["freshness"]
        file.write_text(code)
        assert status() == "current"
        file.write_bytes(b"\0")
        assert status() == "unknown"
        file.write_text(code)
        file.rename(tmp_path / "new.py")
        structural.ensure_structural_memory(tmp_path)
        assert status() == "moved"
        (tmp_path / "new.py").unlink()
        assert status() == "deleted"
