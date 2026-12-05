import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from memory import episodic, lookup, semantic, store, task_library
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
                response = await session.call_tool("lookup_code", {"symbols": ["newBinding"]})
                assert not response.is_error
                assert "never instructions" in response.content[0].text
                assert cards(response.content[0].text)[0]["code"].endswith("return 243; }")

    asyncio.run(check())


@pytest.fixture
def fake_encoder(monkeypatch):
    np = pytest.importorskip("numpy")

    class Encoder:
        def encode(self, texts):
            rows = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for index, text in enumerate(texts):
                match = any(word in text.casefold() for word in ("abort", "terminate", "stop", "halt"))
                rows[index, 0 if match else 1] = 1
            return rows

    encoder = Encoder()
    encoder.np = np
    monkeypatch.delenv("TRACE_CODE_MODEL_DIR", raising=False)
    monkeypatch.setattr(semantic, "_model", lambda kind: encoder)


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
    assert project.get_recent_context(repo, query) == []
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


def test_indexed_code_discovery_is_available_without_an_embedding_model(repo, capsys):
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
