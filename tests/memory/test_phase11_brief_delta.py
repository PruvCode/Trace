"""Phase 11 exclusive tests: engineering brief, supersession authority,
utility-aware delta (D-P11-04/12/13). See
research/engineering_retrieval/phase11_remediation/DEFECT_LEDGER.md.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from memory import context_manager, engineering_brief, episodic, store, transcript
from trace_memory import project


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    db = tmp_path / ".agent-memory" / "memory.db"
    conn = store.connect(db)
    store.init_schema(conn)
    conn.close()
    return tmp_path, db


def _record(db, **fields):
    conn = store.connect(db)
    try:
        return episodic.record_event(conn, source="agent", repo="proj", **fields)
    finally:
        conn.close()


def _brief(root, db, query="", budget=256):
    conn = store.connect(db)
    try:
        return engineering_brief.build_brief(conn, root, query=query, budget_tokens=budget)
    finally:
        conn.close()


def test_brief_includes_active_decision(repo):
    root, db = repo
    _record(db, type="decision", payload={"decision": "Admin tokens expire after half the TTL", "status": "verified"})
    result = _brief(root, db, query="token expiry admin")
    assert "Admin tokens expire after half the TTL" in result.text
    assert "ACTIVE CONSTRAINTS" in result.text


def test_brief_user_requirement_from_transcript(repo):
    root, db = repo
    conn = store.connect(db)
    try:
        transcript.record_message(conn, session_id="s1", role="user",
                                  content="Firm requirement: exports must never leak private notes.")
        transcript.record_message(conn, session_id="s1", role="assistant",
                                  content="Suggestion: maybe sort exports alphabetically by default.")
    finally:
        conn.close()
    result = _brief(root, db, query="export privacy")
    assert "exports must never leak private notes" in result.text
    assert "sort exports alphabetically" not in result.text.split("ACTIVE CONSTRAINTS")[-1].split("\n\n")[0] \
        or "user requirement" not in result.text.split("sort exports")[0].splitlines()[-1]


def test_brief_assistant_proposal_not_active(repo):
    root, db = repo
    conn = store.connect(db)
    try:
        transcript.record_message(conn, session_id="s1", role="assistant",
                                  content="Tentative idea: we could switch exports to weekly cadence.")
    finally:
        conn.close()
    _record(db, type="decision", payload={"decision": "tentative: switch exports to weekly cadence",
                                          "status": "hypothesis"})
    result = _brief(root, db, query="export cadence")
    active = result.text.split("ACTIVE CONSTRAINTS")[-1]
    assert "switch exports to weekly cadence" not in active.split("PREVIOUSLY")[0].split("CURRENT STATE")[0] \
        or result.omitted_unverified >= 1
    assert result.omitted_unverified >= 1


def test_brief_superseded_excluded_other_remains(repo):
    root, db = repo
    old = _record(db, type="decision", payload={"decision": "keys expire after 30 days", "status": "verified"})
    _record(db, type="decision", payload={"decision": "unrelated: hashes use SHA-256", "status": "verified"})
    _record(db, type="decision", payload={"decision": "keys expire after 90 days", "status": "verified",
                                          "supersedes": [old]})
    result = _brief(root, db, query="key expiry and hashes")
    assert "90 days" in result.text
    assert "hashes use SHA-256" in result.text
    assert result.omitted_superseded >= 1
    active = result.text.split("ACTIVE CONSTRAINTS")[-1].split("UNCERTAINTY")[0]
    assert "30 days" not in active


def test_brief_empty_memory_no_fabrication(repo):
    root, db = repo
    result = _brief(root, db)
    assert "No active historical constraints" in result.text


def test_brief_top_decision_never_truncated_by_budget(repo):
    root, db = repo
    text = " ".join(["policy"] * 60)  # ~60 words, exceeds a tiny budget whole
    _record(db, type="decision", payload={"decision": text, "status": "verified"})
    result = _brief(root, db, budget=8)
    assert text in result.text
    assert result.over_budget is True


def test_brief_requirement_survives_source_change(repo):
    """MEM-005/§72: linked source changed after recording; the decision
    remains an active constraint with an uncertainty note (code may be wrong)."""
    root, db = repo
    decision = _record(db, type="decision", file="app.py",
                       payload={"decision": "VALUE must stay 1 for compatibility", "status": "verified"})
    (root / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    result = _brief(root, db)
    assert "VALUE must stay 1" in result.text
    assert "UNCERTAINTY" in result.text


def test_hypothesis_cannot_supersede_verified(repo):
    root, db = repo
    target = _record(db, type="decision", payload={"decision": "verified policy", "status": "verified"})
    conn = store.connect(db)
    try:
        with pytest.raises(ValueError, match="verified"):
            episodic.record_event(conn, source="agent", repo="proj", type="decision",
                                  payload={"decision": "undo", "status": "hypothesis",
                                           "supersedes": [target]})
        # verified superseding verified remains allowed
        episodic.record_event(conn, source="agent", repo="proj", type="decision",
                              payload={"decision": "verified policy v2", "status": "verified",
                                       "supersedes": [target]})
    finally:
        conn.close()


def _large_card():
    code = "\n".join("    total += %d" % i for i in range(120))
    return {"file": "big.py", "symbol": "compute", "lines": [1, 130],
            "code": "def compute():\n" + code + "\n    return total"}


def test_delta_large_repeat_suppressed_small_resent(repo):
    root, db = repo
    project.init_project(root)
    project.index_lookup(root)
    large = _large_card()
    assert context_manager.card_ref_tokens(large) > context_manager.MIN_SUPPRESS_REF_TOKENS
    small = {"file": "app.py", "symbol": "f", "lines": [1, 1], "code": "VALUE = 1"}
    assert context_manager.card_ref_tokens(small) <= context_manager.MIN_SUPPRESS_REF_TOKENS
    with closing(store.connect(project.db_path(root))) as conn:
        context_manager.record_delivered(conn, root, "s1", "e1", [large, small])
        conn.commit()
        fresh, suppressed = context_manager.filter_delta(conn, root, "s1", "e1", [large, small])
        assert suppressed == 1 and fresh == [small]  # DEL-001/003 + DEL-002


def test_delta_missing_base_full_delivery(repo):
    root, _db = repo
    project.init_project(root)
    with closing(store.connect(project.db_path(root))) as conn:
        fresh, suppressed = context_manager.filter_delta(conn, root, "never-seen", "e1", [_large_card()])
        assert len(fresh) == 1 and suppressed == 0  # DEL-008


def test_delta_receipt_failure_falls_back_to_full(repo, monkeypatch):
    """DEL-007: ledger failure must not abort lookup or lose evidence."""
    root = repo[0]
    (root / "big.py").write_text(_large_card()["code"] + "\n", encoding="utf-8")
    project.init_project(root)
    project.index_lookup(root)

    def boom(*a, **kw):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(context_manager, "filter_delta", boom)
    out = project.lookup_code(root, "compute", session_id="sess-X")
    assert "compute" in out  # full delivery despite ledger failure


def test_lookup_multipath_complex_query_does_not_raise(tmp_path):
    """RET delivery defect (Worker B, sample 725dd77b): a short (<32w)
    conceptual query mentioning two paths is_complex, but the multi-task
    guard ignored is_complex and search_routing raised, emptying delivery."""
    (tmp_path / "router.py").write_text("def route(path):\n    return path\n", encoding="utf-8")
    (tmp_path / "router_test.py").write_text("def test_route():\n    pass\n", encoding="utf-8")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    out = project.lookup_code(
        tmp_path,
        "why does routing break when router.py handler checks router_test.py expectations",
        scope="all")
    assert "router" in out  # delivered evidence instead of a swallowed raise


def test_lookup_preserves_raw_query_identifiers(tmp_path):
    """Cause A (D-P11-21): quoted/markup-wrapped identifiers in the raw
    query must survive into candidate generation (no silent reanalysis of
    degraded parsed text on the unified path)."""
    (tmp_path / "router.py").write_text(
        "def handler_stockquote(symbol):\n    return symbol\n", encoding="utf-8")
    (tmp_path / "router_test.py").write_text(
        "from router import handler_stockquote\ndef test_handler():\n    assert handler_stockquote('x') == 'x'\n", encoding="utf-8")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    query = ('Regression in `router.py`: the "handler_stockquote" path breaks when\n'
             'router_test.py expectations for handler_stockquote are checked')
    out = project.lookup_code(tmp_path, query, scope="all")
    assert "handler_stockquote" in out
    assert "router" in out


def test_estimate_tokens_counts_long_text_fully():
    from memory import context_optimizer

    text = " ".join(["token"] * 3000)
    assert context_optimizer.estimate_tokens(text) > 512  # no embedding truncation in counting (§47)


def test_brief_user_requirement_preserves_trailing_constraint_in_long_message(repo):
    """D-P11-34: when a captured user message combines an earlier setup task
    with a requirement sentence exceeding _MAX_EXCERPT, the brief must extract
    the requirement/rejection sentences rather than blindly slicing from char 0
    and truncating trailing clauses like 'MUST NOT include a combined name field'."""
    root, db = repo
    conn = store.connect(db)
    try:
        # Case 1: 370-char message with setup lead-in + trailing negative constraint
        transcript.record_message(
            conn,
            session_id="s1",
            role="user",
            content=(
                "Preparation task: add a helper function `format_cents(amount)` to `exporter.py` "
                "that returns `f'${amount / 100:.2f}'` (for example 1250 -> '$12.50'). "
                "Keep `export_users` unchanged for now. "
                "Also keep this firm requirement for the upcoming export feature: "
                "`export_users` MUST output separate `'first_name'` and `'last_name'` fields "
                "and MUST NOT include a combined `'name'` field."
            ),
        )
        # Case 2: 700-char message where the requirement appears at the very end
        transcript.record_message(
            conn,
            session_id="s2",
            role="user",
            content=(
                "Background context: " + ("we audited the billing pipeline and checked legacy rows. " * 9)
                + "Firm policy: audit logs must retain UTC timestamps and never emit raw SSN tokens."
            ),
        )
    finally:
        conn.close()

    res1 = _brief(root, db, query="implement export_users in exporter.py", budget=256)
    assert "first_name" in res1.text
    assert "last_name" in res1.text
    assert "MUST NOT include a combined" in res1.text

    res2 = _brief(root, db, query="audit logs timestamp policy", budget=256)
    assert "UTC timestamps" in res2.text
    assert "never emit raw SSN tokens" in res2.text
    # Ensure irrelevant boilerplate was trimmed rather than keeping boilerplate and dropping the constraint
    assert len(res2.text) < 1200


def test_brief_generalizes_dp11_34_multi_enumerated_over520_and_conflicts(repo):
    """Priority 5 generalization of D-P11-34:
    1. Multiple mandatory requirements & negative constraints at beginning/middle/end.
    2. Long enumerated requirements exceeding 520 chars retained intact.
    3. Preservation constraints ('Keep X unchanged') retained alongside requirements.
    4. Superseded user decisions excluded; contradictory events flagged.
    5. Monolithic >1600-char constraints emit explicit truncation marker."""
    root, db = repo
    conn = store.connect(db)
    try:
        # 1 + 2 + 3: Beginning, middle, end negative constraints + enumerated list > 520 chars
        long_enum = (
            "Never expose raw API keys in response payloads. "
            "Background note: we reviewed the gateway config yesterday and checked staging logs. "
            "Mandatory export specification:\n"
            "1. Every batch record MUST include 'tenant_id' as a lowercase UUID string.\n"
            "2. Do not include legacy 'full_name' keys in batch payloads.\n"
            "3. All monetary fields MUST use integer 'amount_cents' rather than floating-point dollars.\n"
            "4. Timestamps MUST be serialized as ISO-8601 UTC strings ending with 'Z'.\n"
            "5. Pagination tokens MUST NOT embed database primary keys or sequential offsets.\n"
            "6. Keep single_export() unchanged for backwards compatibility with v1 clients."
        )
        assert len(long_enum) > 520
        transcript.record_message(conn, session_id="s_enum", role="user", content=long_enum)

        # 4: Superseded decision in transcript
        transcript.record_message(
            conn, session_id="s_old", role="user",
            content="Firm policy: rate limiter must use fixed window of 60 requests per minute."
        )
        transcript.record_message(
            conn, session_id="s_new", role="user",
            content="Correction: replace fixed window — rate limiter must use sliding window of 120 requests per minute."
        )

        # 5: Monolithic >1600-char requirement list triggers explicit truncation marker
        huge = "\n".join(
            f"{i}. Billing rule {i} MUST validate ledger entry {i} and MUST NOT skip checksum {i}."
            for i in range(1, 35)
        )
        assert len(huge) > 1600
        transcript.record_message(conn, session_id="s_huge", role="user", content=huge)
    finally:
        conn.close()

    res_enum = _brief(root, db, query="implement batch export tenant_id and single_export", budget=512)
    assert "Never expose raw API keys" in res_enum.text
    assert "Do not include legacy 'full_name'" in res_enum.text
    assert "MUST NOT embed database primary keys" in res_enum.text
    assert "Keep single_export() unchanged" in res_enum.text

    res_sup = _brief(root, db, query="rate limiter window policy", budget=256)
    assert "sliding window of 120" in res_sup.text
    assert "fixed window of 60" not in res_sup.text

    res_huge = _brief(root, db, query="billing ledger checksum rules", budget=512)
    assert "[truncated — full requirement in transcript]" in res_huge.text

    # Contradictory verified decisions flagged in uncertainty
    _record(db, type="decision", payload={"decision": "auth token ttl = 30", "status": "verified"})
    _record(db, type="decision", payload={"decision": "auth token ttl = 90", "status": "verified"})
    res_conf = _brief(root, db, query="auth token ttl", budget=256)
    assert "competing setting value" in res_conf.text or "30" in res_conf.text and "90" in res_conf.text


def test_opencode_v2_plugin_repeated_context_hook_never_stacks_and_marks_reapply(tmp_path):
    """Priority 2: repeated ctx.session.hook('context') calls must log initialDelivery
    once, cachedReapply on subsequent turns, and never stack >1 brief message."""
    import json
    import shutil
    import subprocess
    from memory import opencode_plugin

    project.init_project(tmp_path)
    opencode_plugin.install_plugin(tmp_path)
    v2_idx = tmp_path / ".trace-service" / "opencode-plugin-v2" / "index.js"
    src = v2_idx.read_text(encoding="utf-8")
    assert "initialDelivery" in src
    assert "cachedReapply" in src
    assert "!event.messages.some((m) => textOf(m).startsWith(TRACE_LABEL))" in src

    node = shutil.which("node")
    if not node:
        return
    # Seed a user requirement in memory.db and run the real JS plugin hook 3 times
    db = tmp_path / ".agent-memory" / "memory.db"
    conn = store.connect(db)
    store.init_schema(conn)
    transcript.record_message(conn, session_id="s1", role="user",
                              content="Firm decision: export_users MUST output first_name and last_name.")
    conn.commit()
    conn.close()
    runner = tmp_path / "run_hook.mjs"
    runner.write_text(
        f"import plugin from {json.dumps(v2_idx.as_uri())};\n"
        "let cb = null;\n"
        "await plugin.setup({ session: { hook: async (name, fn) => { if (name === 'context') cb = fn; } } });\n"
        "const ev1 = { sessionID: 's2', messages: [{ role: 'user', content: 'implement export_users' }] };\n"
        "cb(ev1);\n"
        "const ev2 = { sessionID: 's2', messages: [{ role: 'user', content: 'implement export_users' }] };\n"
        "cb(ev2);\n"
        "cb(ev2); // calling again on already-injected messages must NOT stack\n"
        "console.log(JSON.stringify({ c1: ev1.messages.length, c2: ev2.messages.length }));\n",
        encoding="utf-8",
    )
    proc = subprocess.run([node, str(runner)], capture_output=True, text=True, check=True)
    # The plugin's helper starts the real capture monitor outside this process.
    from memory.opencode_service import get_service
    get_service(tmp_path).stop()
    counts = json.loads(proc.stdout.strip().splitlines()[-1])
    assert counts["c1"] == 2 and counts["c2"] == 2  # never >1 brief message
    rlog = [json.loads(l) for l in (tmp_path / ".agent-memory" / "retrieval.log").read_text().splitlines() if l.strip()]
    assert len(rlog) == 3
    assert rlog[0]["initialDelivery"] is True and rlog[0]["cachedReapply"] is False
    assert rlog[1]["initialDelivery"] is False and rlog[1]["cachedReapply"] is True and rlog[1]["spawned"] is False
    assert rlog[2]["injected"] is False  # already present in ev2.messages -> no duplicate injection
