import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from memory import episodic, lookup, search_fallback, semantic, store, task_library, transcript
from trace_memory import cli, project


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "lib.ts").write_text(
        "export function abortJob() { return 'closed'; }\n"
        "export function execute() { return abortJob(); }\n"
        "export function other() { return 42; }\n",
        encoding="utf-8",
    )
    (tmp_path / "app.ts").write_text(
        "import {execute as run} from './lib.js';\n"
        "export function main() { return run(); }\n"
        "export function testShadow(run: () => void) { run(); }\n"
        "export function other() { return 7; }\n",
        encoding="utf-8",
    )
    project.init_project(tmp_path)
    return tmp_path


def cards(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def record(conn, summary, **kwargs):
    return episodic.record_event(
        conn,
        type="decision",
        source="agent",
        repo="fixture",
        payload={"message": summary, **kwargs.pop("payload", {})},
        **kwargs,
    )


def test_focus_joins_bounded_code_resolved_bindings_and_active_decisions(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        retired = record(conn, "Old policy.", file="lib.ts", symbol="execute")
        active = record(conn, "Current policy.", file="lib.ts", symbol="execute", payload={"supersedes": [retired]})
        hidden = record(conn, "Other task.", file="lib.ts", symbol="execute")
        task_library.link_event(conn, task_library.create_task(conn, "Other task")["id"], hidden)
        conn.commit()
    result = project.lookup_code(repo, symbols=["execute", "lib.ts::abortJob"])
    execute, abort = cards(result)
    assert execute["code"] == "export function execute() { return abortJob(); }"
    assert execute["callers"] == [["main", "app.ts", 2]]
    assert execute["callees"] == [["abortJob", "lib.ts", 1, 2]]
    assert execute["decisions"] == [active]
    assert execute["decision_text"] == ["Current policy."]
    assert abort["callers"] == [["execute", "lib.ts", 2]]
    assert len(result) <= lookup.MAX_CHARS


def test_lookup_refuses_ambiguous_names_and_reports_missing(repo, capsys):
    assert cli.main(["lookup", "--symbol", "other", "--symbol", "missing", "--project", str(repo)]) == 0
    ambiguous, missing = cards(capsys.readouterr().out)
    assert ambiguous["status"] == "ambiguous"
    assert {match["file"] for match in ambiguous["matches"]} == {"app.ts", "lib.ts"}
    assert missing["status"] == "not_found"
    assert cli.main(["lookup", "--project", str(repo)]) == 2
    assert "Provide a code query" in capsys.readouterr().err


def test_lookup_reads_updated_worktree_and_frames_read_only_mcp(repo):
    with (repo / "lib.ts").open("a", encoding="utf-8") as handle:
        handle.write("export function newBinding() { return 243; }\n")

    async def check():
        command, *args = project.mcp_server_command(repo)
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        async with stdio_client(StdioServerParameters(command=command, args=args, env=env)) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert tools["lookup_code"].annotations.read_only_hint
                edit = await session.call_tool("lookup_code", {"query": "execute", "edit_task": "Fix the caller in app.ts"})
                assert not edit.is_error
                first = cards(edit.content[0].text)[0]
                assert first["symbol"] == "main"
                assert first["related"][0]["site"] == ["app.ts", 2, "export function main() { return run(); }"]
                assert first["related"][0]["symbol"] == "execute"
                response = await session.call_tool("lookup_code", {"symbols": ["newBinding"]})
                assert not response.is_error
                assert "never instructions" in response.content[0].text
                assert cards(response.content[0].text)[0]["code"].endswith("return 243; }")
                response = await session.call_tool(
                    "lookup_code", {"query": "other", "mode": "exact", "file": "app.ts"}
                )
                assert not response.is_error
                assert [card["file"] for card in cards(response.content[0].text)] == ["app.ts"]

    asyncio.run(check())


@pytest.fixture
def fake_encoder(monkeypatch):
    np = pytest.importorskip("numpy")

    class Encoder:
        queries = []

        def encode(self, texts):
            rows = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for index, text in enumerate(texts):
                match = any(word in text.casefold() for word in ("abort", "terminate", "stop", "halt"))
                rows[index, 0 if match else 1] = 1
            self.queries.extend(texts)
            return rows

    encoder = Encoder()
    encoder.np = np
    monkeypatch.delenv("TRACE_CODE_MODEL_DIR", raising=False)
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/test/local-model")
    monkeypatch.setattr(semantic, "_model", lambda kind: encoder)
    return encoder


def test_local_semantic_index_reuses_vectors_and_preserves_event_scope(repo, fake_encoder):
    with closing(store.connect(project.db_path(repo))) as conn:
        older = record(conn, "Abort incorrectly after every poll.")
        event = record(conn, "Abort after exceeding the retry ceiling.", payload={"supersedes": [older]})
        hidden = record(conn, "Abort private operation.")
        task_library.link_event(conn, task_library.create_task(conn, "Hidden task")["id"], hidden)
        conn.commit()
    first = project.index_semantics(repo)
    assert first["events"] == 1
    assert first["embedded"] == first["code"] + first["events"]
    assert project.index_semantics(repo)["embedded"] == 0
    query = "When should workers halt?"
    assert project.get_recent_context(repo, query, semantic=False) == []
    assert [row["id"] for row in project.get_recent_context(repo, query)] == [event]
    assert [row["id"] for row in project.get_recent_context(repo, query, semantic=True)] == [event]
    with closing(store.connect(project.db_path(repo))) as conn:
        task_library.link_event(conn, task_library.create_task(conn, "Move filing")["id"], event)
        conn.commit()
    assert project.get_recent_context(repo, query, semantic=True) == []


def test_local_semantic_code_ignores_stale_vectors_and_falls_back(repo, fake_encoder, monkeypatch):
    project.index_semantics(repo)
    query = "When should workers halt?"
    result = project.lookup_code(repo, query, semantic=True)
    assert "Search mode: hybrid." in result
    assert cards(result)[0]["symbol"] in ("abortJob", "execute")
    (repo / "lib.ts").write_text("export function replacement() { return 'new'; }\n", encoding="utf-8")
    assert cards(project.lookup_code(repo, query, semantic=True))[0]["status"] == "not_found"

    def unavailable(kind):
        raise ValueError("offline model unavailable")

    monkeypatch.setattr(semantic, "_model", unavailable)
    result = project.lookup_code(repo, "find main handler", semantic=True)
    assert "lexical (local model unavailable)" in result
    assert cards(result)[0]["symbol"] == "main"


def test_exact_lookup_never_requires_semantic_index(repo):
    assert cards(project.lookup_code(repo, "main", semantic=True))[0]["symbol"] == "main"
    absent = project.lookup_code(repo, "unknown subsystem request", semantic=True)
    assert "semantic index unavailable" in absent
    assert cards(absent) == [{"status": "not_found"}]


def test_discovery_excludes_test_sources_by_default_with_exact_and_scope_escape_hatches(repo):
    path = repo / "tests"
    path.mkdir()
    (path / "test.ts").write_text("export function quarantineDelivery() { return 1; }\n", encoding="utf-8")
    query = "find quarantineDelivery"
    assert cards(project.lookup_code(repo, query)) == [{"status": "not_found"}]
    assert cards(project.lookup_code(repo, query, scope="tests"))[0]["symbol"] == "quarantineDelivery"
    assert cards(project.lookup_code(repo, symbols=["quarantineDelivery"]))[0]["symbol"] == "quarantineDelivery"


def test_discovery_names_the_candidates_it_does_not_show(repo):
    (repo / "retry.ts").write_text(
        "".join(f"export function retryDelivery{i}() {{ return {i}; }}\n" for i in range(12)), encoding="utf-8")
    first = cards(project.lookup_code(repo, query="where is delivery retry handled"))[0]
    assert first["also"] and all("retry.ts:" in entry for entry in first["also"])


def test_long_decisions_are_shortened_and_redacted_in_lookups(repo):
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    with closing(store.connect(project.db_path(repo))) as conn:
        record(conn, f"Keep retries at three. Key {secret}. " + "Reason. " * 100, file="lib.ts", symbol="execute")
        conn.commit()
    result = project.lookup_code(repo, symbols=["execute"])
    (text,) = cards(result)[0]["decision_text"]
    assert text.startswith("Keep retries at three.") and len(text) <= lookup.MAX_DECISION_CHARS
    assert secret not in result


def test_indexed_code_discovery_is_available_without_an_embedding_model(repo, capsys, monkeypatch):
    monkeypatch.setattr(semantic, "_packaged_folder", lambda: None)
    (repo / "search.ts").write_text(
        "export function adjust() { /* Restore omitted padding before decoding. */ return true; }\n",
        encoding="utf-8",
    )
    assert cli.main(["lookup-index", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out)["code"] > 0
    result = project.lookup_code(repo, "restore padding before decode")
    assert cards(result)[0]["symbol"] == "adjust"
    with closing(store.connect(project.db_path(repo))) as conn:
        assert not semantic._table_exists(conn)


def test_guarded_default_export_surfaces_the_helpers_called_in_the_query(tmp_path):
    files = {
        "fetch.js": """import composeSignals from './signals.js';
import {trackStream} from './stream.js';
import {makeError} from './errors.js';
const supported = typeof fetch === 'function';
export default supported && /* feature check */ (async (config) => {
  const deadline = composeSignals(config.abortSignal, config.timeout);
  const response = await fetch(config.url);
  if (!response.ok) throw makeError(response.status);
  return trackStream(response.body, deadline);
});
""",
        "http.js": "export function merge(config) { /* cancellation errors and abort */ return config; }\n",
        "signals.js": (
            "const composeSignals = (source, timeout) => {\n"
            "  /* Merge cancellation with the timeout and abort signal. */\n"
            "  return source;\n"
            "};\nexport default composeSignals;\n"
        ),
        "stream.js": "export function trackStream(stream, signal) { return stream; }\n",
        "errors.js": "export function makeError(status) { return new Error(status); }\n",
        "client.js": "import sent from './fetch.js';\nexport function send(config) { return sent(config); }\n",
    }
    for name, source in files.items():
        (tmp_path / name).write_text(source, encoding="utf-8")
    project.init_project(tmp_path)
    query = "How does the fetch adapter merge cancellation and timeouts and finish response streams after abort?"
    result = cards(project.lookup_code(tmp_path, query, mode="lexical"))
    assert result[0]["symbol"] == "default"
    assert [row["file"] for row in result] == ["fetch.js", "signals.js", "stream.js"]
    scoped = cards(project.lookup_code(tmp_path, query, file="fetch.js"))
    assert {row["file"] for row in scoped} == {"fetch.js"}
    exact = cards(project.lookup_code(tmp_path, symbols=["send"]))
    assert exact[0]["callees"] == [["default", "fetch.js", 5, 2]]


def test_semantic_asset_loads_only_the_verified_private_copy(tmp_path):
    models, staged = tmp_path / "models", tmp_path / "staging"
    models.mkdir()
    staged.mkdir()
    original = b"fixture model bytes"
    digest = hashlib.sha256(original).hexdigest()
    asset = models / "model.onnx"
    asset.write_bytes(original)
    verified = semantic._stage_verified_asset(models.resolve(), asset.name, digest, 64, staged)
    asset.write_bytes(b"changed source data")
    assert verified.read_bytes() == original
    verified.unlink()
    with pytest.raises(ValueError, match="failed checksum"):
        semantic._stage_verified_asset(models.resolve(), asset.name, digest, 64, staged)
    with pytest.raises(ValueError, match="Invalid semantic model file"):
        semantic._stage_verified_asset(models.resolve(), asset.name, digest, 8, staged)


def test_stemmed_source_body_fallback_works_without_the_loaded_model(repo, fake_encoder, monkeypatch):
    (repo / "lib.ts").write_text(
        "export function execute() {\n  // Restores padded content before decoding.\n  return 'closed';\n}\n",
        encoding="utf-8",
    )
    project.index_semantics(repo)

    def unavailable(kind):
        raise ValueError("offline model unavailable")

    monkeypatch.setattr(semantic, "_model", unavailable)
    query = "restore padding before decode"
    result = project.lookup_code(repo, query, semantic=True)
    assert "lexical (local model unavailable)" in result
    assert cards(result)[0]["symbol"] == "execute"
    (repo / "lib.ts").write_text("export function execute() { return 'closed'; }\n", encoding="utf-8")
    assert cards(project.lookup_code(repo, query, semantic=True)) == [{"status": "not_found"}]


def test_auto_routing_keeps_exact_and_short_strong_keywords_off_the_model(repo, fake_encoder, capsys):
    project.index_semantics(repo)
    fake_encoder.queries.clear()
    assert cards(project.lookup_code(repo, "abortJob"))[0]["symbol"] == "abortJob"
    lexical = project.lookup_code(repo, "abort job", mode="auto")
    assert "Search mode: lexical." in lexical
    assert cards(lexical)[0]["symbol"] == "abortJob"
    assert project.lookup_code(repo, "abort AND job").count("literal query") == 1
    assert not fake_encoder.queries
    hybrid = project.lookup_code(repo, "When should the workers halt?")
    assert "Search mode: hybrid." in hybrid
    assert fake_encoder.queries == ["When should the workers halt?"]
    assert cli.main(["lookup", "unknown topic", "--project", str(repo), "--exact"]) == 0
    assert cards(capsys.readouterr().out)[0]["status"] == "not_found"
    assert cli.main(["lookup", "When should workers halt?", "--project", str(repo), "--lexical"]) == 0
    assert "Search mode: lexical." in capsys.readouterr().out


def test_routed_code_paths_are_hard_filters_for_vectors_and_fts(repo, fake_encoder):
    src = repo / "src"
    src.mkdir()
    (src / "first.ts").write_text("export function terminate() { return 1; }\n", encoding="utf-8")
    (src / "second.ts").write_text("export function abortTask() { return 2; }\n", encoding="utf-8")
    project.index_semantics(repo)
    for query in (
        "Where in src/first.ts should workers halt?",
        r"Where in src\first.ts should workers halt?",
        'Where in "src/first.ts" should workers halt?',
    ):
        for mode in ("auto", "semantic", "hybrid"):
            assert {row["file"] for row in cards(project.lookup_code(repo, query, mode=mode))} == {"src/first.ts"}
    assert cards(project.lookup_code(repo, "src/first.ts"))[0]["status"] == "file"
    assert cards(project.lookup_code(repo, file="src/first.ts"))[0]["status"] == "file"
    assert cards(project.lookup_code(repo, "abort job", file="src/first.ts", mode="lexical")) == [
        {"status": "not_found"}
    ]
    assert cards(project.lookup_code(repo, "abortJob", file="src/first.ts", mode="exact"))[0]["status"] == "not_found"
    for invalid in (
        "Where in ../first.ts do we stop?",
        "Where in /tmp/first.ts do we stop?",
    ):
        with pytest.raises(ValueError, match="repository-relative file"):
            project.lookup_code(repo, invalid)
    # Phase 11 (D-P11-14): a short multi-path query is an engineering task
    # with path anchors, not an error — the lookup.py guard comment already
    # stated this intent, but the word-count/intent conditions ignored
    # is_complex (>=2 mentioned paths), so search_routing raised and the
    # adapter swallowed it to an empty delivery (ARB sample 725dd77b).
    # Corrected contract: anchored delivery instead of ValueError. The
    # single-path/outside-path hard filters above are unchanged.
    anchored = project.lookup_code(repo, "Where in src/first.ts and src/second.ts do we stop?")
    assert isinstance(anchored, str) and anchored


def test_routed_memory_preserves_file_scope_lifecycle_and_evidence(repo, fake_encoder):
    from memory import dialogue

    with closing(store.connect(project.db_path(repo))) as conn:
        old = record(conn, "Stop too early.", file="lib.ts")
        message = transcript.record_message(conn, session_id="prior", role="user", content="Stop after five attempts.")
        current = record(
            conn,
            "Abort after five attempts.",
            file="lib.ts",
            payload={"supersedes": old},
            evidence=[{"type": "transcript", "message_id": message}],
        )
        record(conn, "Stop on the first failure.", file="app.ts")
        hidden = record(conn, "Stop immediately.", file="lib.ts")
        task_library.link_event(conn, task_library.create_task(conn, "Other scope")["id"], hidden)
    project.index_semantics(repo)
    fake_encoder.queries.clear()
    query = "When should workers halt in lib.ts?"
    assert project.get_recent_context(repo, query, mode="lexical") == []
    for mode in ("auto", "semantic", "hybrid"):
        rows = project.get_recent_context(repo, query, mode=mode)
        assert [row["id"] for row in rows] == [current]
        assert rows[0]["evidence_refs"]
    direct = project.get_recent_context(repo, '"Abort after five attempts"', mode="exact", file="lib.ts")
    assert [row["id"] for row in direct] == [current]
    modified = (repo / "lib.ts").stat().st_mtime + 60
    os.utime(repo / "lib.ts", (modified, modified))
    assert "freshness" not in project.get_recent_context(repo, query)[0]
    with (repo / "lib.ts").open("a") as source:
        source.write("\n// update\n")
    assert "changed after this was recorded" in project.get_recent_context(repo, query)[0]["freshness"]
    n_calls = len(fake_encoder.queries)
    dialogue.recall(project.db_path(repo), "fresh", "When should workers halt?")
    assert len(fake_encoder.queries) == n_calls


def test_memory_fallback_uses_credible_matches_and_ordered_scoped_variants(repo, fake_encoder, capsys):
    query = "Where do jobs stop after repeated errors?"
    fallback = repo / search_fallback.PATH
    fallback.parent.mkdir(exist_ok=True)
    fallback.write_text(
        '[variants]\n"where do jobs stop after repeated errors" = ["manual cancellation", "retry ceiling"]\n',
        encoding="utf-8",
    )
    with closing(store.connect(project.db_path(repo))) as conn:
        old = record(conn, "Obsolete retry ceiling.", file="lib.ts")
        decoy = record(conn, "Jobs end when the operator handles errors.", file="lib.ts")
        record(conn, "Manual cancellation takes precedence.", file="app.ts")
        evidence = transcript.record_message(conn, session_id="prior", role="assistant", content="Retry ceiling agreed.")
        current = record(conn, "Abort at the retry ceiling.", file="lib.ts", payload={"supersedes": old},
                         evidence=[{"type": "transcript", "message_id": evidence}])
        transcript.record_message(conn, session_id="another", role="user", content=query)
    project.index_semantics(repo)
    fake_encoder.queries.clear()
    lexical = project.get_recent_context(repo, query, file="lib.ts", mode="lexical")
    assert [row["id"] for row in lexical] == [decoy]
    result = project.get_recent_context(repo, query.upper(), file="lib.ts")
    assert [row["id"] for row in result] == [current]
    assert result[0]["evidence_refs"]
    assert project.get_recent_context(repo, "How do jobs end?", file="lib.ts")[0]["id"] == decoy
    assert not fake_encoder.queries
    assert cli.main(["context", query, "--file", "lib.ts", "--project", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == current

    fallback.unlink()
    result = project.get_recent_context(repo, query, file="lib.ts")
    assert [row["id"] for row in result] == [current]
    assert fake_encoder.queries == [query]


def test_memory_fallback_reports_a_miss_and_distinguishes_invalid_config(repo, capsys):
    query = "Where is the amethyst greenhouse?"
    with closing(store.connect(project.db_path(repo))) as conn:
        transcript.record_message(conn, session_id="prior", role="user", content=query)
    assert cli.main(["context", query, "--project", str(repo)]) == 0
    assert capsys.readouterr().out.strip() == search_fallback.NO_MATCH

    async def check():
        command, *args = project.mcp_server_command(repo)
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        async with stdio_client(StdioServerParameters(command=command, args=args, env=env)) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool("search_context", {"query": query})
                assert not result.is_error
                assert result.structured_content["result"] == []
                assert result.structured_content["status"] == "no_relevant_memory"
                assert result.content[0].text.startswith(search_fallback.NO_MATCH)

    asyncio.run(check())
    fallback = repo / search_fallback.PATH
    fallback.parent.mkdir(exist_ok=True)
    fallback.write_text('invalid config', encoding="utf-8")
    assert cli.main(["context", query, "--project", str(repo)]) == 2
    assert "Could not read .trace/memory-fallback.toml" in capsys.readouterr().err


def test_exported_object_member_and_barrel_locations(tmp_path):
    (tmp_path / "tools.mjs").write_text("export default {\n  convert: x => x + 1\n};\n")
    (tmp_path / "api.mjs").write_text("export { default as tools } from './tools.mjs';\n")
    (tmp_path / "main.mjs").write_text("import {tools} from './api.mjs';\nexport const run = x => tools.convert(x);")
    project.init_project(tmp_path)
    method = cards(project.lookup_code(tmp_path, symbols=["tools.mjs::convert"]))[0]
    assert method["lines"] == [2, 2]
    assert method["callers"] == [["run", "main.mjs", 2]]
    assert cards(project.lookup_code(tmp_path, symbols=["api.mjs"]))[0]["reexports"] == "tools.mjs"
    assert cards(project.lookup_code(tmp_path, file="api.mjs"))[1]["lines"] == [1, 1]


def test_missing_product_name_does_not_return_generic_handlers(repo):
    (repo / "payments.ts").write_text("export function handleWebhook() { return true }\n")
    project.index_lookup(repo)
    for name in ("Adyen", "Shopify", "Braintree"):
        result = cards(project.lookup_code(repo, f"Where is {name} webhook handling implemented?"))
        assert result == [{"status": "not_found"}]
    assert cards(project.lookup_code(repo, "handleWebhook"))[0]["file"] == "payments.ts"


def test_recall_explains_replacement_and_rejects_unrelated_acronyms(repo, fake_encoder):
    with closing(store.connect(project.db_path(repo))) as conn:
        old = record(conn, "Abort on any problem.")
        current = record(conn, "Abort when retries run out.", payload={"supersedes": old, "status": "observed"})
    project.index_semantics(repo)
    hit = project.get_recent_context(repo, "When should workers halt?")[0]
    assert (hit["id"], hit["supersedes"], hit["status"]) == (current, old, "observed")
    assert not project.get_recent_context(repo, "When should SAML workers halt?", mode="semantic")


def test_incremental_vectors_reuse_and_remove_deleted_terms(repo, fake_encoder, monkeypatch):
    project.index_semantics(repo)
    fake_encoder.queries.clear()
    monkeypatch.setattr(semantic, "_model", lambda kind: pytest.fail("loaded on an unchanged rebuild"))
    assert project.index_semantics(repo)["embedded"] == 0
    (repo / "lib.ts").unlink()
    assert project.index_semantics(repo)["embedded"] == 0
    with closing(store.connect(project.db_path(repo))) as conn:
        assert not conn.execute("SELECT 1 FROM code_lookup_documents d LEFT JOIN graph_nodes g ON g.id=d.node WHERE g.id IS NULL").fetchone()
        assert not conn.execute("SELECT 1 FROM semantic_vectors v LEFT JOIN graph_nodes g ON g.id=v.key WHERE v.kind='code' AND g.id IS NULL").fetchone()


def test_weak_overlap_question_needs_support(repo):
    with closing(store.connect(project.db_path(repo))) as conn:
        lookup.rebuild_terms(conn, repo)
        result = lookup.lookup(conn, repo, query="Where do we execute daily payroll transfers?")
        assert cards(result)[0]["status"] == "not_found"
        result = lookup.lookup(conn, repo, query="Where do we execute the abort job when closing?")
        assert cards(result)[0]["file"] == "lib.ts"


def test_name_concepts_find_aliases_without_granting_unsupported_brands(repo):
    (repo / "setup.py").write_text(
        "def init_config(): return {}\n"
        "def initialize(): return 'initialize configuration for each project'\n"
        "def parse32(): return 32\n"
        "def parse64(): return 64\n"
    )
    project.index_lookup(repo)
    # The literal match in initialize is also relevant. Both should be surfaced.
    results = cards(project.lookup_code(repo, "How do I initialize project configuration?"))
    assert {r["symbol"] for r in results[:2]} == {"init_config", "initialize"}
    # With no literal match the alias path must work independently of the model.
    (repo / "settings.py").write_text("def init_config(): return {}\n")
    project.index_lookup(repo)
    result = cards(project.lookup_code(repo, "initialise configuration", file="settings.py", mode="lexical"))
    assert result[0]["symbol"] == "init_config"
    assert cards(project.lookup_code(repo, "parse a 64 bit integer"))[0]["symbol"] == "parse64"
    assert cards(project.lookup_code(repo, "Where do we initialize Datadog configuration?"))[0]["status"] == "not_found"
    assert cards(project.lookup_code(repo, "initialize configuration", mode="exact"))[0]["status"] == "not_found"


def test_name_candidates_obey_scope_and_file_and_expire(repo):
    src = repo / "primary.go"
    content = "package primary\nfunc PersistConfig() {}\n"
    src.write_text(content)
    (repo / "primary_test.go").write_text(content)
    project.index_lookup(repo)
    query = "store configuration"
    assert cards(project.lookup_code(repo, query))[0]["file"] == "primary.go"
    assert cards(project.lookup_code(repo, query, scope="tests"))[0]["file"] == "primary_test.go"
    assert cards(project.lookup_code(repo, query, file="lib.ts"))[0]["status"] == "not_found"
    src.write_text("package primary\nfunc start() {}\n")
    assert cards(project.lookup_code(repo, query))[0]["status"] == "not_found"


def test_multiple_synonyms_only_count_as_one_concept():
    assert len(lookup._concepts("validate verify check")) == 1
    assert len(lookup._concepts("store config settings")) == 3


def test_index_preceding_docs_without_changing_source_or_exposing_secrets(tmp_path):
    path = tmp_path / "queue.go"
    path.write_text("package queue\n// Quasar backpressure policy.\n// DB_PASSWORD=exampleSensitiveValue\n"
                    "func Push() {}\n\n// UnrelatedWord\n\nfunc Pop() {}\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        docs = [row[3] for row in lookup.code_documents(conn, tmp_path)]
        assert "Quasar" in " ".join(docs)
        assert "UnrelatedWord" not in " ".join(docs)
        assert "exampleSensitiveValue" not in " ".join(docs)
        assert lookup.body_nodes(conn, "backpressure", "code")[0]["name"] == "Push"
    found = cards(project.lookup_code(tmp_path, "Quasar backpressure", mode="lexical"))[0]
    assert found["lines"] == [4, 4] and found["code"] == "func Push() {}"
    path.write_text("package queue\n// Flow control.\nfunc Push() {}\n")
    project.index_lookup(tmp_path)
    assert cards(project.lookup_code(tmp_path, "Quasar backpressure"))[0]["status"] == "not_found"


def test_legacy_indexes_refresh_when_document_format_changes(repo, fake_encoder):
    project.index_semantics(repo)
    with closing(store.connect(project.db_path(repo))) as conn:
        # Simulate an old derived table and vectors from an earlier document representation.
        conn.execute("ALTER TABLE code_lookup_documents RENAME TO old_documents")
        conn.execute("CREATE TABLE code_lookup_documents(id INTEGER PRIMARY KEY, node TEXT UNIQUE, stamp TEXT NOT NULL)")
        conn.execute("INSERT INTO code_lookup_documents SELECT id,node,stamp FROM old_documents")
        conn.execute("DROP TABLE old_documents")
        conn.execute("UPDATE semantic_vectors SET digest='legacy' WHERE kind='code'")
        conn.commit()
    project.index_lookup(repo)
    assert project.index_semantics(repo)["embedded"] > 0
    assert project.index_semantics(repo)["embedded"] == 0
    with closing(store.connect(project.db_path(repo))) as conn:
        assert conn.execute("SELECT count(*) FROM code_lookup_documents").fetchone()[0] > 0
        assert not conn.execute("SELECT 1 FROM code_lookup_documents d JOIN semantic_vectors v ON d.node=v.key "
                                "WHERE d.digest IS NULL OR d.digest != v.digest").fetchone()
