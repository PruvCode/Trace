from contextlib import closing
import json

import pytest

from memory import lookup, store
from trace_memory import cli, project


def cards(text):
    assert len(text) <= lookup.MAX_CHARS
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


@pytest.fixture
def repo(tmp_path):
    for name, content in {
        "invoice.py": "from math_ops import net\ndef calculate(total):\n    return net(total)\n",
        "math_ops.py": "def net(total):\n    return total - 1\n",
        "views.py": "from invoice import calculate\ndef preview(amount):\n    return calculate(amount)\n",
        "test_demo.py": "from invoice import calculate\ndef sample():\n    return calculate(5)\n",
        "other.py": "def preview(amount):\n    return amount\n",
        "policy.py": "SESSION_TTL_SECONDS = 1800\n",
        "aging.py": "from jobs import JOB_TTL_SECONDS\ndef valid_session(age): return age < JOB_TTL_SECONDS\n",
        "jobs.py": "JOB_TTL_SECONDS = 300\n",
    }.items():
        (tmp_path / name).write_text(content)
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def test_definition_both_directions_and_actual_sites(repo):
    card, = cards(project.lookup_code(repo, "calculate"))
    caller, callee = card["related"]
    assert caller["site"] == ["views.py", 3, "return calculate(amount)"]
    assert caller["role"] == "caller" and caller["code"].startswith("def preview")
    assert callee["site"] == ["invoice.py", 3, "return net(total)"]
    assert callee["role"] == "callee" and callee["code"].startswith("def net")
    assert "related" not in cards(project.lookup_code(repo, "calculate", file="invoice.py"))[0]


def test_edit_ranks_caller_and_dependency_without_writing(repo, capsys):
    original = (repo / "views.py").read_bytes()
    assert cli.main(["lookup", "calculate", "--edit", "Fix the caller of calculate", "--project", str(repo)]) == 0
    rows = cards(capsys.readouterr().out)
    assert rows[0]["file"] == "views.py"
    assert rows[0]["reasons"][0] == "caller of calculate"
    assert rows[0]["status"] == "suggested"
    assert {r["file"] for r in rows} == {"views.py", "invoice.py", "math_ops.py"}
    assert (repo / "views.py").read_bytes() == original
    rows = cards(project.lookup_code(repo, symbols=["calculate"], edit_task="Adjust net in math_ops.py"))
    assert rows[0]["file"] == "math_ops.py"
    assert rows[0]["related"][0]["site"][0] == "invoice.py"


def test_edit_conservative_scope_and_uncertainty(repo):
    result = cards(project.lookup_code(repo, "preview", edit_task="Change preview"))
    assert result[0]["status"] == "ambiguous"
    assert len(result) >= 2
    assert cards(project.lookup_code(repo, symbols=["sample"], edit_task="change sample")) == [{"status": "not_found"}]
    assert cards(project.lookup_code(repo, "bogus", mode="exact", edit_task="change preview")) == [{"status": "not_found"}]
    scoped = cards(project.lookup_code(repo, "calculate", edit_task="Change views.py", file="invoice.py"))
    assert len(scoped) == 1 and "related" not in scoped[0]
    assert cards(project.lookup_code(repo, "calculate", scope="all", edit_task="change test_demo.py"))[0]["symbol"] == "sample"
    with pytest.raises(ValueError):
        project.lookup_code(repo, edit_task=" ")


def test_edit_stale_neighbor_never_suggested(repo):
    (repo / "views.py").write_text("def preview(): return 'changed'\n")
    with closing(store.connect(project.db_path(repo))) as conn:
        result = lookup.lookup(conn, repo, query="calculate", edit_task="Fix the caller in views.py")
    assert "views.py" not in result and "changed" not in result


def test_edit_without_a_seed_and_identifier_paraphrase(repo):
    for query in ("", "session_lifetime", "sessionLifetime"):
        result = cards(project.lookup_code(repo, query, edit_task="Increase session lifetime", mode="lexical"))
        assert result[0]["symbol"] == "SESSION_TTL_SECONDS"


