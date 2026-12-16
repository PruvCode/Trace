"""Hierarchical engineering retrieval: query intelligence, file/span index,
unified candidates, graph expansion, confidence, and context budgets."""

from contextlib import closing
import json

import pytest

from memory import (
    engineering_graph,
    file_index,
    lookup,
    query_intelligence,
    retrieval_confidence,
    semantic,
    stacktrace,
    store,
)
from trace_memory import project


def cards(text):
    assert len(text) <= lookup.MAX_CHARS
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


# ---------------------------------------------------------------- stack traces

def test_stacktrace_python_java_js_go_rust():
    py = stacktrace.parse(
        'Traceback (most recent call last):\n'
        '  File "/home/dev/app/auth/service.py", line 42, in validate_token\n'
        '    validate()\n'
        'ValueError: session token expired'
    )
    assert py.has_frames and py.frames[0].function == "validate_token"
    assert py.frames[0].line == 42 and py.error_messages
    assert "validate_token" in stacktrace.frame_functions(py.frames)

    java = stacktrace.parse(
        "java.lang.IllegalStateException: bad state\n"
        "\tat com.example.auth.TokenService.validate(TokenService.java:17)\n"
        "\tat com.example.Main.main(Main.java:3)"
    )
    assert [f.function for f in java.frames] == ["validate", "main"]
    assert java.frames[0].module == "com.example.auth.TokenService"

    js = stacktrace.parse("Error: boom\n    at validateToken (/home/dev/src/auth/service.ts:10:5)\n")
    assert js.frames[0].function == "validateToken" and js.frames[0].line == 10

    go = stacktrace.parse("panic: runtime error\n\ngoroutine 1 [running]:\n"
                          "example.com/auth.ValidateToken(...)\n\t/home/dev/auth/token.go:9 +0x1\n")
    assert go.frames and go.frames[0].raw_file.endswith("token.go")

    rust = stacktrace.parse("thread 'main' panicked at src/auth/token.rs:12:5:\nbad token")
    assert rust.frames and rust.frames[0].line == 12


def test_stacktrace_resolution_is_safe_and_unambiguous():
    frames = stacktrace.parse(
        '  File "/home/dev/app/auth/service.py", line 1, in f\n'
        '  File "/elsewhere/auth/service.py", line 2, in g\n'
        '  File "../../etc/passwd.py", line 3, in h\n'
    ).frames
    # Frame 1 is ambiguous between two inventory suffixes; frame 3 escapes.
    resolved = stacktrace.resolve_frames(frames, ["auth/service.py", "app/auth/service.py"])
    assert resolved == ("auth/service.py",)  # only the uniquely-matching frame 2
    assert stacktrace.resolve_frames(frames[:1], ["auth/service.py", "app/auth/service.py"]) == ()
    assert stacktrace.resolve_frames(frames[:1], ["auth/service.py"]) == ("auth/service.py",)


# ------------------------------------------------------------- query intelligence

def test_query_intelligence_scopes_intents_and_segments():
    long_tail = " ".join(["filler"] * 300) + " validate_session_token zzqx_tail_marker"
    eng = query_intelligence.analyze(
        f"Find tests for the session failure in auth/service.py and routes.py. {long_tail}",
        explicit_file="src/only.py",
    )
    assert eng.explicit_scope == "src/only.py"
    assert "auth/service.py" in eng.anchor_paths and "routes.py" in eng.anchor_paths
    assert eng.intent in ("test_discovery", "mixed", "failure_localization")
    assert eng.is_complex
    joined = " ".join(eng.semantic_segments)
    assert "zzqx_tail_marker" in joined  # tail survives segmentation
    assert len(eng.semantic_segments) <= 8
    assert all(len(s.split()) <= 120 for s in eng.semantic_segments)

    failure = query_intelligence.analyze(
        "Traceback (most recent call last):\n  File \"a/b.py\", line 3, in boom\nValueError: broken"
    )
    assert failure.intent == "failure_localization" and failure.stack_frames
    assert failure.error_messages


