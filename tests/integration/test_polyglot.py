from contextlib import closing
import json

import pytest

from memory import change_impact, store
from trace_memory import project


@pytest.mark.parametrize("ext,body,name", [
    ("py", "def cost(): return 1", "cost"),
    ("js", "export const fee = () => 0", "fee"),
    ("ts", "export function total(): number {return 1}", "total"),
    ("go", "package billing\nfunc ComputeFee() int {return 1}", "ComputeFee"),
    ("rs", "pub fn calculate() -> u32 {1}", "calculate"),
    ("java", "class Invoice { int balance() { return 1; }}", "balance"),
    ("sql", "CREATE TABLE bills (id INTEGER);", "bills"),
    ("md", "## Total Balance\nWrite invoices.\n", "Total Balance"),
    ("c", "int get_total(void) {return 1;}", "get_total"),
    ("cpp", "int add(int x, int y) { return x+y; }", "add"),
])
def test_locate_declaration(tmp_path, ext, body, name):
    path = f"demo.{ext}"
    (tmp_path / path).write_text(body)
    project.init_project(tmp_path)
    data = project.lookup_code(tmp_path, name)
    card = json.loads(next(line for line in data.splitlines() if line.startswith("{")))
    assert card["file"] == path and card["symbol"] == name
    assert name in card["code"]


def test_polyglot_dependency_sources(tmp_path):
    files = {
        "job.go": "package example\nfunc compute() int {return 2}\nfunc run() int { return compute() }",
        "main.rs": "mod util;\nfn example() {}",
        "util.rs": "pub fn helper() {}",
        "api.h": "int sample();",
        "api.c": '#include "api.h"\nint sample() {return 1;}',
        "schema.sql": "CREATE TABLE orders (id INTEGER);",
        "report.sql": "CREATE VIEW recent AS SELECT * FROM orders;",
        "about.md": "# How to run\n\n\x60\x60\x60\n## Hidden\n\x60\x60\x60\n",
    }
    for file, text in files.items():
        (tmp_path / file).write_text(text)
    project.init_project(tmp_path)
    assert project.callers_page(tmp_path, "job.go::compute")["callers"][0]["caller"] == "run"
    assert project.find_definitions(tmp_path, "Hidden") == []
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        for src, dest in [("util.rs", "main.rs"), ("api.h", "api.c"), ("orders", "report.sql")]:
            assert [item["path"] for item in change_impact.query(conn, src)["affected"]] == [dest]


def test_docs_cannot_shadow_code(tmp_path):
    (tmp_path / "entry.py").write_text("class Result: pass")
    (tmp_path / "about.md").write_text("# Result\nInstructions for usage.\n")
    project.init_project(tmp_path)
    assert project.find_definitions(tmp_path, "Result")[0]["file"] == "entry.py"
    assert project.find_definitions(tmp_path, "about.md::Result")[0]["file"] == "about.md"
    assert '"file":"entry.py"' in project.lookup_code(tmp_path, "Result")
    assert '"file":"about.md"' in project.lookup_code(tmp_path, "about.md::Result")


def test_flow_generic_function(tmp_path):
    (tmp_path / "types.js").write_text(
        "// @flow\nexport function wrap<T>(input: T): Array<T> { return [input]; }\n"
    )
    project.init_project(tmp_path)
    assert project.find_definitions(tmp_path, "types.js::wrap")[0]["line"] == 2
