"""Optional local cross-encoder precision refinement (Phase 5).

A joint query–evidence scorer (cross-encoder/ms-marco-MiniLM-L-6-v2,
Apache-2.0, revision 233902d2) refines the top of the deterministic
engineering ranking for complex engineering queries only. It is never
mandatory: without verified local assets (``TRACE_CROSS_ENCODER_DIR``)
or on any failure, ranking falls back to the deterministic ranker
unchanged. No code ever leaves the machine; no remote code is executed.

Adoption evidence (development subset, repository-disjoint split):
hybrid fusion improved MRR 0.150 -> 0.237 and Recall@1 0.048 -> 0.111
over the frozen deterministic ranker at depth 20. See
research/engineering_retrieval/PHASE_5_MODEL_EVALUATION.md.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import os
from pathlib import Path

MODEL_FILES = {
    "onnx/model_quint8_avx2.onnx": "c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
MAX_SEQ = 512
DEFAULT_DEPTH = 20
DEFAULT_WEIGHT = 0.35


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def configured_root() -> Path | None:
    folder = os.environ.get("TRACE_CROSS_ENCODER_DIR")
    if not folder:
        return None
    from .local_directory import local_directory

    try:
        root = local_directory(folder)
    except (OSError, ValueError, RuntimeError):
        return None
    return root if root.is_dir() else None


def assets_verified(root: Path) -> bool:
    return all(
        (root / name).is_file() and _digest(root / name) == expected
        for name, expected in MODEL_FILES.items()
    )


@lru_cache(maxsize=1)
def _open_model(root: str):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    root_path = Path(root)
    options = ort.SessionOptions()
    try:
        threads = int(os.environ.get("TRACE_EMBED_THREADS", "4"))
    except ValueError:
        threads = 4
    options.intra_op_num_threads = max(1, min(4, threads, os.cpu_count() or 1))
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(root_path / "onnx" / "model_quint8_avx2.onnx"), options,
        providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(root_path / "tokenizer.json"))
    return tokenizer, session


def available() -> bool:
    root = configured_root()
    if root is None:
        return False
    try:
        return assets_verified(root)
    except OSError:
        return False


def depth_and_weight() -> tuple[int, float]:
    try:
        depth = int(os.environ.get("TRACE_CROSS_ENCODER_DEPTH", str(DEFAULT_DEPTH)))
    except ValueError:
        depth = DEFAULT_DEPTH
    try:
        weight = float(os.environ.get("TRACE_CROSS_ENCODER_WEIGHT", str(DEFAULT_WEIGHT)))
    except ValueError:
        weight = DEFAULT_WEIGHT
    return max(1, min(50, depth)), max(0.0, min(0.8, weight))


def _truncate_doc(tokenizer, query: str, doc: str) -> str:
    enc = tokenizer.encode(query, doc)
    if len(enc.ids) <= MAX_SEQ:
        return doc
    qlen = len(tokenizer.encode(query).ids)
    keep = max(16, MAX_SEQ - qlen - 3)
    doc_ids = [t for t, ty in zip(enc.ids, enc.type_ids) if ty == 1][:keep]
    return tokenizer.decode(doc_ids)


def score_pairs(pairs) -> list[float]:
    """Logits for (query, doc) pairs. Raises on unavailable/broken model."""
    root = configured_root()
    if root is None or not assets_verified(root):
        raise ValueError("cross-encoder assets unavailable")
    import numpy as np

    tokenizer, session = _open_model(str(root))
    encoded = []
    for query, doc in pairs:
        doc = _truncate_doc(tokenizer, query, doc)
        enc = tokenizer.encode(query, doc)
        encoded.append((enc.ids, enc.type_ids, enc.attention_mask))
    if not encoded:
        return []
    maxlen = max(len(e[0]) for e in encoded)
    input_ids = np.zeros((len(encoded), maxlen), dtype=np.int64)
    type_ids = np.zeros((len(encoded), maxlen), dtype=np.int64)
    attention = np.zeros((len(encoded), maxlen), dtype=np.int64)
    for i, (ids, types, mask) in enumerate(encoded):
        input_ids[i, :len(ids)] = ids
        type_ids[i, :len(types)] = types
        attention[i, :len(mask)] = mask
    out = session.run(None, {"input_ids": input_ids, "attention_mask": attention,
                             "token_type_ids": type_ids})[0]
    return [float(v) for v in out[:, 0]]


def fuse(det_ordered, cross_scores: dict, weight: float, depth: int):
    """RRF fusion of deterministic order with cross-encoder order (top depth)."""
    head = list(det_ordered[:depth])
    tail = list(det_ordered[depth:])
    det_rank = {p: i + 1 for i, p in enumerate(head)}
    cross_sorted = sorted((p for p in head if p in cross_scores),
                          key=lambda p: -cross_scores[p])
    cross_rank = {p: i + 1 for i, p in enumerate(cross_sorted)}
    def score(p):
        return ((1.0 - weight) / (60 + det_rank[p])
                + weight / (60 + cross_rank.get(p, depth + 1)))
    return sorted(head, key=lambda p: (-score(p), det_rank[p])) + tail
