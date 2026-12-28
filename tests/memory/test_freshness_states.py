"""What each kind of change does to saved memory. Every case checks the state and what both renderers say about it."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from memory import context_engine, decisions, engineering_brief, episodic, freshness, lookup, mcp_server, session_context, source_files, store, transcript
from tests.integration.test_stale_context_delivery import ASK, CHANGED, CODE, DECISION, brief, deliver, git, remember, repo  # noqa: F401
from trace_memory import project

STATES = {"current": "", "stale": "STALE - check current code", "unknown": "FRESHNESS UNKNOWN - check current code",
          "not_applicable": ""}


@pytest.fixture
def shop(repo):  # noqa: F811
    project.init_project(repo)
    return repo


def connect(root):
    return closing(store.connect(project.db_path(root)))


def event(conn, number):
    return episodic.search_events(conn, ids=[number], limit=1)[0]


def assess(root, number):
    with connect(root) as conn:
        return freshness.assess(conn, root, [event(conn, number)])[number]


def expect(root, number, state, text=DECISION):
    """The same answer from the check, from R1 and R2, and from the engineering brief."""
    assert assess(root, number).state == state
    for shown in (deliver(root, "r1").raw_text, deliver(root, "r2").raw_text, brief(root).text):
        line = next(line for line in shown.splitlines() if text[:-1] in line)
        assert [label for label in STATES.values() if label and label in line] == ([STATES[state]] if STATES[state] else []), shown


def change(root, text=CHANGED, name="payments.py"):
    (root / name).write_text(text, encoding="utf-8")


def commit(root, message="Change"):
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


# --- What happened to the file --------------------------------------------------------------------------------------

def test_unchanged_changed_and_restored(shop):
    number = remember(shop)
    expect(shop, number, "current")
    change(shop)
    expect(shop, number, "stale")
    commit(shop)  # Committing the change does not make the decision current.
    expect(shop, number, "stale")
    change(shop, CODE)
    expect(shop, number, "current")


def test_deleted_and_renamed(shop):
    number = remember(shop)
    (shop / "payments.py").rename(shop / "billing.py")
    project.ensure_structural_memory(shop)
    expect(shop, number, "stale")
    assert "moved to billing.py" in assess(shop, number).reason
    (shop / "billing.py").unlink()
    expect(shop, number, "stale")
    assert "no longer exists" in assess(shop, number).reason


def test_another_file_changing_means_nothing(shop):
    number = remember(shop)
    change(shop, "print('hi')\n", "other.py")
    commit(shop)
    expect(shop, number, "current")


def test_switching_branches(shop):
    number = remember(shop)
    git(shop, "switch", "-qc", "retry-more")
    change(shop)
    commit(shop)
    expect(shop, number, "stale")
    git(shop, "switch", "-q", "main")
    expect(shop, number, "current")


def test_worktrees_are_judged_by_their_own_files(shop, tmp_path):
    other = tmp_path.resolve() / "projects" / "shop-2"
    git(shop, "worktree", "add", "-q", str(other), "-b", "second")
    project.init_project(other)
    here, there = remember(shop), remember(other)
    change(other)
    expect(shop, here, "current")
    expect(other, there, "stale")


# --- Which evidence exists ------------------------------------------------------------------------------------------

def test_a_decision_without_a_file_needs_no_warning(shop):
    number = remember(shop, file=None)
    change(shop)
    expect(shop, number, "not_applicable")


def drop_snapshots(root):
    """A database from before v0.1.2 has events and no snapshots."""
    with connect(root) as conn, conn:
        conn.execute("DROP TABLE event_snapshots")


def test_an_older_database_without_snapshots(shop):
    os.utime(shop / "payments.py", (1_600_000_000, 1_600_000_000))
    number = remember(shop)
    drop_snapshots(shop)
    expect(shop, number, "unknown")  # The file looks untouched, but nothing proves it.
    change(shop)
    os.utime(shop / "payments.py", (2_000_000_000, 2_000_000_000))
    expect(shop, number, "stale")
    (shop / "payments.py").unlink()
    expect(shop, number, "stale")


def test_a_decision_linked_to_a_commit(shop):
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=shop, capture_output=True, text=True, check=True).stdout.strip()
    by_commit = remember(shop, commit=sha)
    by_evidence = remember(shop, "Payment retries must be logged.", file=None,
                           evidence=[{"type": "git", "commit": sha, "path": "payments.py"}])
    expect(shop, by_commit, "current")
    expect(shop, by_evidence, "current", "Payment retries must be logged.")
    change(shop)
    expect(shop, by_commit, "stale")
    expect(shop, by_evidence, "stale", "Payment retries must be logged.")


def test_a_commit_git_no_longer_has_is_unknown(shop):
    expect(shop, remember(shop, commit="a" * 40), "unknown")


def with_files(root, *names, **changed):
    for name in names:
        change(root, f"NAME = {name!r}\n", name)
    with connect(root) as conn:
        return episodic.record_event(conn, type="decision", repo="shop", project_root=root, payload={
            "message": DECISION, "status": "verified", "changed": {"files": list(names), **changed}})


def test_several_files_need_only_one_change(shop):
    number = with_files(shop, "a.py", "b.py", "c.py")
    expect(shop, number, "current")
    change(shop, "NAME = 'other'\n", "b.py")
    expect(shop, number, "stale")
    assert "b.py changed" in assess(shop, number).reason
    change(shop, "NAME = 'b.py'\n", "b.py")
    expect(shop, number, "current")
    (shop / "c.py").unlink()
    expect(shop, number, "stale")


def test_files_that_were_not_compared_are_not_called_current(shop):
    expect(shop, with_files(shop, "a.py", more_files=3), "unknown")


def test_a_file_edited_before_a_late_save_has_no_snapshot(shop):
    """OpenCode's earlier chats are read later. A file edited in between does not show what was decided."""
    change(shop, "NAME = 1\n", "a.py")
    with connect(shop) as conn:
        number = episodic.record_event(conn, type="decision", repo="shop", project_root=shop, timestamp="2024-01-01T00:00:00+00:00",
                                       payload={"message": DECISION, "status": "verified", "changed": {"files": ["a.py"]}})
    expect(shop, number, "unknown")


