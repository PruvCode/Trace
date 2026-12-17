"""Regression tests for multi-span per-file evidence selection and delivery (Defect 3)."""
from __future__ import annotations

import json
from pathlib import Path

from memory import retrieval_candidates
from trace_memory import project


def test_top_spans_deduplicates_overlapping_and_keeps_distinct_spans():
    cand = retrieval_candidates.RetrievalCandidate(path="service.py")
    cand.add("exact", 1, {"id": "n1", "path": "service.py", "name": "handle_auth", "line": 10, "end_line": 25})
    # Heavily overlapping span -> should be deduped against handle_auth.
    cand.add("lexical_file", 2, {"id": "span:service.py:12-26", "path": "service.py", "name": "service.py", "line": 12, "end_line": 26})
    # Disjoint spans in the same file -> should be retained up to max_spans=3.
    cand.add("lexical_def", 3, {"id": "n2", "path": "service.py", "name": "validate_token", "line": 60, "end_line": 85})
    cand.add("semantic", 4, {"id": "n3", "path": "service.py", "name": "refresh_session", "line": 120, "end_line": 145})
    spans = cand.top_spans(max_spans=3)
    assert len(spans) == 3
    names = [s["name"] for s in spans]
    assert names == ["handle_auth", "validate_token", "refresh_session"]


def test_lookup_delivers_multiple_distinct_spans_from_same_file(tmp_path: Path):
    target = tmp_path / "billing.py"
    lines = ["def helper_zero():\n    return 0\n"]
    lines.append(
        "def calculate_invoice_tax(subtotal, region):\n"
        "    rate = 0.08 if region == 'ca' else 0.05\n"
        "    return subtotal * rate\n"
    )
    lines.extend([f"# filler line {i}\n" for i in range(60)])
    lines.append(
        "def apply_invoice_discount(subtotal, coupon_code):\n"
        "    if coupon_code == 'SAVE20':\n"
        "        return subtotal * 0.8\n"
        "    return subtotal\n"
    )
    target.write_text("".join(lines), encoding="utf-8")

    # Add a second file so cross-file diversity + multi-span delivery are both exercised.
    (tmp_path / "ledger.py").write_text(
        "def record_invoice_entry(total):\n    return {'total': total}\n",
        encoding="utf-8",
    )

    project.init_project(tmp_path)
    out = project.lookup_code(
        tmp_path,
        "How do `calculate_invoice_tax` and `apply_invoice_discount` adjust invoice totals in `billing.py`?",
        scope="all",
        token_budget=2048,
    )
    cards = [json.loads(ln) for ln in out.splitlines() if ln.startswith("{")]
    billing_cards = [c for c in cards if c.get("file") == "billing.py"]
    assert len(billing_cards) >= 2
    line_ranges = {tuple(c.get("lines") or ()) for c in billing_cards}
    assert len(line_ranges) >= 2
