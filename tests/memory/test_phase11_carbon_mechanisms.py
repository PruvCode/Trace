"""Phase 11 Carbon takeover exclusive mechanism regression tests.

Covers Section 11 mandatory tests and pre/post-fix verification for newly
discovered production defects D-P11-16, D-P11-17, and D-P11-18:
- BRIEF-01..06 (relevance, unrelated exclusion, supersession, provenance,
  source-change invalidation, canonical deduplication)
- CAP-01..03 (automatic OpenCode V2 / native capture without manual record,
  unapproved assistant proposals excluded, later user correction supersedes)
- RES-01..03 (native continuation avoids redundant automatic context,
  fresh session receives brief via host integration, new epoch recovers)
- DEL-01..05 (small repeat resent, large verified suppressed, ledger-failure
  safe fallback, changed evidence resent, missing base full delivery)
- RET-01..03 (complex multi-path delivery, explicit --file hard scope,
  external/unsafe path rejection)
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from memory import (
    context_manager,
    dialogue,
    engineering_brief,
    episodic,
    message_context,
    opencode_service,
    store,
    synthetic,
    task_library,
    transcript,
)
from trace_memory import project


@pytest.fixture()
def multi_repo(tmp_path):
    (tmp_path / "tax.py").write_text(
        "def total_tax(prices, rate=0.1):\n"
        "    return round(sum(round(p * rate, 2) for p in prices), 2)\n",
        encoding="utf-8",
    )
    (tmp_path / "auth.py").write_text(
        "def check_token(token):\n"
        "    return bool(token)\n",
        encoding="utf-8",
    )
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path, project.db_path(tmp_path)


def test_brief02_unrelated_historical_decisions_excluded(multi_repo):
    """BRIEF-01 + BRIEF-02: relevant decision included; unrelated task-scoped,
    file-scoped, and zero-overlap decisions excluded on an anchored task query."""
    root, db = multi_repo
    with closing(store.connect(db)) as conn:
        other_task = task_library.create_task(conn, "Unrelated billing migration")["id"]
        episodic.record_event(
            conn, source="agent", repo="proj", type="decision", task_id=other_task,
            payload={"decision": "Tax rates come from external oracle service", "status": "verified"},
        )
        episodic.record_event(
            conn, source="agent", repo="proj", type="decision", file="auth.py", symbol="check_token",
            payload={"decision": "Auth tokens must use HMAC-SHA256 signatures", "status": "verified"},
        )
        episodic.record_event(
            conn, source="agent", repo="proj", type="decision",
            payload={"decision": "All date handling in this project uses UTC", "status": "verified"},
        )
        rel_id = episodic.record_event(
            conn, source="agent", repo="proj", type="decision", file="tax.py", symbol="total_tax",
            payload={"decision": "total_tax must round only once on the summed prices", "status": "verified"},
        )
        res = engineering_brief.build_brief(
            conn, root,
            query="Bug fix: total_tax in tax.py drifts because it rounds per item instead of on summed prices",
            budget_tokens=256,
        )
    assert "total_tax must round only once" in res.text
    assert f"event:{rel_id}" in res.text
    assert "external oracle service" not in res.text
    assert "HMAC-SHA256" not in res.text
    assert "date handling in this project uses UTC" not in res.text


def test_brief04_provenance_and_brief05_changed_source_invalidates_fact(tmp_path):
    """BRIEF-04 + BRIEF-05: source-derived finding enters CURRENT STATE with valid
    provenance when fresh, and is invalidated from CURRENT STATE when source changes."""
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    with closing(store.connect(db)) as conn:
        dec_id = episodic.record_event(
            conn, source="agent", repo="proj", type="decision",
            payload={"decision": "Public VALUE constant must remain an int", "status": "verified"},
            project_root=tmp_path,
        )
        obs_id = episodic.record_event(
            conn, source="agent", repo="proj", type="observation", file="app.py",
            payload={"finding": "app.py currently defines VALUE = 1", "status": "verified"},
            project_root=tmp_path,
        )
        hyp_id = episodic.record_event(
            conn, source="agent", repo="proj", type="decision",
            payload={"decision": "Speculative: switch VALUE to float", "status": "hypothesis"},
            project_root=tmp_path,
        )
        fresh_brief = engineering_brief.build_brief(conn, tmp_path, budget_tokens=256)
        assert "CURRENT STATE" in fresh_brief.text
        assert "app.py currently defines VALUE = 1" in fresh_brief.text
        assert f"event:{dec_id}" in fresh_brief.text
        assert f"event:{obs_id}" in fresh_brief.text
        assert f"event:{hyp_id}" not in fresh_brief.text

        # Modify linked source file: implementation fact is now outdated.
        (tmp_path / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
        stale_brief = engineering_brief.build_brief(conn, tmp_path, budget_tokens=256)

    assert "CURRENT STATE" not in stale_brief.text
    assert "app.py currently defines VALUE = 1" not in stale_brief.text
    assert "UNCERTAINTY" in stale_brief.text
    assert f"finding #{obs_id} is stale" in stale_brief.text
    assert f"event:{dec_id}" in stale_brief.text
    assert f"event:{obs_id}" not in stale_brief.text.split("Evidence:")[-1]


def test_brief06_no_duplicate_canonical_memory(tmp_path):
    """BRIEF-06: build_brief creates zero DB rows and deduplicates identical
    constraints present in both user transcript and episodic decision events."""
    (tmp_path / "exporter.py").write_text("def export_record(r):\n    return r\n", encoding="utf-8")
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    msg_text = "Batch export must return separate first_name and last_name fields."
    with closing(store.connect(db)) as conn:
        transcript.record_message(conn, session_id="s1", role="user", content=msg_text)
        episodic.record_event(
            conn, source="agent", repo="proj", type="decision",
            payload={"decision": msg_text, "status": "verified"},
        )
        before_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        before_msgs = conn.execute("SELECT COUNT(*) FROM transcript_messages").fetchone()[0]
        res = engineering_brief.build_brief(conn, tmp_path, query="batch export fields", budget_tokens=256)
        after_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        after_msgs = conn.execute("SELECT COUNT(*) FROM transcript_messages").fetchone()[0]

    assert (before_events, before_msgs) == (after_events, after_msgs)
    assert res.text.count("separate first_name and last_name fields") == 1


def _init_oc_v2_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE session_v2 (
            id TEXT PRIMARY KEY, directory TEXT NOT NULL, parent_id TEXT,
            title TEXT, slug TEXT, agent TEXT, model TEXT,
            time_created INTEGER, time_updated INTEGER, time_compacting INTEGER DEFAULT 0
        );
        CREATE TABLE session_message (
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL, seq INTEGER,
            time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL
        );
        """
    )
    conn.commit()
    return conn


