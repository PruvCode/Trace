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


def test_named_service_needs_evidence_in_selected_scope(root):
    (root / "notifications.py").write_text("def send_notification(): return True\n")
    (root / "test_messaging.py").write_text("def send_Orchid_notification(): return False\n")
    project.index_lookup(root)
    query = "How does Orchid send a notification?"
    assert first(root, query) == {"status": "not_found"}
    assert first(root, query, scope="tests")["symbol"] == "send_Orchid_notification"
    assert first(root, query, scope="all", file="notifications.py") == {"status": "not_found"}
    assert first(root, "Send a notification")["symbol"] == "send_notification"


def test_competing_size_declarations(root):
    (root / "records.py").write_text(
        "def getMessageSize(msg): return len(msg)\n"
        "def upload_message(msg): return msg\n"
        "def resize32(buf): return buf\n"
        "def resize64(buf): return buf\n"
    )
    project.index_lookup(root)
    assert first(root, "Total number of bytes in a message")["symbol"] == "getMessageSize"
    assert first(root, "resize a 64 bit buffer")["symbol"] == "resize64"


def test_hybrid_retains_both_channel_leaders(monkeypatch):
    from memory import semantic

    lexical = [{"id": i} for i in (1, 3, 4, 5, 6)]
    dense = [{"id": i} for i in (2, 3, 4, 5, 6)]
    monkeypatch.setattr(semantic, "_rank", lambda *args, **kwargs: (dense, "hybrid"))
    ranked, _ = semantic.rank_code(None, "natural question", lexical, "code")
    assert [r["id"] for r in ranked[:3]] == [3, 1, 2]
    assert len(set(r["id"] for r in ranked)) == 6
    assert semantic.rank_code(None, "natural question", lexical, "code", vector_only=True)[0] == dense
