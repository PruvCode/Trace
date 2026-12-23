"""Method calls resolve through same-module bases and annotated parameters, without guessing."""

import pytest

from memory import store
from trace_memory import cli, project

SOURCES = {
    "models.py": (
        "class Base:\n    def ping(self):\n        return 1\n\n"
        "class Reply(Base):\n    def body(self):\n        return 2\n"
    ),
    "app.py": (
        "import functools\nfrom models import Reply\n\n"
        "class Client:\n    def _build(self):\n        return 1\n\n"
        "class Child(Client):\n"
        "    def run(self):\n        return self._build()\n"
        "    @functools.cache\n    def cached(self):\n        return [self._build() for _ in 'ab']\n"
        "    @property\n    def value(self):\n        return self._build()\n\n"
        "def typed(reply: Reply):\n    return reply.body(), reply.ping()\n\n"
        "def rebound(reply: Reply):\n    reply = object()\n    return reply.body()\n\n"
        "def untyped(reply):\n    return reply.body()\n\n"
        "class Unknown(Client, dict):\n    def go(self):\n        return self._build()\n"
    ),
    "only.py": "class Tool:\n    def lonely(self):\n        return 1\n\ndef use(tool):\n    return tool.lonely()\n",
}


@pytest.fixture
def repo(tmp_path):
    for name, text in SOURCES.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    project.init_project(tmp_path)
    return tmp_path


@pytest.mark.parametrize("name, callers", [
    ("_build", {"run", "cached", "value"}), ("body", {"typed"}), ("ping", {"typed"}),
])
def test_method_callers(repo, name, callers):
    assert {row["caller"] for row in project.callers_page(repo, name)["callers"]} == callers


def test_unconfirmed_calls_are_reported_instead_of_no_callers(repo, capsys):
    cli.main(["callers", "lonely", str(repo)])
    out = capsys.readouterr()
    assert "no confirmed callers" in out.out + out.err and "1 call(s)" in out.out + out.err
    assert out.err.count("target unconfirmed") == 1


def test_mcp_marks_unconfirmed_callers_instead_of_returning_nothing(repo, monkeypatch):
    from memory import mcp_server

    monkeypatch.setattr(mcp_server, "_connect", lambda: store.connect(project.db_path(repo)))
    (row,) = mcp_server.find_callers("lonely")
    assert row["unconfirmed"] is True and row["file"]
    assert all("unconfirmed" not in row for row in mcp_server.find_callers("ping"))


def test_awaited_generic_calls_are_found(tmp_path):
    (tmp_path / "run.ts").write_text(
        "export async function run<T>() { return 1; }\nexport async function live() { return await run<string>(); }\n",
        encoding="utf-8")
    project.init_project(tmp_path)
    assert [row["caller"] for row in project.callers_page(tmp_path, "run")["callers"]] == ["live"]


def test_a_local_variable_is_not_reported_as_the_caller(tmp_path):
    (tmp_path / "run.ts").write_text(
        "export function run() { return 1; }\nexport function live() { const x = run(); return x; }\n", encoding="utf-8")
    project.init_project(tmp_path)
    assert [row["caller"] for row in project.callers_page(tmp_path, "run")["callers"]] == ["live"]


def test_production_callers_come_before_tests(tmp_path):
    (tmp_path / "a.test.ts").write_text(
        "import { run } from './run';\n" + "".join(f"export function t{i}() {{ return run(); }}\n" for i in range(12)),
        encoding="utf-8")
    (tmp_path / "run.ts").write_text("export async function run<T>() { return 1; }\n", encoding="utf-8")
    (tmp_path / "use.ts").write_text(
        "import { run } from './run';\nexport async function live() { const x = await run<string>(); return x; }\n",
        encoding="utf-8")
    project.init_project(tmp_path)
    assert project.callers_page(tmp_path, "run")["callers"][0] == {"caller": "live", "file": "use.ts", "line": 2}


def test_document_limit_keeps_product_code(tmp_path, monkeypatch):
    from memory import lookup

    for name in ("benchmarks/a.py", "tests/test_a.py", "zeta.py"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"def f_{path.stem}():\n    return 1\n", encoding="utf-8")
    project.init_project(tmp_path)
    monkeypatch.setattr(lookup, "MAX_DOCUMENTS", 1)
    with lookup.store.connect(project.db_path(tmp_path)) as conn:
        assert "f zeta" in next(iter(lookup.code_documents(conn, tmp_path)))[3]


def test_a_class_and_method_name_finds_the_method(repo):
    assert {row["caller"] for row in project.callers_page(repo, "Reply.body")["callers"]} == {"typed"}


def test_an_unknown_name_is_an_error_not_zero_callers(repo, capsys, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError

    from memory import mcp_server

    assert cli.main(["callers", "no_such_name", str(repo)]) != 0
    assert "no definition named 'no_such_name'" in capsys.readouterr().err
    monkeypatch.setattr(mcp_server, "_connect", lambda: store.connect(project.db_path(repo)))
    with pytest.raises(ToolError, match="callers are unknown"):
        mcp_server.find_callers("no_such_name")