# --- When the check itself fails: never current ---------------------------------------------------------------------

def test_a_missing_project_folder(shop, tmp_path):
    number = remember(shop)
    with connect(shop) as conn:
        for root in (None, tmp_path / "gone"):
            assert freshness.assess(conn, root, [event(conn, number)])[number].state == "unknown"
            text = context_engine.deliver_context(conn, root, query=ASK, config=context_engine.ContextDeliveryConfig(
                mode="adaptive", renderer="r2")).raw_text
            assert "FRESHNESS UNKNOWN" in text and DECISION[:-1] in text


def test_a_database_failure_during_the_check(shop, monkeypatch, capsys):
    number = remember(shop)
    monkeypatch.setattr(freshness, "_rows", lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError("secret text")))
    expect(shop, number, "unknown")
    assert "OperationalError" in (told := capsys.readouterr().err) and "secret text" not in told


@pytest.mark.parametrize("error", [AttributeError, KeyError, RuntimeError])
def test_a_programming_error_in_the_check(shop, monkeypatch, capsys, error):
    """The reported defect: a call that cannot work was read as proof that nothing changed."""
    number = remember(shop)
    monkeypatch.setattr(freshness, "_compare", lambda *_: (_ for _ in ()).throw(error("secret text")))
    expect(shop, number, "unknown")
    assert error.__name__ in (told := capsys.readouterr().err) and "secret text" not in told


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions")
def test_a_file_that_may_not_be_read(shop):
    number = remember(shop)
    (shop / "payments.py").chmod(0)
    try:
        expect(shop, number, "unknown")
    finally:
        (shop / "payments.py").chmod(0o600)


# --- Who saved it, and its life afterwards --------------------------------------------------------------------------

def agent(root, monkeypatch):
    monkeypatch.setattr(mcp_server, "_DB_PATH", project.db_path(root))
    monkeypatch.setattr(mcp_server, "_ROOT_PATH", root)
    monkeypatch.setattr(mcp_server, "_INTEGRATION_MARKER", None)
    monkeypatch.setattr(mcp_server, "_CHECK_INTEGRATION", None)
    return mcp_server


def test_an_agents_decision_stays_linked_after_the_user_confirms_it(shop, monkeypatch):
    server = agent(shop, monkeypatch)
    saved = server.record_event(type="decision", message=DECISION, file="payments.py", symbol="charge")["id"]
    assert assess(shop, saved).state == "current"
    change(shop)  # Before the review: confirming a decision later does not vouch for this change.
    assert assess(shop, saved).state == "stale"
    kept = server.review_decisions("keep it", keep=[saved])[0]["id"]
    with connect(shop) as conn:
        assert (event(conn, kept).file, event(conn, kept).symbol) == ("payments.py", "charge")
    assert assess(shop, kept).state == "stale"
    assert re.search(r"STALE.*3 attempts", brief(shop).text)
    change(shop, CODE)
    assert assess(shop, kept).state == "current"