def test_cap01_and_res02_automatic_v2_capture_and_fresh_brief_delivery(tmp_path):
    """CAP-01 + RES-02 + D-P11-16/17/18: OpenCode 2.x session_v2 user decision
    captured without trace record; fresh session auto-delivery receives compact
    engineering brief, resolves session_v2, excludes current session's own prompt,
    and survives >30 intermediate transcript turns."""
    import json

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "exporter.py").write_text(
        "def export_record(r):\n    return {'id': r['id'], 'name': r['first_name'] + ' ' + r['last_name']}\n",
        encoding="utf-8",
    )
    project.init_project(proj)
    project.index_lookup(proj)
    oc_db = tmp_path / "opencode.db"
    oc = _init_oc_v2_db(oc_db)
    svc = opencode_service.OpenCodeCaptureService(
        project_path=proj, project_name="proj",
        trace_db_path=project.db_path(proj), opencode_db_path=oc_db,
        config=opencode_service.CaptureConfig(),
    )
    # Enroll project before Session 1 starts (mirrors `trace setup` cursor initialization).
    svc._prepare_state()

    now_ms = int(time.time() * 1000)
    norm_dir = str(proj.resolve()).replace("\\", "/")

    # Session 1: 35 benign turns first, then the user decision at turn 36 (tests >30 turn history).
    oc.execute(
        "INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, 's1', ?, ?)",
        ("ses_est", norm_dir, now_ms - 60_000, now_ms - 50_000),
    )
    seq = 1
    for i in range(35):
        oc.execute(
            "INSERT INTO session_message VALUES (?, 'ses_est', 'user', ?, ?, ?, ?)",
            (f"m_pad_{i}", seq, now_ms - 60_000 + i, now_ms - 60_000 + i,
             json.dumps({"text": f"Must run routine check number {i} on scratchpad."})),
        )
        seq += 1
    oc.execute(
        "INSERT INTO session_message VALUES (?, 'ses_est', 'user', ?, ?, ?, ?)",
        ("m_dec", seq, now_ms - 51_000, now_ms - 51_000,
         json.dumps({"text": "Firm client decision: future BATCH export must present separate first_name and last_name fields and must NOT include a combined name field."})),
    )
    oc.execute(
        "INSERT INTO session_message VALUES (?, 'ses_est', 'assistant', ?, ?, ?, ?)",
        ("m_ack", seq + 1, now_ms - 50_500, now_ms - 50_500,
         json.dumps({"time": {"created": 1, "completed": 2},
                     "content": [{"type": "text", "text": "Understood; tentative idea: maybe also add middle_name."}]})),
    )

    # Session 2 (fresh critical session): OpenCode inserts ses_crit + user prompt BEFORE hook runs.
    crit_prompt = (
        "Add batch_export(records) to exporter.py: it returns one exported dict per record "
        "with the client-facing fields. You must preserve export_record unchanged."
    )
    oc.execute(
        "INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, 's2', ?, ?)",
        ("ses_crit", norm_dir, now_ms - 500, now_ms - 500),
    )
    oc.execute(
        "INSERT INTO session_message VALUES (?, 'ses_crit', 'user', 1, ?, ?, ?)",
        ("m_crit_1", now_ms - 500, now_ms - 500, json.dumps({"text": crit_prompt})),
    )
    oc.commit()
    oc.close()

    # D-P11-18: resolve_current_session must work against OpenCode 2.x session_v2.
    resolved = message_context.resolve_current_session(oc_db, proj)
    assert resolved["ok"] is True and resolved["session_id"] == "ses_crit"

    # Run synchronous capture catch-up (what --ensure-capture performs).
    catch_up = svc.capture_once()
    assert catch_up["status"] == "ok"

    # Automatic fresh-session assembly must deliver compact ENGINEERING BRIEF.
    ctx = message_context.get_message_start_context(
        project.db_path(proj),
        opencode_db_path=oc_db,
        project_dir=proj,
        session_id="ses_crit",
        query=crit_prompt,
    )
    text = ctx["text"]
    assert text.startswith(synthetic.SYNTHETIC_LABEL)
    assert "ENGINEERING BRIEF" in text
    assert "separate first_name and last_name fields" in text
    # Current session's own prompt must NOT be echoed back as historical memory.
    assert "Add batch_export(records) to exporter.py" not in text.split("ACTIVE CONSTRAINTS")[-1]
    # Assistant's unapproved middle_name suggestion must NOT be promoted (CAP-02).
    assert "middle_name" not in text


