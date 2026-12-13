"""Independent retrieval contracts. No benchmark tasks or gold labels."""
from contextlib import closing
import json

import pytest

from memory import lookup, search_routing, semantic, source_files, store
from trace_memory import project


def cards(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


@pytest.mark.parametrize("text", [
    '**Request**: find the method that records "overdue" payments.',
    '### Parsing\n* Convert grams to ounces\n* Preserve the units',
    'Map an integer to std::string and format it as "x: y".',
    'Given x * y, where is the empty result handled?',
    'Why does the label say "round up" after conversion?',
    '## Summary\n**Output:** Display an error when the door opens AND the alarm is armed.',
])
def test_description_routing(text):
    parsed = search_routing.parse(text)
    assert not parsed.literal and search_routing.should_embed(parsed)


@pytest.mark.parametrize("text", [
    'ready AND waiting', '"ready now" OR future', 'ready NOT waiting', 'symbol:waiting',
    '"waiting room"', 'wait*', 'room AND\nwait*',
])
def test_explicit_search_syntax(text):
    parsed = search_routing.parse(text, file="src/door.py")
    assert parsed.literal and parsed.file == "src/door.py" and not search_routing.should_embed(parsed)


def test_prefix_requires_a_complete_token_after_long_punctuation():
    punctuation = "-" * search_routing.MAX_CODE_QUERY
    assert not search_routing.parse(f"{punctuation} wait*ing").literal
    assert not search_routing.parse("find (wait*) here").literal
    assert search_routing.parse(f"{punctuation}\tqueue.retry-*\nnext").literal


def test_heading_case_and_long_descriptions(tmp_path):
    (tmp_path / "meter.py").write_text("def measure_rainfall(): return 42\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    text = "## Rain gauge\n**Input**: Fresh Measurements. Finally Return Output. " + (
        "Record each observation after the collector closes. " * 80
    ) + "Find measure_rainfall in meter.py"
    assert lookup._anchors(text) == []
    assert cards(project.lookup_code(tmp_path, text))[0]["symbol"] == "measure_rainfall"
    assert not cards(project.lookup_code(tmp_path, text, file="meter.py", mode="exact"))[0].get("symbol")
    with pytest.raises(ValueError):
        project.lookup_code(tmp_path, "x" * (search_routing.MAX_CODE_QUERY + 1))
    with pytest.raises(ValueError):
        project.lookup_code(tmp_path, symbols=["x"*513])
    assert cards(project.lookup_code(tmp_path, "Which module calculates eclipse trajectories?")) == [{"status": "not_found"}]


def test_large_file_spans_nested_and_scope(tmp_path):
    prefix = "# rain\n" * 40000
    code = "class Sky:\n    def log(self):\n        def record_rainfall():\n            return 'drizzle'\n        return record_rainfall()\n"
    path = tmp_path / "gauge.py"
    path.write_text(prefix + code)
    (tmp_path / "test_gauge.py").write_text("def record_rainfall(): return 'drizzle'\n")
    (tmp_path / "oversize.py").write_bytes(b"#" * (source_files.MAX_FILE_BYTES + 1) + b"\ndef hidden(): pass\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    item = cards(project.lookup_code(tmp_path, "find rainfall drizzle"))[0]
    assert item["file"] == "gauge.py" and item["symbol"] == "record_rainfall"
    assert item["lines"] == [40003, 40004]
    assert project.find_definitions(tmp_path, "hidden") == []
    assert cards(project.lookup_code(tmp_path, "find rainfall drizzle", scope="tests"))[0]["file"] == "test_gauge.py"
    assert cards(project.lookup_code(tmp_path, "gauge.py::record_rainfall"))[0]["lines"] == item["lines"]
    path.write_text(prefix + "def replacement(): pass\n")
    assert cards(project.lookup_code(tmp_path, "find rainfall drizzle")) == [{"status": "not_found"}]


@pytest.fixture
def encoder(monkeypatch):
    np = pytest.importorskip("numpy")

    class Encoder:
        def encode(self, texts):
            matrix = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for i, text in enumerate(texts):
                matrix[i, int("copper" in text)] = 1
            return matrix

    model = Encoder()
    model.np = np
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/unused")
    monkeypatch.delenv("TRACE_CODE_MODEL_DIR", raising=False)
    monkeypatch.setattr(semantic, "_model", lambda kind: model)
    return model


def test_cache_scope_and_project_boundaries(tmp_path, encoder):
    query = "## Notes\n**Description**: find the function measuring copper wire. " * 14
    for name in ("north", "south"):
        root = tmp_path / name
        root.mkdir()
        (root / "line.py").write_text(f"def {name}(): return 'copper'\n")
        (root / "test_line.py").write_text("def fake(): return 'copper'\n")
        project.init_project(root)
        project.index_semantics(root)
        assert cards(project.lookup_code(root, query))[0]["symbol"] == name
        assert cards(project.lookup_code(root, query, scope="tests"))[0]["symbol"] == "fake"
        assert cards(project.lookup_code(root, query, file="absent.py")) == [{"status": "not_found"}]
        with closing(store.connect(project.db_path(root))) as writer:
            writer.execute("DELETE FROM semantic_vectors WHERE kind='code'")
            writer.commit()
        assert "lexical" in project.lookup_code(root, query)


def test_code_matrix_skips_invalid_and_stale_rows(tmp_path, encoder):
    path = tmp_path / "device.py"
    path.write_text("def probe(): return 'copper'\n")
    project.init_project(tmp_path)
    project.index_semantics(tmp_path)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        def probe():
            return semantic._rank(conn, "measure copper", "code")[0]
        assert probe()
        with closing(store.connect(project.db_path(tmp_path))) as writer:
            writer.execute("UPDATE semantic_vectors SET vector=x'01'")
            writer.commit()
        assert not probe()
        project.index_semantics(tmp_path)
        assert probe()
        path.write_text("def probe(): return 'tin'\n")
        project.ensure_structural_memory(tmp_path)
        assert not probe()


def test_adaptive_query_dependent_routing_paths(tmp_path, encoder):
    (tmp_path / "alpha.py").write_text(
        "def parse_copper_packet(): return 'copper a'\n"
        "def decode_copper_stream(): return 'copper b'\n"
        "def exact_sentinel(): return 'tin'\n",
        encoding="utf-8",
    )
    (tmp_path / "beta.py").write_text(
        "def serialize_ledger(): return 'ledger'\n",
        encoding="utf-8",
    )
    project.init_project(tmp_path)
    project.index_semantics(tmp_path)

    # 1. Exact symbol -> structural exact lookup
    exact_out = project.lookup_code(tmp_path, "exact_sentinel")
    assert "Search mode:" not in exact_out
    assert cards(exact_out)[0]["symbol"] == "exact_sentinel"

    # 2. Short keyword query -> fast lexical (zero semantic call)
    short_out = project.lookup_code(tmp_path, "serialize ledger")
    assert "Search mode: lexical." in short_out
    assert cards(short_out)[0]["symbol"] == "serialize_ledger"

    # 3. Detailed prose with <3 close semantic hits -> adaptive hybrid fusion
    detailed_q = " ".join(["describe the routine parsing the copper payload wire format"] * 6)
    sparse_out = project.lookup_code(tmp_path, detailed_q)
    assert "Search mode: hybrid." in sparse_out
    assert {c["symbol"] for c in cards(sparse_out)} & {"parse_copper_packet", "decode_copper_stream"}

    # 4. Detailed prose with >=3 close semantic hits -> semantic-first
    (tmp_path / "gamma.py").write_text("def verify_copper_frame(): return 'copper c'\n", encoding="utf-8")
    project.index_semantics(tmp_path)
    dense_out = project.lookup_code(tmp_path, detailed_q)
    assert "Search mode: semantic." in dense_out

    # 5. Scoped literal query -> preserves literal and file scope
    scoped_out = project.lookup_code(tmp_path, "copper AND packet", file="beta.py")
    assert "Search mode: lexical (literal query)." in scoped_out
    assert cards(scoped_out) == [{"status": "not_found"}]