@pytest.mark.parametrize("by_user", [True, False], ids=["verified", "confirmed"])
def test_an_automatically_saved_decision_goes_stale(shop, by_user):
    number = with_files(shop, "a.py")
    with connect(shop) as conn, conn:
        conn.execute("UPDATE events SET payload = json_set(payload, '$.review', 'waiting', '$.status', 'observed') WHERE id = ?", (number,))
    with connect(shop) as conn:
        kept = decisions.review(conn, shop, [number], by_user=by_user)[0]["id"]
    assert assess(shop, kept).state == "current"
    change(shop, "NAME = 'other'\n", "a.py")
    assert assess(shop, kept).state == "stale"
    assert re.search(r"STALE.*3 attempts", brief(shop).text)
    if by_user:
        expect(shop, kept, "stale")


def test_replaced_and_dropped_decisions_are_never_delivered(shop):
    old = remember(shop)
    remember(shop, "Payment retries must stop after 5 attempts.", payload={"supersedes": [old]})
    dropped = with_files(shop, "a.py")
    with connect(shop) as conn, conn:
        conn.execute("UPDATE events SET payload = json_set(payload, '$.review', 'waiting', '$.status', 'observed') WHERE id = ?", (dropped,))
    with connect(shop) as conn:
        decisions.review(conn, shop, drop=[dropped])
    for text in (deliver(shop, "r1").raw_text, deliver(shop, "r2").raw_text, brief(shop).text):
        assert "3 attempts" not in text and "5 attempts" in text


# --- What the agent reads -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("renderer", ["r1", "r2"])
def test_a_small_budget_never_drops_a_warning(shop, renderer):
    for number in range(12):
        remember(shop, f"Payment retries rule {number} must hold for provider {number}.")
    change(shop)
    for budget in (1, 40, 200):
        for text in (deliver(shop, renderer, budget=budget).raw_text, brief(shop, budget=budget).text):
            lines = [line for line in text.splitlines() if "must hold" in line]
            assert lines and all("STALE" in line for line in lines), text


def test_the_same_words_without_a_link_do_not_hide_the_warning(shop):
    remember(shop)
    remember(shop, file=None)
    change(shop)
    for renderer in ("r1", "r2"):
        lines = [line for line in deliver(shop, renderer).raw_text.splitlines() if "3 attempts" in line]
        assert lines and all("STALE" in line for line in lines)


def test_a_finding_that_cannot_be_checked_is_listed_apart(shop):
    os.utime(shop / "payments.py", (1_600_000_000, 1_600_000_000))
    remember(shop, "Payment retries live in charge.", type="observation")
    assert "CURRENT STATE" in brief(shop).text
    drop_snapshots(shop)
    text = brief(shop).text
    assert "CURRENT STATE" not in text and re.search(r"FRESHNESS UNKNOWN.*live in charge", text)


def test_a_vague_request_keeps_the_warnings(shop):
    """A request that names no topic gets every decision through a second route."""
    remember(shop)
    change(shop)
    result = deliver(shop, query="continue with the earlier plan")
    assert result.route == "DEFER_TO_RECOVERY"
    assert "STALE" in result.raw_text and "payments.py changed" in result.raw_text


def test_mcp_search_and_lookup_say_what_changed(shop, monkeypatch):
    server = agent(shop, monkeypatch)
    remember(shop, symbol="charge")
    remember(shop, "Payment retries must be logged.", file=None)
    for records in (server.search_events(query="payment retries"), server.expand_memory(query="payment retries")["events"]):
        assert [record.get("freshness") for record in records] in (["current", None], [None, "current"])
    change(shop)
    for records in (server.search_events(query="payment retries"), server.expand_memory(query="payment retries")["events"]):
        linked = next(record for record in records if record["file"])
        assert "payments.py changed" in linked["freshness"] and linked["needs_revalidation"] is True
        assert "freshness" not in next(record for record in records if not record["file"])
    project.ensure_structural_memory(shop)
    with connect(shop) as conn:
        card = lookup._card(conn, shop, dict(conn.execute(
            "SELECT n.*, f.source_hash AS stamp FROM graph_nodes n JOIN structural_fragments f ON f.file = n.path"
            " WHERE n.name = 'charge'").fetchone()), 400, set(), {})
    assert "3 attempts" in card["decision_text"][0] and "changed" in next(iter(card["decisions_to_recheck"].values()))


def test_recall_and_history_say_what_changed(shop):
    with_files(shop, "a.py")
    change(shop, "NAME = 'other'\n", "a.py")
    with connect(shop) as conn:
        found = session_context.search_context(conn, "payment retries", project_root=shop)[0]
        assert "a.py changed" in found["freshness"] and found["needs_revalidation"]
        recent = session_context._recent_findings(conn, shop)
        assert "a.py changed" in recent[0]["role"] and recent[0]["uncertain"]


