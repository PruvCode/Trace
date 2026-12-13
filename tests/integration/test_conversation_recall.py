"""Native conversation recall, using disposable projects only."""
from contextlib import closing

from memory import session_context, store, transcript


def test_weak_matches_survive_a_missing_model_and_inflected_words(tmp_path):
    with closing(store.connect(tmp_path / "db")) as conn:
        store.init_schema(conn)
        transcript.record_message(conn, session_id="a", role="user",
                                  content="I graduated with a degree in physics.")
        for query in ("What degree did I graduate with?", "Earlier: which degree in physics did I receive?"):
            assert session_context.search_context(conn, query)[0]["session_id"] == "a"
        assert not session_context.search_context(conn, '"graduate"')
        assert not session_context.search_context(conn, 'graduate AND physics')
        assert not session_context.search_context(conn, 'Where is the purple CSS grid?')
