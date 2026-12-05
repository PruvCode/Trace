"""Exercise online backups with real SQLite connections and a controlled clock."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from trace_memory import cli, project


@pytest.fixture
def backup(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    project.init_project(root)
    return root, tmp_path / "snapshot.db"


@pytest.fixture
def clock(monkeypatch):
    time = SimpleNamespace(now=0.0)
    monkeypatch.setattr(project, "monotonic", lambda: time.now)
    return time


@pytest.fixture
def source_connection(monkeypatch):
    connect = sqlite3.connect

    def use(factory):
        def open_connection(database, *args, **kwargs):
            if kwargs.get("uri") and database.endswith("?mode=ro"):
                kwargs["factory"] = factory
            return connect(database, *args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", open_connection)

    return use


def assert_clean_failure(target):
    assert not target.exists()
    assert not list(target.parent.glob(".trace-backup-*"))


@pytest.mark.parametrize(("mib", "seconds"), [(0, 30), (10, 31), (100, 40), (1024, 132.4), (5120, 542), (8192, 600)])
def test_auto_allowance_uses_sqlite_pages(mib, seconds):
    class Sizing:
        def execute(self, query):
            values = {"PRAGMA page_count": mib * 128, "PRAGMA page_size": 8192}
            return SimpleNamespace(fetchone=lambda: (values[query],))

    assert project._automatic_backup_timeout(Sizing()) == pytest.approx(seconds)


@pytest.mark.parametrize("mib", [0, 100])
def test_auto_allowance_applies_to_sqlite_copy(backup, clock, source_connection, mib):
    root, target = backup
    source_path = project.db_path(root)
    before = source_path.read_bytes()
    queried = []
    with closing(sqlite3.connect(source_path)) as conn:
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        page_bytes = conn.execute("PRAGMA page_count").fetchone()[0] * page_size
    sized_bytes = mib * 1024**2 if mib else page_bytes

    class TimedSource(sqlite3.Connection):
        def execute(self, sql, *args):
            queried.append(sql)
            if mib and sql == "PRAGMA page_count":
                return SimpleNamespace(fetchone=lambda: (sized_bytes // page_size,))
            return super().execute(sql, *args)

        def backup(self, destination, *, pages, progress):
            assert pages == 256

            def timed(status, remaining, total):
                if status == sqlite3.SQLITE_DONE:
                    # Cross the old 30-second cutoff while staying within the calculated budget.
                    clock.now = 30 + sized_bytes / (20 * 1024**2)
                progress(status, remaining, total)

            super().backup(destination, pages=pages, progress=timed)

    source_connection(TimedSource)
    assert project.backup_project(root, target) == target
    assert queried == ["PRAGMA page_count", "PRAGMA page_size"]
    assert source_path.read_bytes() == before
    with closing(sqlite3.connect(target)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert not list(target.parent.glob(".trace-backup-*"))


@pytest.mark.parametrize("override", [0, -1, float("nan"), float("inf"), float("-inf")])
def test_invalid_override_is_rejected_by_api_and_cli(backup, capsys, override):
    root, target = backup
    with pytest.raises(project.TraceUserError, match="invalid backup timeout") as error:
        project.backup_project(root, target, timeout_seconds=override)
    assert "positive, finite" in error.value.why
    assert cli.main(["backup", str(target), "--project", str(root), f"--timeout={override}"]) == 2
    assert "positive, finite" in capsys.readouterr().err
    assert_clean_failure(target)


def test_cli_rejects_a_nonnumeric_override(backup, capsys):
    root, target = backup
    with pytest.raises(SystemExit) as error:
        cli.main(["backup", str(target), "--project", str(root), "--timeout", "soon"])
    assert error.value.code == 2
    assert "invalid float value" in capsys.readouterr().err
    assert_clean_failure(target)


def test_explicit_allowance_checks_done_and_skips_sizing(backup, clock, source_connection, capsys):
    root, target = backup

    class TimedSource(sqlite3.Connection):
        def execute(self, sql, *args):
            pytest.fail(f"explicit timeout unexpectedly queried {sql}")

        def backup(self, destination, *, pages, progress):
            def timed(status, remaining, total):
                if status == sqlite3.SQLITE_DONE:
                    clock.now = 31
                progress(status, remaining, total)

            super().backup(destination, pages=pages, progress=timed)

    source_connection(TimedSource)
    args = ["backup", str(target), "--project", str(root), "--timeout"]
    assert cli.main([*args, "31"]) == 2
    assert "31-second overall timeout" in capsys.readouterr().err
    assert_clean_failure(target)

    clock.now = 0
    assert cli.main([*args, "31.5"]) == 0
    assert "backup written" in capsys.readouterr().out
    with closing(sqlite3.connect(target)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_retries_and_recopied_pages_dont_reset_stall_timer(backup, clock, source_connection):
    root, target = backup

    class RestartingSource(sqlite3.Connection):
        def backup(self, destination, *, pages, progress):
            for at, status, remaining, total in (
                (1, sqlite3.SQLITE_OK, 512, 768),
                (15, sqlite3.SQLITE_OK, 928, 1024),
                (27, sqlite3.SQLITE_OK, 768, 1024),
                (31, sqlite3.SQLITE_BUSY, 512, 1024),
            ):
                clock.now = at
                progress(status, remaining, total)
            pytest.fail("stall did not stop backup")

    source_connection(RestartingSource)
    with pytest.raises(project.TraceUserError) as error:
        project.backup_project(root, target, timeout_seconds=120)
    assert "stalled for 30 seconds" in error.value.why
    assert_clean_failure(target)


def test_overall_timeout_holds_even_when_progress_continues(backup, clock, source_connection):
    root, target = backup

    class SlowSource(sqlite3.Connection):
        def backup(self, destination, *, pages, progress):
            for step, at in enumerate((20, 40, 55, 60), start=1):
                clock.now = at
                progress(sqlite3.SQLITE_OK, 2048 - step * 256, 2048)
            pytest.fail("overall deadline did not stop backup")

    source_connection(SlowSource)
    with pytest.raises(project.TraceUserError) as error:
        project.backup_project(root, target, timeout_seconds=60)
    assert "60-second overall timeout" in error.value.why
    assert_clean_failure(target)


def test_real_sqlite_lock_stalls_and_cleans_up(backup, clock, source_connection):
    root, target = backup
    source = project.db_path(root)
    statuses = []

    class LockedSource(sqlite3.Connection):
        def backup(self, destination, *, pages, progress):
            # The exclusive lock starts after size detection so SQLite reports it
            # through a real backup step. The test clock avoids waiting in SQLite.
            self.execute("PRAGMA busy_timeout=0")
            with closing(sqlite3.connect(source, timeout=0)) as other:
                assert other.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
                other.execute("BEGIN EXCLUSIVE")

                def blocked(status, remaining, total):
                    statuses.append(status)
                    clock.now = 30
                    progress(status, remaining, total)

                super().backup(destination, pages=pages, progress=blocked, sleep=0)

    source_connection(LockedSource)
    with pytest.raises(project.TraceUserError) as error:
        project.backup_project(root, target, timeout_seconds=120)
    assert statuses and statuses[0] in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    assert "stalled for 30 seconds" in error.value.why
    assert_clean_failure(target)


def test_real_sqlite_copy_restarts_after_concurrent_commit(backup, clock, source_connection):
    root, target = backup
    with closing(sqlite3.connect(project.db_path(root))) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        padding = writer.execute("PRAGMA page_size").fetchone()[0] * 1024
        writer.execute("CREATE TABLE backup_probe (value TEXT, padding BLOB)")
        writer.execute("INSERT INTO backup_probe VALUES ('before', zeroblob(?))", (padding,))
        writer.commit()
        callbacks = []

        class LiveSource(sqlite3.Connection):
            def backup(self, destination, *, pages, progress):
                def concurrent_write(status, remaining, total):
                    callbacks.append(status)
                    clock.now += 5
                    progress(status, remaining, total)
                    if len(callbacks) == 1:
                        assert status == sqlite3.SQLITE_OK
                        writer.execute("UPDATE backup_probe SET value = 'committed during backup'")
                        writer.commit()

                super().backup(destination, pages=pages, progress=concurrent_write)

        source_connection(LiveSource)
        assert project.backup_project(root, target, timeout_seconds=120) == target
    assert callbacks[-1] == sqlite3.SQLITE_DONE and clock.now >= 30
    with closing(sqlite3.connect(target)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT value FROM backup_probe").fetchone() == ("committed during backup",)


def test_publish_never_overwrites_a_concurrently_created_destination(backup, source_connection):
    root, target = backup

    class RacedSource(sqlite3.Connection):
        def backup(self, destination, **options):
            super().backup(destination, **options)
            target.write_bytes(b"already belongs to another writer")

    source_connection(RacedSource)
    with pytest.raises(project.TraceUserError):
        project.backup_project(root, target)
    assert target.read_bytes() == b"already belongs to another writer"
    assert not list(target.parent.glob(".trace-backup-*"))
