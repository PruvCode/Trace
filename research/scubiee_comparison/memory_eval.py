"""Compare TRACE lexical and hybrid memory recall on a local synthetic corpus."""

from contextlib import closing
import json
from pathlib import Path
import statistics
from tempfile import TemporaryDirectory
from time import perf_counter

from memory import episodic, semantic, session_context, store, task_library, transcript

CASES = (
    (
        "Pause delivery when the recipient returns HTTP 429 to respect the provider rate limit.",
        "What do we do when a downstream service says we are sending requests too quickly?",
    ),
    (
        "Rotate signing credentials every thirty days and accept the previous credential for a week.",
        "How often do we replace the key and how long does the old one still work?",
    ),
    (
        "The billing export writes compressed JSON lines so analysts can stream individual records.",
        "Why is each accounting entry available separately while downloading the archive?",
    ),
    (
        "Persist the pagination cursor in SQLite so a restarted collector can resume after an interruption.",
        "How does collection continue from where it left off after the process dies?",
    ),
    (
        "Reject future-dated cookie timestamps because the signer cannot trust clocks running ahead.",
        "Why do credentials apparently issued tomorrow fail validation?",
    ),
    (
        "Set the worker heartbeat to five seconds so the supervisor detects failed processes quickly.",
        "How frequently does a job signal that it is still alive?",
    ),
    (
        "Run schema migrations before placing the service behind the load balancer.",
        "When should database upgrades happen relative to accepting production traffic?",
    ),
    (
        "Evict least recently used entries when the image cache is full.",
        "When the thumbnail directory runs out of room, which items get removed?",
    ),
    (
        "Use exponential backoff with jitter for transient upstream errors to avoid synchronized retries.",
        "How did we prevent all reconnecting clients from waking at the same time?",
    ),
    (
        "Quarantine malformed ingestion batches for support to inspect manually.",
        "Where do incoming dataset records go when the parser cannot understand their format?",
    ),
    (
        "Mask phone numbers before persisting request audit logs.",
        "What did we do to keep customer contact details out of stored activity records?",
    ),
    (
        "Send a multipart request when uploading video files above twenty megabytes.",
        "How are oversized media items sent to the remote server?",
    ),
)
NEGATIVES = ("How do I plant a Japanese maple?", "When was the first violin invented?")


def evaluate():
    with TemporaryDirectory(prefix="trace-memory-eval-") as scratch:
        root = Path(scratch).resolve()
        with closing(store.connect(root / "memory.db")) as conn:
            store.init_schema(conn)
            other_task = task_library.create_task(conn, "Unrelated project task")["id"]
            expected = []
            for index, (finding, query) in enumerate(CASES, 1):
                old = episodic.record_event(conn, type="decision", repo="fixture", payload={"message": query})
                message = transcript.record_message(
                    conn, session_id=f"evidence-{index}", role="user", content=finding, metadata={"incomplete": True}
                )
                event = episodic.record_event(
                    conn,
                    type="decision",
                    repo="fixture",
                    payload={"message": finding, "supersedes": old},
                    evidence=[{"type": "transcript", "message_id": message}],
                    project_root=root,
                )
                hidden = episodic.record_event(
                    conn, type="decision", repo="fixture", task_id=other_task, payload={"message": query}
                )
                expected.append((query, event, {old, hidden}))
            expected.extend((query, None, set()) for query in NEGATIVES)
            semantic.rebuild(conn, root)
            result = {}
            for name, enabled in (("lexical", False), ("hybrid", True)):
                rows = []
                for query, event, forbidden in expected:
                    start = perf_counter()
                    outputs = session_context.search_context(conn, query, limit=3, semantic=enabled)
                    latency = (perf_counter() - start) * 1000
                    events = [row for row in outputs if row["kind"] == "event"]
                    rank = next(
                        (
                            i
                            for i, row in enumerate(outputs, 1)
                            if row["kind"] == "event" and row["id"] == event and row["evidence_refs"]
                        ),
                        None,
                    )
                    rows.append(
                        {
                            "query": query,
                            "expected_id": event,
                            "rank": rank,
                            "false_positive": event is None and bool(outputs),
                            "scope_leak": bool({row["id"] for row in events} & forbidden),
                            "ms": latency,
                            "returned_event_ids": [row["id"] for row in events],
                        }
                    )
                result[name] = {
                    "top_1_with_evidence": sum(row["rank"] == 1 for row in rows),
                    "top_3_with_evidence": sum(row["rank"] is not None for row in rows),
                    "negative_false_positives": sum(row["false_positive"] for row in rows),
                    "scope_leaks": sum(row["scope_leak"] for row in rows),
                    "median_ms": statistics.median(row["ms"] for row in rows),
                    "cases": rows,
                }
            return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
