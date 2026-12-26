"""Verify the field-audit regressions through the supported CLI and MCP."""

import asyncio
import json
import sys
from contextlib import closing

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from memory import episodic, store, transcript
from trace_memory import cli, project


def _result(reply):
    assert not reply.is_error, reply
    if reply.structured_content:
        return reply.structured_content.get("result", reply.structured_content)
    return json.loads(reply.content[0].text)


def _exercise(root, callback, *, evidence=True):
    args = ["-m", "memory.mcp_server", "--root", str(root), "--db", str(project.db_path(root))]
    if evidence:
        args.append("--evidence")

    async def run():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                await callback(client)

    asyncio.run(asyncio.wait_for(run(), 30))


def test_resolved_callers_pagination_and_readable_impact(tmp_path, capsys):
    (tmp_path / "timer.ts").write_text("export function timeout() { return 1; }\n", encoding="utf-8")
    (tmp_path / "other.ts").write_text("export function timeout() { return 2; }\n", encoding="utf-8")
    (tmp_path / "timer.test.ts").write_text(
        "import { timeout } from './timer';\n"
        + "".join(f"export function run{i}() {{ return timeout(); }}\n" for i in range(12))
        + "export function foreign(t: any) { t.timeout(); }\n",
        encoding="utf-8",
    )
    project.init_project(tmp_path)
    target = "timer.ts.timeout"
    path = str(tmp_path)
    assert cli.main(["callers", "timeout", path]) == 2
    assert "other.ts.timeout" in capsys.readouterr().err
    assert cli.main(["callers", target, path, "--include-unresolved"]) == 0
    out = capsys.readouterr()
    assert len(out.out.splitlines()) == 10 and "Showing 10 of 12" in out.err
    assert "foreign" not in out.out and "Unresolved name matches" in out.err and "foreign" in out.err
    assert cli.main(["callers", target, path, "--offset", "10"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 2
    assert cli.main(["graph", "--impact", target, path, "--format", "text"]) == 0
    output = capsys.readouterr().out
    assert "timer.test.ts [test]" in output and "timer.test.ts:2" in output
    assert cli.main(["graph", "--impact", target, path, "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["affected"][0]["is_test"]

    async def mcp(client):
        call = client.call_tool
        first = _result(await call("find_callers", {"name": target}))
        assert len(first) == 10 and all(row["caller"] != "foreign" for row in first)
        second = _result(await call("find_callers", {
            "name": target, "detailed": True, "offset": 10, "include_unresolved": True,
        }))
        assert second["total"] == 12 and second["next_offset"] is None and len(second["callers"]) == 2
        assert second["unresolved_name_matches"][0]["caller"] == "foreign"
        ambiguous = _result(await call("find_callers", {"name": "timeout", "detailed": True}))
        assert ambiguous["status"] == "ambiguous" and len(ambiguous["matches"]) == 2
        assert (await call("find_callers", {"name": "timeout"})).is_error
        assert len(_result(await call("find_callers", {"name": second["target"]["id"], "limit": 50}))) == 12

    _exercise(tmp_path, mcp)


def test_callers_follow_build_reexports_without_guessing_shadowed_or_ambiguous_calls(tmp_path):
    sources = {
        "package.json": '{"name":"fixture","exports":{"types":"./dist/index.d.ts","default":"./dist/index.js"}}',
        "tsconfig.dist.json": '{"compilerOptions":{"rootDir":"./src","outDir":"./dist"}}',
        "src/index.ts": "export * from './barrel.js';\n",
        "src/barrel.ts": "export { default as handler } from './timer.js';\n",
        "src/timer.ts": "export default function timeout() { return 1; }\n",
        "src/other.ts": "export function handler() { return 2; }\n",
        "test.ts": (
            "import {handler as run} from 'fixture';\n"
            "export function live() { return run(); }\n"
            "export function shadowed(run: () => void) { run(); }\n"
            "export function hoisted() { if (true) { var run = () => {}; } run(); }\n"
        ),
        "src/demo/__init__.py": "",
        "src/demo/tools.py": "def process():\n    return 1\n",
        "test_demo.py": "from demo.tools import process\ndef test_process():\n    assert process()\n",
    }
    for name, content in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    ts = "src/timer.ts.timeout"
    assert project.callers_page(tmp_path, ts)["callers"] == [{"caller": "live", "file": "test.ts", "line": 2}]
    assert project.callers_page(tmp_path, "process")["callers"] == [
        {"caller": "test_process", "file": "test_demo.py", "line": 3},
    ]
    (tmp_path / "src/index.ts").write_text(
        "export * from './barrel.js';\nexport * from './other.js';\n", encoding="utf-8",
    )
    assert project.callers_page(tmp_path, ts)["total"] == 0
    assert project.callers_page(tmp_path, "src/other.ts.handler")["total"] == 0


def test_mcp_safe_errors_recording_schema_and_annotations(tmp_path):
    project.init_project(tmp_path)

    async def mcp(client):
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        writes = {"record_event", "review_decisions", "record_transcript_message"}
        assert {name for name, tool in tools.items()
                if tool.annotations and tool.annotations.read_only_hint} == tools.keys() - writes
        schema = tools["record_event"].input_schema
        assert schema["required"] == ["type"]
        assert set(schema["properties"]["type"]["enum"]) == episodic.EVENT_TYPES
        assert "message" in schema["properties"]
        first = _result(await client.call_tool("record_event", {"type": "decision", "message": "Retain the timeout"}))
        legacy = _result(await client.call_tool("record_event", {
            "repo": "legacy", "type": "attempt", "payload": {"message": "Tried a longer timeout"},
        }))
        for args, hint in (
            ({"type": "bad", "message": "unknown"}, "Choose an event type"),
            ({"type": "decision", "message": "fake", "status": "verified"}, 'record it as "observed"'),
            ({"type": "decision", "payload": {"status": "verified"}}, 'record it as "observed"'),
            ({"type": "decision", "mesage": "typo"}, "unsupported fields"),
            ({"type": "decision"}, "supply a finding message"),
            ({"type": "decision", "message": "first", "payload": {"message": "second"}}, "disagree"),
        ):
            result = await client.call_tool("record_event", args)
            assert result.is_error and hint in result.content[0].text
        with closing(store.connect(project.db_path(tmp_path))) as conn:
            events = {event.id: event for event in episodic.search_events(conn)}
        assert len(events) == 2
        assert events[first["id"]].repo == tmp_path.name
        assert events[first["id"]].payload["message"] == "Retain the timeout"
        assert events[legacy["id"]].repo == "legacy"

    _exercise(tmp_path, mcp)


def test_recall_variants_upgrade_indexes_and_rank_findings_above_echoes(tmp_path, capsys):
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    with closing(store.connect(db)) as conn:
        expired = episodic.record_event(conn, type="decision", repo="fixture",
                                        payload={"message": "SignatureExpired is raised when a token exceeds max_age."})
        compare = episodic.record_event(conn, type="decision", repo="fixture",
                                        payload={"message": "Retain compare_digest for constant-time signature comparison."})
        transcript.record_message(conn, session_id="earlier", role="user", content="Why do old tokens fail?")
        transcript.record_message(conn, session_id="earlier", role="assistant", content="Check HTTPError handling.")
        conn.executescript("""
            DROP TABLE events_fts;
            CREATE VIRTUAL TABLE events_fts USING fts5(type, symbol, file, payload_text);
            INSERT INTO events_fts (rowid, type, symbol, file, payload_text)
                SELECT id, type, symbol, file, payload FROM events;
            DROP TABLE transcript_messages_fts;
            CREATE VIRTUAL TABLE transcript_messages_fts USING fts5(session_id, role, content);
            INSERT INTO transcript_messages_fts (rowid, session_id, role, content)
                SELECT id, session_id, role, content FROM transcript_messages;
        """)
        assert not episodic.search_events(conn, query="expired")
    cases = {
        "expired": expired,
        "Why was compare_digest kept?": compare,
        "Why do old tokens fail?": expired,
        "What happens when a token passes the max_age window?": expired,
    }
    for query, expected in cases.items():
        assert cli.main(["context", query, "--project", str(tmp_path)]) == 0
        first = json.loads(capsys.readouterr().out.splitlines()[0])
        assert first["kind"] == "event" and first["id"] == expected
    assert cli.main(["context", "How do I position a purple CSS grid?", "--project", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "No relevant memory found\n"

    async def mcp(client):
        for phrase, expected in cases.items():
            rows = _result(await client.call_tool("search_context", {"query": phrase}))
            assert rows[0]["kind"] == "event" and rows[0]["id"] == expected
        assert _result(await client.call_tool("search_transcripts", {"query": "error"}))[0]["role"] == "assistant"

    _exercise(tmp_path, mcp)


def test_host_status_and_uninstall_preserve_preexisting_empty_and_added_settings(tmp_path, capsys):
    def run(command, *args):
        path = [str(tmp_path)] if command == "status" else ["--project", str(tmp_path)]
        assert cli.main([command, *path, *args]) == 0
        return capsys.readouterr().out

    run("install", "--agent", "claude")
    status = run("status")
    assert "Claude Code: configured" in status and "setup opencode" not in status
    config = tmp_path / ".mcp.json"
    hooks = tmp_path / ".claude/settings.local.json"
    assert config.exists() and hooks.exists()
    run("uninstall", "--agent", "claude")
    assert not config.exists() and not hooks.exists()
    assert project.db_path(tmp_path).exists()

    config.write_text("{}\n", encoding="utf-8")
    run("install", "--agent", "claude")
    user_settings = {"permissions": {"allow": ["Read"]}}
    installed_hooks = json.loads(hooks.read_text(encoding="utf-8"))
    hooks.write_text(json.dumps({**installed_hooks, **user_settings}), encoding="utf-8")
    run("uninstall", "--agent", "claude")
    assert json.loads(config.read_text(encoding="utf-8")) == {}
    assert json.loads(hooks.read_text(encoding="utf-8")) == user_settings
