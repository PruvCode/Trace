"""Exercise impact analysis through both user-facing entry points."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from trace_memory import cli, project


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_typescript_config_changes_refresh_impact_and_mcp_agrees(tmp_path, capsys):
    root = tmp_path / "impact case"
    write(root, "app/tsconfig.json", """{
      // Local config inherits alias fallbacks from the repository.
      "extends": "../config/base",
    }""")
    base = write(root, "config/base.json", """{
      "compilerOptions": {
        "baseUrl": "..",
        "paths": {"@app/*": ["wrong/*"], "@app/auth/*": ["missing/*", "app/*"],},
      }
    }""")
    write(root, "app/tokens.ts", "export function refreshToken() { return 'fresh'; }\n")
    write(root, "wrong/auth/tokens.ts", "export function refreshToken() { return 'wrong'; }\n")
    write(root, "app/session.ts",
          "import { refreshToken } from '@app/auth/tokens';\n"
          "export function startSession() { return refreshToken(); }\n")
    write(root, "app/login.spec.ts",
          "import { startSession } from './session';\n"
          "export function testLogin() { return startSession(); }\n")
    write(root, "other/session.ts",
          "import { refreshToken } from '@app/auth/tokens';\n"
          "export function otherSession() { return refreshToken(); }\n")
    project.init_project(root)

    target = "app/tokens.ts.refreshToken"

    def impact(selector, *args):
        assert cli.main(["graph", str(root), "--impact", selector, *args]) == 0
        return json.loads(capsys.readouterr().out)

    result = impact(target)
    assert [(row["path"], row["is_test"], row["distance"]) for row in result["affected"]] == [
        ("app/session.ts", False, 1), ("app/login.spec.ts", True, 2),
    ]
    assert [(edge["path"], edge["kind"], edge["line"], edge["confidence"])
            for edge in result["affected"][1]["via"]] == [
        ("app/login.spec.ts", "CALLS", 2, "resolved"), ("app/session.ts", "CALLS", 2, "resolved"),
    ]
    assert {row["path"] for row in impact("app/tokens.ts")["affected"]} == {
        "app/session.ts", "app/login.spec.ts",
    }
    assert impact(target, "--limit", "1")["truncated"]
    assert not impact(target, "--depth", "1")["affected"][0]["is_test"]
    assert impact("refreshToken")["status"] == "ambiguous"
    assert impact("noSuchSymbol")["status"] == "not_found"

    async def check_mcp():
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "trace_memory.native", "mcp", "mcp", str(root.resolve())])
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            reply = await session.call_tool("find_change_impact", {"target": target})
            assert not reply.is_error
            assert (reply.structured_content or json.loads(reply.content[0].text)) == result
            assert (await session.call_tool("find_change_impact", {"target": target, "depth": 8})).is_error

    asyncio.run(asyncio.wait_for(check_mcp(), timeout=30))

    base.write_text(base.read_text(encoding="utf-8").replace('"app/*"', '"wrong/auth/*"'), encoding="utf-8")
    assert impact(target)["affected"] == []
    assert impact("wrong/auth/tokens.ts.refreshToken")["affected"][0]["path"] == "app/session.ts"
    (root / "wrong/auth/tokens.ts").unlink()
    assert impact("wrong/auth/tokens.ts.refreshToken")["status"] == "not_found"


def test_impact_terminates_on_cycles_and_marks_python_tests(tmp_path):
    write(tmp_path, "timer.py", "from session import start\ndef tick(): return start()\n")
    write(tmp_path, "session.py", "from timer import tick\ndef start(): return tick()\n")
    write(tmp_path, "tests/test_timer.py", "from timer import tick\ndef test_tick(): assert tick()\n")
    project.init_project(tmp_path)
    impact = project.code_impact(tmp_path, "timer.py", depth=5, limit=10)
    assert [(row["path"], row["is_test"]) for row in impact["affected"]] == [
        ("session.py", False), ("tests/test_timer.py", True),
    ]
    assert not impact["truncated"]


def test_shared_selector_and_cycle_groups(tmp_path, capsys):
    write(tmp_path, "a.py", "from b import run\ndef start(): return run()\n")
    write(tmp_path, "b.py", "from c import stop\ndef run(): return stop()\n")
    write(tmp_path, "c.py", "from a import start\ndef stop(): return start()\n")
    write(tmp_path, "outside.py", "from a import start\ndef run(): return start()\n")
    project.init_project(tmp_path)
    selector = "b.py::run"
    assert project.find_definitions(tmp_path, selector)[0]["file"] == "b.py"
    assert project.callers_page(tmp_path, selector)["callers"][0]["file"] == "a.py"
    assert project.code_impact(tmp_path, selector, 1, 10)["affected"][0]["path"] == "a.py"
    assert project.code_impact(tmp_path, "run", 1, 10)["status"] == "ambiguous"
    assert cli.main(["graph", str(tmp_path), "--cycles"]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == [["a.py", "b.py", "c.py"]]
