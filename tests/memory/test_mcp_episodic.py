"""MCP episodic round-trip on Windows: record/search/git_history over stdio."""

import asyncio
import json
from contextlib import closing
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from memory import structural as structural_mod
from memory import episodic, store, task_library

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
EXPECTED_TOOLS = [
    "find_callers",
    "find_change_impact",
    "find_definition",
    "find_import_cycles",
    "get_git_history",
    "get_rules",
    "get_task_context",
    "get_transcript_session",
    "lookup_code",
    "record_event",
    "record_transcript_message",
    "review_decisions",
    "search_context",
    "search_events",
    "search_symbols",
    "search_transcripts",
]


def _parse(result) -> object:
    for attr in ("structured_content", "structuredContent"):
        structured = getattr(result, attr, None)
        if isinstance(structured, dict):
            if set(structured) == {"result"}:
                return structured["result"]
            return structured
        if structured is not None:
            return structured
    return json.loads("".join(getattr(b, "text", "") for b in result.content))


def _params(db_path: Path, repo: Path, root: Path, *, evidence: bool = False) -> StdioServerParameters:
    import sys

    return StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "memory.mcp_server",
            "--db",
            str(db_path),
            "--root",
            str(root),
            "--repo",
            str(repo),
            *(["--evidence"] if evidence else []),
        ],
        cwd=str(REPO_ROOT),
    )


