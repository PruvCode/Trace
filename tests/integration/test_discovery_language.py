"""Questions and deliberately misleading one-word matches for offline lookup."""
import json

import pytest

from trace_memory import project


@pytest.fixture
def root(tmp_path):
    (tmp_path / "workers.py").write_text(
        "def flush(state):\n    return state.persist_config()\n"
        "def dispatch(job):\n    return job.retry_count < job.max_retries\n"
        "def encodePayload(): return 0\n"
        "def validateSignature(): return True\n"
        "def evict_cache(): return 1\n"
        "def fetch_record(): return 2\n"
        "def parse_records(): return 3\n"
        "def invalidate_session(): return 4\n"
        "def load_config(): return 5\n"
    )
    (tmp_path / "decoys.py").write_text(
        "def configuration_screen(): return 'configuration'\n"
        "def display_errors(): return 'repeated errors'\n"
        "def serialize_request(): return 'serialize'\n"
        "def signature_style(): return 'signatures'\n"
        "def cache_usage(): return 1\n"
        "def search_history(): return 2\n"
        "def webhook_adapter(): return 3\n"
    )
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def first(root, query, **kwargs):
    result = project.lookup_code(root, query, mode="lexical", **kwargs)
    return next(json.loads(line) for line in result.splitlines() if line.startswith("{"))


@pytest.mark.parametrize(("query", "symbol"), [
    ("Where are we saving configuration?", "flush"),
    ("where do we stop trying after repeated errors?", "dispatch"),
    ("Which routine serializes the payload?", "encodePayload"),
    ("What's responsible for verifying signatures?", "validateSignature"),
    ("Where are cache entries evicted?", "evict_cache"),
    ("How can I retrieve a record?", "fetch_record"),
    ("Who reads the configuration?", "load_config"),
    ("How is a session invalidated?", "invalidate_session"),
])
def test_paraphrases_prefer_two_independent_concepts(root, query, symbol):
    assert first(root, query).get("symbol") == symbol


@pytest.mark.parametrize("query", [
    "Where is the Aurora webhook adapter?",
    "Where are we saving geothermal readings for the city?",
    "How do I position a purple CSS grid?",
    "Where is the function named missing_relay?",
])
def test_unsupported_context_is_not_a_match(root, query):
    assert first(root, query) == {"status": "not_found"}


def test_paraphrase_scope_syntax_and_deleted_source(root):
    question = "Where are we saving configuration?"
    assert first(root, question, file="decoys.py").get("symbol") != "flush"
    assert first(root, "saving AND configuration").get("symbol") != "flush"
    assert first(root, '"saving configuration"').get("symbol") != "flush"
    (root / "workers.py").unlink()
    assert first(root, question).get("symbol") != "flush"