def test_a_receipt_notices_that_freshness_changed(shop):
    remember(shop)
    ledger = context_engine.RecoveryLedger()

    def items():
        with connect(shop) as conn:
            return context_engine.compile_memory_items(conn, shop, query=ASK)[0]

    ledger.record_initial(items(), epoch="e")
    assert not ledger.needs_delivery(items()[0], epoch="e")
    change(shop)
    assert ledger.needs_delivery(items()[0], epoch="e")


def test_many_decisions_share_one_read_and_one_query(shop, monkeypatch):
    for number in range(30):
        remember(shop, f"Payment retries rule {number} must hold.")
    reads, queries, read = [], [], source_files.read_source
    monkeypatch.setattr(source_files, "read_source", lambda *a, **k: reads.append(a) or read(*a, **k))
    with connect(shop) as conn:
        conn.set_trace_callback(lambda sql: queries.append(sql) if "event_snapshots" in sql and "FROM event_snapshots" in sql else None)
        context_engine.compile_memory_items(conn, shop, query=ASK)
    assert len(reads) == 1 and len(queries) == 1


def test_older_versions_can_still_open_the_database(shop):
    """The only addition is a table that older versions never read."""
    with_files(shop, "a.py")
    with connect(shop) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "event_file_snapshots" in names
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        columns = [row[1] for row in conn.execute("PRAGMA table_info(event_snapshots)")]
    assert columns in ([], ["event_id", "digest", "symbol", "symbol_digest"])


def test_brief_metadata_still_lists_what_is_stale(shop):
    number = remember(shop)
    change(shop)
    result = project.engineering_brief(shop, ASK)
    assert result["stale"][0].startswith(f"decision #{number} linked source stale (payments.py)")
    json.dumps(result)
    assert isinstance(brief(shop), engineering_brief.BriefResult)


@pytest.mark.parametrize("status", ["verified", "observed"])
def test_the_message_a_stale_decision_came_from_is_marked_too(shop, status):
    """The user's own words also arrive as a requirement. They must not vouch for code that changed since."""
    said = f"{DECISION} Please also keep the API unchanged."
    other = "Payment retries must be logged with the order number."
    with connect(shop) as conn:
        first = transcript.record_message(conn, session_id="old", role="user", content=said)
        second = transcript.record_message(conn, session_id="old", role="user", content=other)
        for text in (DECISION, "Use a queue in the worker."):  # The second one only happened after the other message.
            episodic.record_event(conn, type="decision", repo="shop", file="payments.py", project_root=shop,
                                  payload={"message": text, "status": status},
                                  evidence=[{"type": "transcript", "message_id": first if text == DECISION else second}])

    def lines(words):
        shown = [deliver(shop, "r1").raw_text, deliver(shop, "r2").raw_text, brief(shop, budget=600).text]
        found = [[line for line in text.splitlines() if words in line and line.startswith("- ") and "linked source" not in line]
                 for text in shown]
        assert all(found), shown
        return [line for group in found for line in group]

    assert not any("STALE" in line for line in lines("3 attempts"))
    change(shop)
    assert all("STALE" in line for line in lines("3 attempts"))
    assert not any("STALE" in line for line in lines("must be logged"))


def test_edits_after_a_commit_in_the_same_turn_are_part_of_the_decision(shop):
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=shop, capture_output=True, text=True, check=True).stdout.strip()
    change(shop)
    with connect(shop) as conn:
        number = episodic.record_event(
            conn, type="decision", repo="shop", project_root=shop, evidence=[{"type": "git", "commit": sha, "path": "payments.py"}],
            payload={"message": DECISION, "status": "verified", "changed": {"files": ["payments.py"], "commits": [sha]}})
        def recalled():
            return session_context._scoped_findings(conn, shop, None, "payment retries")[0]["freshness"]

        expect(shop, number, "current")
        assert recalled() == "current"
        change(shop, CODE)  # Back to the commit, which is not what was decided.
        expect(shop, number, "stale")
        assert recalled() == "stale"


def test_settings_that_agents_rewrite_are_not_what_was_decided(shop):
    settings = {".claude/settings.local.json", ".codex/config.toml", ".mcp.json", ".agents/hooks.json"}
    for name in (*settings, "worker.py"):
        (shop / name).parent.mkdir(exist_ok=True)
        (shop / name).write_text("{}\n")
    with connect(shop) as conn:
        found = decisions.changes(conn, shop, "2020-01-01T00:00:00+00:00")["files"]
    assert "worker.py" in found and not settings & set(found)