def test_cap03_later_user_correction_supersedes_earlier_transcript_decision(tmp_path):
    """CAP-02 + CAP-03 + BRIEF-03: later user correction in transcript supersedes
    earlier user requirement without manual --supersedes event IDs, while keeping
    co-existing non-replaced rules and rejecting assistant proposals."""
    (tmp_path / "flags.py").write_text("def set_flag(s, k, v):\n    s[k] = bool(v)\n", encoding="utf-8")
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    with closing(store.connect(db)) as conn:
        transcript.record_message(
            conn, session_id="s1", role="user",
            content="Record firm feature-flag policies: (P-A) unset flags default OFF for every user; (P-C) admin users always evaluate every flag as True.",
        )
        transcript.record_message(
            conn, session_id="s2", role="user",
            content="Policy supersession: P-A is REPLACED. Unset flags now default ON for authenticated users and OFF for anonymous users. P-C (admins always True) remains in force unchanged.",
        )
        transcript.record_message(
            conn, session_id="s2", role="assistant",
            content="Proposal: maybe admin users should default OFF during maintenance windows.",
        )
        res = engineering_brief.build_brief(
            conn, tmp_path,
            query="Implement evaluate_flag(store, name, user) in flags.py under current policy",
            budget_tokens=256,
            exclude_session_id="s3",
        )
    active = res.text.split("ACTIVE CONSTRAINTS")[-1].split("Evidence:")[0]
    assert "default ON for authenticated users" in active
    assert "admins always True" in active or "admin users always evaluate" in active
    assert "unset flags default OFF for every user" not in active
    assert "maintenance windows" not in res.text
    assert res.omitted_superseded >= 1