def test_query_intelligence_extract_paths_never_raises_on_hostile_text():
    eng = query_intelligence.analyze("look at /etc/passwd and ../../secret.py and C:\\win\\x.py plus ok/file.py")
    assert eng.anchor_paths == ("ok/file.py",)


# ------------------------------------------------------------------- confidence

def test_confidence_assessment_and_abstention():
    supported = retrieval_confidence.assess([
        {"channels": {"exact", "lexical_def"}, "score": 0.3, "semantic_max": 0.6},
        {"channels": {"lexical_def"}, "score": 0.1, "semantic_max": 0.3},
    ])
    assert supported["status"] == "SUPPORTED"
    weak = [{"channels": {"semantic"}, "score": 0.01, "semantic_max": 0.3}]
    conf = retrieval_confidence.assess(weak)
    assert conf["status"] == "AMBIGUOUS"
    assert retrieval_confidence.should_abstain(weak, conf)
    assert retrieval_confidence.assess([])["status"] == "INSUFFICIENT_EVIDENCE"
    partial = [{"channels": {"semantic"}, "score": 0.02, "semantic_max": 0.8}]
    assert retrieval_confidence.assess(partial)["status"] == "PARTIALLY_SUPPORTED"
    assert not retrieval_confidence.should_abstain(partial, retrieval_confidence.assess(partial))
    # Calibrated rule: weak semantic + diffuse margin + no anchor abstains;
    # an exact/stack anchor or a clear margin never does; lexical-only
    # candidates (no semantic channel) never abstain via the semantic rule.
    diffuse = [
        {"channels": {"semantic", "lexical_def"}, "score": 0.10, "semantic_max": 0.40},
        {"channels": {"lexical_def"}, "score": 0.09, "semantic_max": 0.0},
    ]
    assert retrieval_confidence.should_abstain(diffuse, retrieval_confidence.assess(diffuse))
    anchored = [dict(diffuse[0], channels={"semantic", "exact"}), diffuse[1]]
    assert not retrieval_confidence.should_abstain(anchored, retrieval_confidence.assess(anchored))
    clear = [dict(diffuse[0], score=0.30), diffuse[1]]
    assert not retrieval_confidence.should_abstain(clear, retrieval_confidence.assess(clear))
    lexical_only = [dict(diffuse[0], channels={"lexical_def", "lexical_file"}, semantic_max=0.0), diffuse[1]]
    assert not retrieval_confidence.should_abstain(lexical_only, retrieval_confidence.assess(lexical_only))


# ---------------------------------------------------------------------- fixture

@pytest.fixture
def repo(tmp_path):
    files = {
        "auth_service.py": (
            "def validate_session_token(token):\n"
            "    return token.startswith('sess_')\n\n"
            "def refresh_session(token):\n"
            "    return validate_session_token(token)\n"
        ),
        "routes.py": (
            "from auth_service import refresh_session\n"
            "def handle_refresh(request):\n"
            "    return refresh_session(request)\n"
        ),
        "session_config.toml": "[session]\nttl_seconds = 1800\nsliding_expiry = true\npreview = 'quokka'\n",
        "bootstrap.py": "quokka_marker = seed_quokka()\nprint(quokka_marker)\n",
        "test_auth_service.py": (
            "from auth_service import validate_session_token\n"
            "def test_validate_session_token_rejects_expired():\n"
            "    assert validate_session_token('sess_old')\n"
        ),
        "decoy.py": (
            "def validate_coupon_token(token):\n"
            "    return token.startswith('coupon_')\n"
        ),
        ".env": "QUOKKA_SECRET=should-never-be-indexed\n",
    }
    for name, content in files.items():
        (tmp_path / name).write_text(content)
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


STACK_QUERY = (
    "Our session refresh broke after the expiry change. "
    "Traceback (most recent call last):\n"
    '  File "/home/dev/app/auth_service.py", line 2, in validate_session_token\n'
    "ValueError: session token has expired\n"
    "Also check routes.py and the tests, and session_config.toml for the ttl setting."
)