def test_file_names_in_edit_instructions_and_explicit_scope(repo):
    result = cards(project.lookup_code(repo, edit_task="Coordinate jobs.py and views.py"))
    assert {"jobs.py", "views.py"} <= {r["file"] for r in result}
    restricted = cards(project.lookup_code(repo, "invoice.py", edit_task="Adjust jobs.py and invoice.py"))
    assert {r["file"] for r in restricted} == {"invoice.py"}
    assert "related" not in restricted[0]


def test_separate_unlinked_contract_files(repo):
    result = cards(project.lookup_code(repo, "calculate", edit_task="Align calculate and JOB_TTL_SECONDS"))
    assert {"invoice.py", "jobs.py"} <= {r["file"] for r in result}


def test_shadowed_dependency_distinguishes_real_call_and_alternative(repo):
    alternate = repo / "pricing.py"
    alternate.write_text("def net(total):\n    return round(total * 0.8)\n")
    (repo / "test_math.py").write_text("def net(total): return 0\n")
    result = cards(project.lookup_code(repo, "calculate"))[0]
    dependency = next(edge for edge in result["related"] if edge["role"] == "callee")
    assert dependency["file"] == "math_ops.py"
    other, = dependency["same_name_not_called_here"]
    assert other["file"] == "pricing.py" and "round" in other["code"]
    assert result["callees"] == [["net", "math_ops.py", 1, 3]]
    with closing(store.connect(project.db_path(repo))) as conn:
        alternate.write_text("def net(value): return 'new content'\n")
        stale = lookup.lookup(conn, repo, query="calculate")
        assert "pricing.py" not in stale and "new content" not in stale


def test_joint_edits_preserve_unrelated_format(repo):
    (repo / "box.py").write_text("def box(data): return {'value': data}\n")
    (repo / "unbox.py").write_text("def unbox(data): return data['value']\n")
    (repo / "audit.py").write_text("def audit(data): return {'value': data}\n")
    project.index_lookup(repo)
    task = "Update boxing and unboxing to store a label. Leave the audit format alone."
    rows = cards(project.lookup_code(repo, "record_format", edit_task=task, mode="lexical"))
    assert set(rows[0]["review_together"]) == {"box.py", "unbox.py"}
    assert {r["file"] for r in rows[:2]} == {"box.py", "unbox.py"}
    assert cards(project.lookup_code(repo, "audit", edit_task="Do not edit audit.py"))[0]["status"] == "not_found"


def test_joint_edit_keeps_qualified_restrictions(repo):
    results = cards(project.lookup_code(repo, "calculate", file="invoice.py", edit_task="Change preview and net"))
    assert len(results) == 1 and results[0]["file"] == "invoice.py"
    assert "review_together" not in results[0]


def test_field_contract_finds_reader_without_an_import(repo):
    (repo / "emit.py").write_text("def emit(n): return {'quantity': n}\n")
    (repo / "consume.py").write_text("def consume(obj): return obj.get('quantity', 0)\n")
    (repo / "duplicate.py").write_text("def duplicate(x): return {'quantity': x}\n")
    (repo / "test_decode.py").write_text("def check(obj): return obj['quantity']\n")
    project.index_lookup(repo)
    task = "Change the record format in emit"
    results = cards(project.lookup_code(repo, "emit", edit_task=task))
    assert set(results[0]["review_together"]) == {"emit.py", "consume.py"}
    assert "quantity" in results[0]["peer_context"][0]["excerpt"]
    assert "possible field contract" in str(results)
    assert "test_decode" not in str(results)
    (repo / "consume.py").write_text("def consume(obj): return obj['something_else']\n")
    with closing(store.connect(project.db_path(repo))) as conn:
        assert "consume.py" not in lookup.lookup(conn, repo, query="emit", edit_task=task)