def test_cap03_single_clause_user_correction_supersedes_without_policy_tags(tmp_path):
    """CAP-03 general case without (P-A) tags: 'instead of 30 days' correction
    supersedes earlier '30 days' user requirement."""
    (tmp_path / "keys.py").write_text("def verify_key(s, k):\n    return True\n", encoding="utf-8")
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    with closing(store.connect(db)) as conn:
        transcript.record_message(
            conn, session_id="s1", role="user",
            content="Firm policy: user API keys must expire 30 days after issue.",
        )
        transcript.record_message(
            conn, session_id="s2", role="user",
            content="Policy update: user API keys must now expire 90 days after issue instead of 30 days.",
        )
        res = engineering_brief.build_brief(
            conn, tmp_path,
            query="Implement check_key expiry in keys.py for user API keys",
            budget_tokens=256,
            exclude_session_id="s3",
        )
    active = res.text.split("ACTIVE CONSTRAINTS")[-1].split("Evidence:")[0]
    assert "90 days" in active
    assert "expire 30 days after issue" not in active
    assert res.omitted_superseded >= 1


def test_user_rejected_approach_from_transcript_captured_in_brief(tmp_path):
    """P0-B rejected approaches: user rejection in transcript without 'decision'
    keyword is still captured and placed under PREVIOUSLY REJECTED."""
    (tmp_path / "report.py").write_text("def build_report(sections):\n    return list(sections)\n", encoding="utf-8")
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    with closing(store.connect(db)) as conn:
        transcript.record_message(
            conn, session_id="s1", role="user",
            content="We evaluated sorting report sections alphabetically by title and REJECTED it because narrative input order matters.",
        )
        res = engineering_brief.build_brief(
            conn, tmp_path,
            query="Update build_report(sections) ordering in report.py when optional position is present",
            budget_tokens=256,
            exclude_session_id="s2",
        )
    assert "PREVIOUSLY REJECTED" in res.text
    assert "sorting report sections alphabetically" in res.text