def test_mcp_task_scope_and_evidence_round_trip(tmp_path):
    db = tmp_path / ".agent-memory" / "memory.db"
    (tmp_path / "rules.py").write_text("def normalize(value):\n    return value\n", encoding="utf-8")
    structural_mod.index_workspace(tmp_path, db)
    with closing(store.connect(db)) as conn:
        task_id = task_library.create_task(conn, "Timeout investigation")["id"]

    async def exercise():
        async with stdio_client(_params(db, tmp_path, tmp_path, evidence=True)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                message = await session.call_tool(
                    "record_transcript_message", {"session_id": "s1", "role": "user", "content": "timeout"},
                )
                evidence = [{"type": "transcript", "message_id": _parse(message)["id"]}]
                options = {"type": "attempt", "repo": "demo", "payload": {"message": "timeout"}}
                legacy = _parse(await session.call_tool("record_event", options))
                scoped = _parse(await session.call_tool(
                    "record_event", {**options, "task_id": task_id, "evidence": evidence},
                ))
                rows = _parse(await session.call_tool("search_events", {"task_id": task_id, "query": "timeout"}))
                assert [row["id"] for row in rows] == [scoped["id"]]
                assert rows[0]["evidence"] == evidence
                opened = await session.call_tool(
                    "get_evidence", {"reference": rows[0]["evidence_refs"][0], "task_id": task_id},
                )
                text = opened.content[0].text
                assert "untrusted data" in text and '"excerpt":"timeout"' in text
                rows = _parse(await session.call_tool("search_events", {}))
                assert [row["id"] for row in rows] == [legacy["id"], scoped["id"]]
                assert "task_id" not in rows[0] and "evidence" not in rows[0]
                decision = {
                    "type": "decision", "repo": "demo", "task_id": task_id, "status": "verified",
                    "file": "rules.py", "symbol": "normalize", "evidence": evidence,
                    "payload": {"decision": "normalize strips surrounding whitespace."},
                }
                # Agents cannot self-assert verification or pose as a derived source.
                assert (await session.call_tool("record_event", decision)).is_error
                assert (await session.call_tool("record_event", {
                    **decision, "status": None, "payload": {**decision["payload"], "status": "verified"},
                })).is_error
                assert (await session.call_tool("record_event", {**decision, "status": "observed", "source": "git"})).is_error
                # The trusted channel (a person via the CLI) records the verified decision.
                with closing(store.connect(db)) as conn:
                    episodic.record_event(
                        conn, type="decision", repo="demo", task_id=task_id, file="rules.py", symbol="normalize",
                        payload={**decision["payload"], "status": "verified"}, evidence=evidence, project_root=tmp_path,
                    )
                context = await session.call_tool("get_task_context", {"task_id": task_id, "query": "normalize", "file": "rules.py"})
                assert not context.is_error
                assert all(term in context.content[0].text for term in ("rules.py", "code_targets", "strips surrounding whitespace"))
                missing = await session.call_tool("get_task_context", {"task_id": task_id, "query": "normalize", "file": "other.py"})
                assert not missing.is_error and all("normalize" not in block.text for block in missing.content)
                invalid = await session.call_tool("get_task_context", {"task_id": task_id, "query": "normalize", "file": "../rules.py"})
                assert invalid.is_error

    asyncio.run(exercise())


async def _exercise(db_path: Path, repo: Path, root: Path) -> dict:
    out: dict = {}
    async with stdio_client(_params(db_path, repo, root)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            out["tool_names"] = sorted(t.name for t in tools.tools)

            recorded = await session.call_tool(
                "record_event",
                {
                    "type": "attempt",
                    "repo": "test-repo",
                    "symbol": "refresh_token",
                    "payload": {"action": "raised timeout", "result": "no effect"},
                },
            )
            out["recorded"] = _parse(recorded)

            found = await session.call_tool(
                "search_events", {"query": "timeout", "limit": 5}
            )
            out["found"] = _parse(found)

            by_type = await session.call_tool(
                "search_events", {"type": "decision"}
            )
            out["by_type"] = _parse(by_type)

            history = await session.call_tool("get_git_history", {"limit": 5})
            out["history"] = _parse(history)

            history_symbol = await session.call_tool(
                "get_git_history", {"symbol": "refresh_token"}
            )
            out["history_symbol"] = _parse(history_symbol)

            # Transcript tools
            transcript_recorded = await session.call_tool(
                "record_transcript_message",
                {
                    "session_id": "test-session-1",
                    "role": "user",
                    "content": "We discovered the auth bug",
                    "metadata": {"model": "gpt-4"},
                },
            )
            out["transcript_recorded"] = _parse(transcript_recorded)

            transcript_found = await session.call_tool(
                "search_transcripts", {"query": "auth bug", "limit": 5}
            )
            out["transcript_found"] = _parse(transcript_found)

            transcript_session = await session.call_tool(
                "get_transcript_session", {"session_id": "test-session-1", "limit": 10}
            )
            out["transcript_session"] = _parse(transcript_session)

            # Structural regression inside the same session.
            callers = await session.call_tool(
                "find_callers", {"name": "refresh_token"}
            )
            out["callers"] = _parse(callers)

            bad = await session.call_tool(
                "record_event", {"type": "hallucination", "repo": "test-repo"}
            )
            out["bad_is_error"] = bool(getattr(bad, "is_error", False))
            return out


def test_mcp_episodic_round_trip(tmp_path, seeded_fixture, seeded_history):
    """Proves the default tool surface end to end with clean shutdown."""
    fixture_dir, _head = seeded_fixture
    history_dir, _shas = seeded_history
    db_path = tmp_path / ".agent-memory" / "memory.db"
    structural_mod.index_workspace(fixture_dir, db_path)

    async def bounded():
        return await asyncio.wait_for(_exercise(db_path, history_dir, fixture_dir), timeout=90)

    out = asyncio.run(bounded())
    assert out["tool_names"] == EXPECTED_TOOLS

    assert out["recorded"] == {"id": 1}
    assert len(out["found"]) == 1
    assert out["found"][0]["symbol"] == "refresh_token"
    assert out["found"][0]["payload"] == {
        "action": "raised timeout",
        "result": "no effect",
    }
    assert out["found"][0]["source"] == "agent"
    assert out["by_type"] == []

    # Transcript tools
    assert out["transcript_recorded"] == {"id": 1}
    assert len(out["transcript_found"]) == 1
    assert out["transcript_found"][0]["content"] == "We discovered the auth bug"
    assert out["transcript_found"][0]["role"] == "user"
    assert out["transcript_session"] == out["transcript_found"]

    subjects = [h["subject"] for h in out["history"]]
    assert subjects[0] == "renew sessions via refresh_token"
    assert len(out["history"]) == 3
    assert {h["sha"] for h in out["history_symbol"]} < {
        h["sha"] for h in out["history"]
    }  # c3 excluded: call-only

    assert {(c["caller"], c["file"]) for c in out["callers"]} == {
        ("login_and_refresh", "auth/login.py"),
        ("renew_session", "services/renewal.py"),
    }
    assert out["bad_is_error"] is True


def test_mcp_git_history_without_repo_is_error(tmp_path, seeded_fixture):
    """Proves unconfigured git state fails safely instead of guessing."""
    import sys

    fixture_dir, _head = seeded_fixture
    db_path = tmp_path / "memory.db"
    structural_mod.index_workspace(fixture_dir, db_path)
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()

    async def _run():
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "memory.mcp_server",
                "--db",
                str(db_path),
                "--repo",
                str(not_a_repo),
            ],
            cwd=str(REPO_ROOT),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool("get_git_history", {})

    result = asyncio.run(asyncio.wait_for(_run(), timeout=90))
    assert bool(getattr(result, "is_error", False)) is True


def test_connected_opencode_mcp_stops_serving_memory_when_disabled(tmp_path):
    from memory.opencode_files import integration_marker
    from trace_memory import project

    project.init_project(tmp_path)
    command = project.mcp_server_command(tmp_path, opencode=True)
    params = StdioServerParameters(command=command[0], args=command[1:], cwd=str(REPO_ROOT),
                                  env={"PYTHONPATH": str(REPO_ROOT)})
    marker = integration_marker(tmp_path)

    async def exercise():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert not (await session.call_tool("search_events", {})).is_error
                marker.parent.mkdir()
                marker.touch()
                response = await session.call_tool("search_events", {})
                assert response.is_error and "integration is disabled" in str(response.content)

    asyncio.run(exercise())