def test_file_and_span_index_cover_files_without_definitions(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        cov = file_index.coverage(conn)
        assert cov["complete"] and cov["file_documents"] >= 4
        hits = file_index.search(conn, "quokka", "code")
        paths = {hit["path"] for hit in hits}
        assert "session_config.toml" in paths  # config file, no definitions
        assert "bootstrap.py" in paths        # top-level script, no definitions


def test_ranked_candidates_unify_channels_and_stay_file_diverse(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, confidence = lookup.ranked_file_candidates(conn, repo, STACK_QUERY, scope="all")
    paths = [row["path"] for row in rows]
    assert paths[0] == "auth_service.py"
    assert len(paths) == len(set(paths))  # one candidate per file
    assert {"auth_service.py", "routes.py", "test_auth_service.py", "session_config.toml"} <= set(paths)
    assert confidence["status"] in ("SUPPORTED", "PARTIALLY_SUPPORTED")
    top = rows[0]
    assert {"exact", "stack"} & set(top["channels"])
    assert top["reasons"] and top["evidence_refs"]


def test_lookup_stack_query_delivers_auth_and_evidence_line(repo):
    out = project.lookup_code(repo, STACK_QUERY, scope="all")
    assert "Evidence:" in out
    files = {card.get("file") for card in cards(out)}
    assert "auth_service.py" in files


def test_multiple_contextual_paths_do_not_raise_or_hard_scope(repo):
    out = project.lookup_code(repo, STACK_QUERY, scope="all")
    assert cards(out)[0]["file"] == "auth_service.py"
    # Explicit --file remains a hard scope (query without other relative paths).
    bare = "validate_session_token expired session handling in the refresh flow functions"
    scoped = cards(project.lookup_code(repo, bare, scope="all", file="decoy.py"))
    assert {card.get("file") for card in scoped} <= {"decoy.py", None}


def test_test_discovery_enters_pool_from_code_scope(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, _ = lookup.ranked_file_candidates(
            conn, repo, "Find the tests for validate_session_token session expiry handling", scope="code")
    assert "test_auth_service.py" in {row["path"] for row in rows}


def test_naming_sibling_test_discovery_without_import_edge(tmp_path):
    (tmp_path / "feature.py").write_text("def compute_feature(value):\n    return value * 2\n")
    (tmp_path / "test_feature.py").write_text("def test_something_else_entirely():\n    assert True\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        conn.execute("BEGIN")
        rows, _ = lookup.ranked_file_candidates(
            conn, tmp_path, "Find the tests for compute_feature please", scope="all")
    assert "test_feature.py" in {row["path"] for row in rows}


def test_long_quoted_prose_query_does_not_raise(repo):
    # Problem statements containing quoted phrases and AND/OR words classify
    # as "literal"; over 512 chars they must degrade gracefully, not error.
    prose = ('The session handling is described as "validate the token AND check expiry" '
             + "when the refresh flow breaks under load conditions reported by the operations team. " * 8)
    out = project.lookup_code(repo, prose, scope="all")
    assert "auth_service.py" in out


def test_exact_lookup_unchanged(repo):
    found = cards(project.lookup_code(repo, "validate_session_token"))
    assert found[0]["symbol"] == "validate_session_token" and found[0]["file"] == "auth_service.py"
    assert found[0]["code"].startswith("def validate_session_token")


def test_graph_expansion_two_hops_with_provenance(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        seeds = [r[0] for r in conn.execute("SELECT id FROM graph_nodes WHERE name='validate_session_token'")]
        expanded = engineering_graph.expand(conn, seeds, "all", max_hops=2)
    by_path = {row["path"]: row for row in expanded}
    assert "routes.py" in by_path  # caller of refresh_session, a callee-caller chain
    assert by_path["routes.py"]["depth"] >= 1
    assert by_path["routes.py"]["via"]  # explainable path retained
    assert by_path["routes.py"]["edge_confidence"] in ("resolved", "explicit", "unresolved")


def test_edit_task_discovers_tests_and_two_hop_related(repo):
    out = cards(project.lookup_code(
        repo, edit_task="Fix validate_session_token and find the tests that cover expired sessions"))
    files = {card.get("file") for card in out}
    assert "test_auth_service.py" in files or "auth_service.py" in files
    with closing(store.connect(project.db_path(repo))) as conn:
        rows, _ = lookup.ranked_file_candidates(
            conn, repo, "", edit_task="change validate_session_token expiry behaviour", scope="all")
    assert {"auth_service.py", "routes.py"} <= {row["path"] for row in rows}


def test_incremental_and_stale_index_behaviour(repo):
    assert cards(project.lookup_code(repo, "validate_session_token"))[0]["symbol"] == "validate_session_token"
    (repo / "auth_service.py").write_text("def replaced_validator(token):\n    return False\n")
    proj = project.ensure_structural_memory(repo)
    assert proj
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, _ = lookup.ranked_file_candidates(
            conn, repo, "validate_session_token expired session token " * 8, scope="all")
    assert "validate_session_token" not in {row["symbol"] for row in rows}
    project.index_lookup(repo)
    assert cards(project.lookup_code(repo, "replaced_validator"))[0]["symbol"] == "replaced_validator"


def test_secret_files_are_never_candidates(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, _ = lookup.ranked_file_candidates(
            conn, repo, "QUOKKA_SECRET should-never-be-indexed quokka " * 6, scope="all")
    assert ".env" not in {row["path"] for row in rows}


@pytest.fixture
def fake_encoder(monkeypatch):
    np = pytest.importorskip("numpy")

    class Encoder:
        queries = []

        def encode(self, texts):
            rows = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for index, text in enumerate(texts):
                rows[index, int("copper" in text.casefold())] = 1
            self.queries.extend(texts)
            return rows

    encoder = Encoder()
    encoder.np = np
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/unused")
    monkeypatch.delenv("TRACE_CODE_MODEL_DIR", raising=False)
    monkeypatch.setattr(semantic, "_model", lambda kind: encoder)
    return encoder


def test_segmented_semantic_preserves_tail_of_long_query(tmp_path, fake_encoder):
    (tmp_path / "gauge.py").write_text("def measure_copper_wire():\n    return 'copper'\n")
    (tmp_path / "other.py").write_text("def measure_iron_wire():\n    return 'iron'\n")
    project.init_project(tmp_path)
    project.index_semantics(tmp_path)
    filler = " ".join(["describe the routine for measuring metal cables in the laboratory"] * 30)
    query = f"{filler} specifically measure_copper_wire handles the copper wire measurement"
    out = project.lookup_code(tmp_path, query, mode="semantic")
    assert "semantic" in out
    assert cards(out)[0]["symbol"] == "measure_copper_wire"
    # The encoder saw bounded segments, not one giant truncated string.
    long_queries = [q for q in fake_encoder.queries if "copper" in q.casefold()]
    assert long_queries and all(len(q) < len(query) for q in long_queries)


def test_context_optimizer_dedupes_and_obeys_budget(monkeypatch):
    from memory import context_optimizer

    dup = {"file": "a.py", "symbol": "f", "lines": [1, 3], "code": "x" * 400}
    cards_in = [dup, dict(dup), {"file": "b.py", "symbol": "g", "lines": [1, 2], "code": "y" * 400}]
    out = context_optimizer.optimize_cards(cards_in, max_chars=300)
    assert len(out) == 2
    total = sum(len(json.dumps(c, separators=(",", ":"))) for c in out)
    assert total <= 300
    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR", raising=False)
    assert context_optimizer.estimate_tokens("abcd" * 10) == 10


@pytest.mark.parametrize("description", [
    "Split a partly typed shell command while preserving quoted arguments",
    "Remove a header when a caller explicitly supplies an undefined value",
    "Extract the hostname from the host header",
    "Is a column belonging to an index affected by this update?",
    "Extract audio from an MP4 file",
    "Split a URL into a host and a port",
])
def test_data_operations_use_function_discovery(description):
    assert not query_intelligence.analyze(description).is_complex


@pytest.mark.parametrize(("query", "intent"), [
    ("Extract an authentication helper from the login method", "refactoring"),
    ("Split the parser module into two files", "refactoring"),
    ("Extract parse_time from parser.py", "refactoring"),
    ("What callers are affected if I remove parse_user?", "change_impact"),
    ("Which modules are affected by this update?", "change_impact"),
])
def test_engineering_operations_still_use_graph(query, intent):
    assert query_intelligence.analyze(query).intent == intent


def test_file_index_reuses_only_verified_sources(tmp_path, monkeypatch):
    source = tmp_path / "rates.py"
    source.write_text("def rate():\n    return 'marmot'\n")
    other = tmp_path / "unchanged.py"
    other.write_text("def stable():\n    return 'juniper'\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        original = file_index.coverage(conn)
        assert original["span_documents"] == 2
        incremental = "contentless_delete=1" in conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='file_lookup_fts'").fetchone()[0]
        if incremental:
            with monkeypatch.context() as patch:
                patch.setattr(file_index.redact, "redact_text", lambda text: pytest.fail("unchanged file"))
                before = conn.total_changes
                file_index.publish(conn, tmp_path)
                assert conn.total_changes == before
        source.write_text("def rate():\n    return 'gopher'\nDB_PASSWORD='raincloud123456'\n")
        # Structural inventory still points at the old bytes, so neither copy is eligible.
        file_index.publish(conn, tmp_path)
        assert not file_index.search(conn, "marmot")
        assert not file_index.search(conn, "gopher")
        assert file_index.search(conn, "juniper")
        project.index_lookup(tmp_path)
        assert file_index.search(conn, "gopher")
        assert not file_index.search(conn, "raincloud123456")
        assert file_index.coverage(conn) == original
        source.unlink()
        project.index_lookup(tmp_path)
        assert not file_index.search(conn, "gopher")
        assert file_index.search(conn, "juniper")


def test_incremental_span_limit_and_legacy_metadata(repo, monkeypatch):
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("DROP TABLE file_lookup_documents")
        conn.execute("CREATE TABLE file_lookup_documents(id INTEGER PRIMARY KEY, digest TEXT)")
        monkeypatch.setattr(file_index, "MAX_SPAN_DOCUMENTS", 1)
        assert file_index.publish(conn, repo)["span_documents"] == 1
        monkeypatch.setattr(file_index, "MAX_SPAN_DOCUMENTS", 3)
        assert file_index.publish(conn, repo)["span_documents"] == 3
        monkeypatch.setattr(file_index, "MAX_SPAN_DOCUMENTS", 2)
        file_index.publish(conn, repo)
        assert file_index.coverage(conn)["span_documents"] == 2
        assert conn.execute("SELECT count(DISTINCT path) FROM file_lookup_documents WHERE kind='span'").fetchone()[0] == 2


def test_coderank_batches_share_inputs_and_restore_document_order():
    from tokenizers import Tokenizer, models, pre_tokenizers

    model = semantic.LocalModel.__new__(semantic.LocalModel)
    model.tokenizer = Tokenizer(models.WordLevel({"?": 0, "a": 1, "b": 2}, unk_token="?"))
    model.tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    model.tokenizer.enable_truncation(max_length=3)
    model.tokenizer.enable_padding()
    batches = []

    def encode(tokens):
        batches.append([t.ids for t in tokens])
        return [sum(t.ids) for t in tokens]

    model._encode_tokens = encode
    assert list(model.encode_code(["a b a b", "b", "a b a", "a b", "b"])) == [4, 2, 4, 3, 2]
    assert batches == [[[2, 0, 0], [1, 2, 0], [1, 2, 1]]]