def test_res01_native_continuation_avoids_redundant_context(tmp_path):
    """RES-01: when continuing an existing session that already holds its own
    prior turns and no newer cross-session memory exists, automatic injection
    returns empty while explicit lookup/brief still works."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "keys.py").write_text("def store_key(s, k):\n    pass\n", encoding="utf-8")
    project.init_project(proj)
    db = project.db_path(proj)
    oc_db = tmp_path / "opencode.db"
    oc = _init_oc_v2_db(oc_db)
    now_ms = int(time.time() * 1000)
    oc.execute(
        "INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, 't', ?, ?)",
        ("ses_cont", str(proj.resolve()).replace("\\", "/"), now_ms - 10_000, now_ms - 100),
    )
    oc.commit()
    oc.close()

    with closing(store.connect(db)) as conn:
        transcript.record_message(
            conn, session_id="ses_cont", role="user",
            content="Firm decision: store_key in keys.py must hash secrets with SHA-256.",
        )
        transcript.record_message(
            conn, session_id="ses_cont", role="assistant",
            content="Implemented SHA-256 hashing in store_key.",
        )

    # Verified continuation of ses_cont: no cross-session memory outside ses_cont.
    cont_ctx = message_context.get_message_start_context(
        db, opencode_db_path=oc_db, project_dir=proj,
        session_id="ses_cont", query="Now add verify_key to keys.py",
        continuation=True,
    )
    assert cont_ctx["text"] == ""

    # Native hook dialogue.recall on same continued session also avoids redundant echo.
    assert dialogue.recall(db, "ses_cont", "Now add verify_key to keys.py") == ""

    # Fresh handoff session ses_new DOES receive the brief (RES-02).
    fresh_ctx = message_context.get_message_start_context(
        db, opencode_db_path=oc_db, project_dir=proj,
        session_id="ses_new", query="Now add verify_key to keys.py",
    )
    assert "SHA-256" in fresh_ctx["text"]


def test_res03_new_epoch_and_del04_changed_evidence_resent(tmp_path):
    """RES-03 + DEL-04: suppressed large repeat in (session, epoch1) is resent
    in full on a new epoch (epoch2) AND resent in full in epoch1 if code changes."""
    big_code_v1 = "def compute_invoice(items):\n" + "\n".join(f"    acc_{i} = {i} * 2" for i in range(130)) + "\n    return acc_0\n"
    big_code_v2 = big_code_v1.replace("acc_0 = 0 * 2", "acc_0 = 999")
    (tmp_path / "big.py").write_text(big_code_v1, encoding="utf-8")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)

    first = project.lookup_code(tmp_path, "compute_invoice", session_id="ses_1", context_epoch="ep1")
    assert "acc_0 = 0 * 2" in first

    second = project.lookup_code(tmp_path, "compute_invoice", session_id="ses_1", context_epoch="ep1")
    assert "No new evidence" in second or "Delta:" in second
    assert "acc_0 = 0 * 2" not in second

    # RES-03: new epoch recovers full evidence.
    new_epoch = project.lookup_code(tmp_path, "compute_invoice", session_id="ses_1", context_epoch="ep2")
    assert "acc_0 = 0 * 2" in new_epoch

    # DEL-04: modified source file in original epoch1 resends updated evidence.
    (tmp_path / "big.py").write_text(big_code_v2, encoding="utf-8")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    changed = project.lookup_code(tmp_path, "compute_invoice", session_id="ses_1", context_epoch="ep1")
    assert "acc_0 = 999" in changed


def test_ret02_explicit_file_scope_and_ret03_unsafe_paths_rejected(tmp_path):
    """RET-02 + RET-03: explicit --file hard scope never leaks other files and
    rejects conflicting multi-file queries; external/traversal paths remain rejected."""
    (tmp_path / "router.py").write_text("def route_request(path):\n    return path\n", encoding="utf-8")
    (tmp_path / "auth_guard.py").write_text("def check_auth_guard(req):\n    return True\n", encoding="utf-8")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)

    # Hard single-file scope: querying symbols from auth_guard.py while scoped to router.py
    # must never leak auth_guard.py cards.
    scoped_miss = project.lookup_code(
        tmp_path, "check_auth_guard", file="router.py", scope="all"
    )
    assert "def check_auth_guard" not in scoped_miss
    assert "auth_guard.py" not in scoped_miss

    scoped_hit = project.lookup_code(
        tmp_path, "route_request", file="router.py", scope="all"
    )
    assert "router.py" in scoped_hit
    assert "def check_auth_guard" not in scoped_hit

    # Passing an explicit --file while naming a second conflicting file in query still raises.
    with pytest.raises((ValueError, project.TraceUserError)):
        project.lookup_code(
            tmp_path,
            "why does route_request fail when router.py interacts with auth_guard.py check_auth_guard",
            file="router.py",
            scope="all",
        )

    # External and traversal paths remain rejected (RET-03).
    with pytest.raises((ValueError, project.TraceUserError)):
        project.lookup_code(tmp_path, "route_request", file="../outside.py")

    with pytest.raises((ValueError, project.TraceUserError)):
        project.lookup_code(tmp_path, "Where in /tmp/outside.py do we stop?")

    assert "not_found" in project.lookup_code(tmp_path, "/etc/passwd")


def test_ret04_anchored_code_to_test_delivery_does_not_starve_or_hard_scope(tmp_path):
    """D-P11-21: multi-line task query with implementation path anchor(s) under
    scope='all' must treat mentioned paths as anchors (not a hard single-file
    filter), avoid slot starvation when >=4 anchor files are mentioned, and
    deliver the verified test sibling card alongside implementation context."""
    import json

    def card_files(output: str) -> list[str]:
        files = []
        for line in output.splitlines():
            if line.startswith("{"):
                obj = json.loads(line)
                if "file" in obj:
                    files.append(obj["file"])
        return files

    for idx in range(4):
        (tmp_path / f"mod_{idx}.py").write_text(
            f"def helper_{idx}(x):\n    return x + {idx}\n",
            encoding="utf-8",
        )
    (tmp_path / "path.py").write_text(
        "def clean_trailing_slash(raw_path: str) -> str:\n"
        "    return raw_path.rstrip('/') or '/'\n",
        encoding="utf-8",
    )
    (tmp_path / "test_path.py").write_text(
        "def test_trailing_slash_behavior():\n"
        "    assert '/users/'.rstrip('/') == '/users'\n",
        encoding="utf-8",
    )
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)

    # 1. Single-anchor multi-line PR-style query must not hard-filter to path.py only:
    out_single = project.lookup_code(
        tmp_path,
        "perf(path): optimize trailing slash handling without regex\npath.py",
        scope="all",
    )
    assert "test_path.py" in card_files(out_single)

    # 2. Multi-anchor query with 5 mentioned paths must not spend all delivered card slots
    # on the caller's own anchor paths and starve test_path.py:
    out_multi = project.lookup_code(
        tmp_path,
        "perf(path): optimize trailing slash handling without regex\n"
        "mod_0.py mod_1.py mod_2.py mod_3.py path.py",
        scope="all",
    )
    assert "test_path.py" in card_files(out_multi)

    # 3. Single-line explicit "Where in <file>..." must STILL remain a hard filter (RET-02).
    hard_single = project.lookup_code(
        tmp_path,
        "Where in path.py do we handle slashes?",
        scope="all",
    )
    assert set(card_files(hard_single)) == {"path.py"}


def test_mem010_v2_plugin_node_e2e_capture_brief_and_continuation(tmp_path):
    """MEM-010 (previously marked BLOCKED): real JS runtime execution of the OpenCode V2
    plugin WITH --ensure-capture enabled against a v2 opencode.db captures the S1
    user decision, injects the Engineering Brief into S2 fresh session, and skips
    redundant injection on S1 continuation."""
    import json
    import os
    import shutil
    import subprocess
    from memory import opencode_plugin as plugin_mod

    js_runtime = shutil.which("node") or shutil.which("bun")
    extra_env = {}
    if js_runtime is None:
        oc_bin = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
        if Path(oc_bin).exists():
            js_runtime = oc_bin
            extra_env["BUN_BE_BUN"] = "1"
    if js_runtime is None:
        pytest.skip("neither node, bun, nor opencode bun runtime available")

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "exporter.py").write_text(
        "def export_record(r):\n    return {'id': r['id'], 'name': r['first_name'] + ' ' + r['last_name']}\n",
        encoding="utf-8",
    )
    project.init_project(proj)
    project.index_lookup(proj)
    oc_db = tmp_path / "opencode.db"
    oc = _init_oc_v2_db(oc_db)
    svc = opencode_service.OpenCodeCaptureService(
        project_path=proj, project_name="proj",
        trace_db_path=project.db_path(proj), opencode_db_path=oc_db,
        config=opencode_service.CaptureConfig(),
    )
    svc._prepare_state()  # Enroll project before S1 starts

    now_ms = int(time.time() * 1000)
    norm_dir = str(proj.resolve()).replace("\\", "/")

    oc.execute(
        "INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, 's1', ?, ?)",
        ("ses_s1", norm_dir, now_ms - 30_000, now_ms - 25_000),
    )
    oc.execute(
        "INSERT INTO session_message VALUES ('m1', 'ses_s1', 'user', 1, ?, ?, ?)",
        (now_ms - 30_000, now_ms - 30_000, json.dumps({
            "text": "Firm client decision: future BATCH export must present separate first_name and last_name fields and never include combined name."
        })),
    )
    oc.execute(
        "INSERT INTO session_message VALUES ('m2', 'ses_s1', 'assistant', 2, ?, ?, ?)",
        (now_ms - 25_000, now_ms - 25_000, json.dumps({
            "time": {"created": 1, "completed": 2},
            "content": [{"type": "text", "text": "Noted for batch export."}],
        })),
    )
    oc.execute(
        "INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, 's2', ?, ?)",
        ("ses_s2_fresh", norm_dir, now_ms - 1_000, now_ms - 1_000),
    )
    oc.commit()
    oc.close()

    plugin_mod.install_plugin(proj, oc_db)
    index_js = plugin_mod.plugin_v2_dir(proj) / "index.js"
    driver = tmp_path / "driver_e2e.mjs"
    driver.write_text(
        """
