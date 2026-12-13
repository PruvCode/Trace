"""Offline LongMemEval-S user-turn retrieval. No answers or labels enter TRACE."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from memory import semantic, session_context, store, transcript
from trace_memory.project import init_project

SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"


def evaluate(row, *, vectors):
    # Neutral IDs prevent the benchmark's answer_ prefix from influencing FTS.
    truth = []
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        init_project(root)
        db = root / ".agent-memory/memory.db"
        with closing(store.connect(db)) as conn:
            for index, turns in enumerate(row["haystack_sessions"]):
                sid = f"s{index}"
                for turn in turns:
                    if turn["role"] != "user":
                        continue
                    transcript.record_message(conn, autocommit=False, session_id=sid, role="user",
                                              content=turn["content"])
                    if turn.get("has_answer") and sid not in truth:
                        truth.append(sid)
            conn.commit()
            results = {}

            def measure(name, mode):
                delivered = session_context.search_context(conn, row["question"], limit=20, mode=mode)
                results[name] = list(dict.fromkeys(r["session_id"] for r in delivered))[:10]

            measure("lexical", "lexical")
            measure("auto_unindexed", "auto")
            if vectors:
                indexed = semantic.rebuild(conn, root, transcripts=True)
                if not indexed["transcripts"]:
                    raise ValueError("Missing native transcript vectors")
                # Diagnostic only. Same redacted text and encoder, no retrieval
                # threshold, fusion or delivery budget.
                model = semantic._model("transcript")
                np = model.np
                vectors_by_session = list(conn.execute(
                    "SELECT session_id,vector FROM transcript_messages m JOIN semantic_vectors v "
                    "ON v.key=CAST(m.id AS TEXT) WHERE v.kind='transcript' ORDER BY m.id"
                ))
                matrix = np.frombuffer(b"".join(r[1] for r in vectors_by_session), dtype="<f4")
                scores = matrix.reshape(len(vectors_by_session), -1) @ model.encode([row["question"]])[0]
                results["dense_unfiltered"] = list(dict.fromkeys(
                    vectors_by_session[i][0] for i in np.argsort(-scores, kind="stable")
                ))[:10]
                for mode in ("semantic", "hybrid", "auto"):
                    measure(mode, mode)
            block = session_context.get_session_start_context(db, query=row["question"],
                                                               exclude_session_id="new", max_items=4)
            results["hook"] = list(dict.fromkeys(r["session"] for r in block["items"]))
    return dict(id=row["question_id"], category=row["question_type"], targets=truth, results=results)


def summarize(rows):
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Empty or duplicate question IDs")
    scored = [r for r in rows if "_abs" not in r["id"] and r["targets"]]
    summary = dict(total=len(rows), scored=len(scored), abstentions=sum("_abs" in r["id"] for r in rows))
    for name in rows[0]["results"]:
        counts = {f"any@{k}": sum(bool(set(r["targets"]) & set(r["results"][name][:k])) for r in scored)
                  for k in ((4,) if name == "hook" else (1, 3, 5, 10))}
        summary[name] = dict(counts, empty=sum(not r["results"][name] for r in rows))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--vectors", action="store_true")
    parser.add_argument("--limit", type=int, default=500, choices=range(1, 501), metavar="N")
    args = parser.parse_args()
    with args.dataset.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA256:
            parser.error("Expected the pinned LongMemEval-S cleaned release")
    data = json.loads(args.dataset.read_text(encoding="utf-8"))
    if len(data) != 500:
        parser.error("Expected 500 questions")
    results = []
    with args.output.open("x", encoding="utf-8") as out:
        for row in data[:args.limit]:
            result = evaluate(row, vectors=args.vectors)
            results.append(result)
            print(json.dumps(result), file=out, flush=True)
    print(json.dumps(summarize(results), indent=2))


if __name__ == "__main__":
    main()