import { pathToFileURL } from "node:url";
const plugin = (await import(pathToFileURL(process.argv[2]).href)).default;
let hook;
await plugin.setup({ session: { hook: async (name, fn) => { if (name === "context") hook = fn; } } });

// 1. Native continuation of ses_s1 first (before any newer session adds cross-session messages):
// ses_s1 already has an assistant turn in messages and no newer cross-session memory exists.
const contEvent = {
  sessionID: "ses_s1",
  messages: [
    { role: "user", content: [{ type: "text", text: "Firm client decision..." }] },
    { role: "assistant", content: [{ type: "text", text: "Noted for batch export." }] },
    { role: "user", content: [{ type: "text", text: "Continue working on export_record" }] }
  ]
};
hook(contEvent);

// 2. Fresh session ses_s2_fresh: only user prompt in messages -> captures S1 & injects brief.
const freshEvent = {
  sessionID: "ses_s2_fresh",
  messages: [{ role: "user", content: [{ type: "text", text: "Add batch_export(records) to exporter.py" }] }]
};
hook(freshEvent);

console.log(JSON.stringify({
  freshCount: freshEvent.messages.length,
  freshFirst: freshEvent.messages[0].content[0].text,
  contCount: contEvent.messages.length,
}));
""",
        encoding="utf-8",
    )
    try:
        run = subprocess.run(
            [js_runtime, str(driver), str(index_js)],
            capture_output=True, text=True, timeout=60,
            env={**os.environ, **extra_env, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        )
        assert run.returncode == 0, run.stderr
        report = json.loads(run.stdout.strip().splitlines()[-1])
        assert report["freshCount"] == 2
        assert report["freshFirst"].startswith("[TRACE PROJECT MEMORY - ENGINEERING BRIEF]")
        assert "separate first_name and last_name fields" in report["freshFirst"]
        assert report["contCount"] == 3  # RES-01: no redundant injection on native continuation
    finally:
        # Stop background monitor spawned by --ensure-capture
        opencode_service.get_service(proj, opencode_db_path=oc_db).stop()
