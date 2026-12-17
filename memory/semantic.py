"""Optional offline MiniLM retrieval over derived vectors in the project database."""

from functools import lru_cache
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from threading import Lock

from memory import episodic, lookup, redact, search_routing, store, transcript


@dataclass(frozen=True)
class ModelSpec:
    version: str
    dimension: int
    model_path: str
    model_digest: str
    tokenizer_digest: str
    query_prefix: str = ""


MINILM = ModelSpec(
    "minilm-1110a24-format-1",
    384,
    "model_quint8_avx2.onnx",
    "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
    "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
)
CODERANK = ModelSpec(
    "coderank-151669b-format-1",
    768,
    "onnx/model.onnx",
    "a5454ae55b5ee6888b8f59f30c645c9da1c6ac887627b84dc62b30064bce9546",
    "91f1def9b9391fdabe028cd3f3fcc4efd34e5d1f08c3bf2de513ebb5911a1854",
    "Represent this query for searching relevant code: ",
)
MAX_DOCUMENTS = 10_000
MIN_SIMILARITY = {"code": 0.23, "event": 0.34}
_EVENT_ROWS = (
    "SELECT e.* FROM events e WHERE e.task_id IS NULL AND e.source <> 'capture' "
    "AND e.type IN ('decision','investigation','observation','attempt') "
    "AND e.id NOT IN (SELECT value FROM json_each(?))"
)


def _stage_verified_asset(folder: Path, name: str, expected: str, limit: int, staged: Path) -> Path:
    destination = staged / Path(name).name
    digest = hashlib.sha256()
    try:
        source = (folder / name).resolve(strict=True)
        if not source.is_relative_to(folder):
            raise ValueError(f"Semantic model file must be inside the configured directory: {name}.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(source, flags), "rb") as asset:
            info = os.fstat(asset.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise ValueError(f"Invalid semantic model file: {name}.")
            with destination.open("xb") as verified:
                count = 0
                while block := asset.read(1024 * 1024):
                    count += len(block)
                    if count > limit:
                        raise ValueError(f"Semantic model file is too large: {name}.")
                    digest.update(block)
                    verified.write(block)
    except OSError as exc:
        raise ValueError(f"Cannot read local semantic model file: {name}.") from exc
    if digest.hexdigest() != expected:
        raise ValueError(f"Local semantic model file failed checksum verification: {name}.")
    return destination


class LocalModel:
    def __init__(self, folder: Path, spec: ModelSpec):
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ValueError("Install TRACE with the semantic extra to use local embeddings.") from exc

        self.np = np
        self.spec = spec
        options = ort.SessionOptions()
        try:
            threads = int(os.environ.get("TRACE_EMBED_THREADS", "4"))
        except ValueError as exc:
            raise ValueError("TRACE_EMBED_THREADS must be an integer from 1 to 8") from exc
        if not 1 <= threads <= 8:
            raise ValueError("TRACE_EMBED_THREADS must be an integer from 1 to 8")
        options.intra_op_num_threads = min(os.cpu_count() or 1, threads)
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.inter_op_num_threads = 1
        with TemporaryDirectory(prefix="trace-model-") as directory:
            staged = Path(directory)
            tokenizer = _stage_verified_asset(folder, "tokenizer.json", spec.tokenizer_digest, 4 << 20, staged)
            graph = _stage_verified_asset(folder, spec.model_path, spec.model_digest, 600 << 20, staged)
            self.tokenizer = Tokenizer.from_file(str(tokenizer))
            self.session = ort.InferenceSession(str(graph), options, providers=["CPUExecutionProvider"])
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        self.inputs = {entry.name for entry in self.session.get_inputs()}

    def encode(self, texts):
        return self._encode_tokens(self.tokenizer.encode_batch(texts))

    def encode_code(self, texts):
        """Share identical CodeRank inputs, including truncation, across documents."""
        # Keep the original MiniLM batches: its quantization depends on batch peers.
        unique = {}
        positions = []
        for text in texts:
            tokens = self.tokenizer.encode(text)
            ids = tuple(tokens.ids)
            positions.append(ids)
            unique.setdefault(ids, tokens)
        ordered = sorted(unique, key=len)
        vectors = {}
        for start in range(0, len(ordered), 32):
            batch = ordered[start:start + 32]
            # Right padding with ID zero matches the pinned tokenizer settings.
            tokens = [unique.pop(key) for key in batch]
            for token in tokens:
                token.pad(len(batch[-1]))
            encoded = self._encode_tokens(tokens)
            vectors.update(zip(batch, encoded, strict=True))
        return (vectors[key] for key in positions)

    def _encode_tokens(self, tokens):
        np = self.np
        arrays = {
            "input_ids": np.array([token.ids for token in tokens], dtype="int64"),
            "attention_mask": np.array([token.attention_mask for token in tokens], dtype="int64"),
            "token_type_ids": np.array([token.type_ids for token in tokens], dtype="int64"),
        }
        fed = {name: value for name, value in arrays.items() if name in self.inputs}
        if self.spec == CODERANK:
            pooled = self.session.run(["sentence_embedding"], fed)[0].astype("<f4")
        else:
            hidden = self.session.run(["last_hidden_state"], fed)[0]
            pooled = (hidden * arrays["attention_mask"][..., None]).sum(axis=1).astype("<f4")
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError("Local embedding model produced an invalid vector.")
        return pooled / norms


@lru_cache(maxsize=2)
def _open_model(folder, spec):
    return LocalModel(folder, spec)


def _spec(kind):
    if kind == "code" and (code_folder := os.environ.get("TRACE_CODE_MODEL_DIR")):
        return CODERANK, code_folder
    return MINILM, os.environ.get("TRACE_SEMANTIC_MODEL_DIR")


def _model(kind):
    spec, folder = _spec(kind)
    if not folder:
        raise ValueError("Set TRACE_SEMANTIC_MODEL_DIR to the verified model files.")
    directory = Path(folder).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError("The configured semantic model directory does not exist.")
    return _open_model(directory, spec)


def _table_exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='semantic_vectors'").fetchone()


def _scope(conn):
    return json.dumps(list(episodic.superseded_map(conn)))


def _event_documents(conn):
    from memory.session_context import _finding_text, _is_captured_tool_activity

    for row in conn.execute(_EVENT_ROWS + " ORDER BY e.id DESC LIMIT ?", (_scope(conn), MAX_DOCUMENTS)):
        payload = json.loads(row["payload"])
        if not _is_captured_tool_activity(payload) and (finding := _finding_text(payload)):
            # The uncased tokenizer already splits underscores but loses camel-case boundaries.
            aliases = " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word)
                               for word in re.findall(r"\b[a-zA-Z]*[a-z][A-Z][a-zA-Z]*\b", finding[:1800]))
            body = (finding[:1800] + " " + aliases[:256]).strip()
            yield "event", str(row["id"]), row["timestamp"], redact.redact_text(body)


def _code_version(spec):
    # Code vectors now embed the declaration and source. The first line of
    # the FTS document contains searchable name and path metadata only.
    return spec.version + "-source-v2"


def _conversation_rows(conn, *, indexed=False, exclude_session=None):
    # Re-apply scope at read time. A session can be bound to a task or
    # linked to retired evidence after the last index build.
    clauses = ["tm.role IN ('user','assistant')"]
    args = []
    if store.has_session_bindings(conn):
        clauses.append(transcript._UNASSIGNED_SESSION)
    if exclude_session is not None:
        clauses.append("tm.session_id <> ?")
        args.append(exclude_session)
    retired = _scope(conn)
    if retired != "[]" and store.has_evidence_schema(conn):
        clauses.append(transcript._ACTIVE_EVIDENCE)
        args.extend([retired, retired])
    join = extra = ""
    if indexed:
        extra = ", v.vector, v.digest"
        join = (" JOIN semantic_vectors v ON v.kind='transcript' AND v.key=CAST(tm.id AS TEXT)"
                " AND v.stamp=tm.timestamp AND v.model=?")
        args.insert(0, MINILM.version)
    return conn.execute(
        f"SELECT tm.*{extra} FROM transcript_messages tm{join} WHERE " + " AND ".join(clauses)
        + " ORDER BY tm.id DESC LIMIT ?", (*args, MAX_DOCUMENTS),
    )


def _conversation_documents(conn):
    from memory.session_context import _usable_message

    for row in _conversation_rows(conn):
        msg = transcript._row_to_message(row)
        if _usable_message(conn, msg):
            yield "transcript", str(msg.id), msg.timestamp, redact.redact_text(msg.content)


def rebuild(conn, project, *, transcripts=False):
    """Reuse unchanged vectors and publish the derived index in one transaction."""
    project = project.resolve()
    version = conn.execute("PRAGMA data_version").fetchone()[0]
    existing = (
        {
            (row["kind"], row["key"]): dict(row)
            for row in conn.execute(
                "SELECT kind,key,stamp,digest,model,vector FROM semantic_vectors",
            )
        }
        if _table_exists(conn)
        else {}
    )
    reusable = set()
    if existing and lookup.has_document_digests(conn) and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='code_lookup_fts' AND sql LIKE '%contentless_delete=1%'"
    ).fetchone():
        spec, _ = _spec("code")
        reusable = {(key, stamp) for key, stamp, digest in conn.execute(
                        "SELECT node,stamp,digest FROM code_lookup_documents"
                    )
                    if (old := existing.get(("code", key))) and old["stamp"] == stamp
                    and old["digest"] == digest and old["model"] == _code_version(spec) and isinstance(old["vector"], bytes)
                    and len(old["vector"]) == spec.dimension * 4}
    code_documents = list(lookup.code_documents(conn, project, reusable=reusable))
    documents = [("code", key, stamp, body) for key, stamp, _, body in code_documents]
    documents.extend(_event_documents(conn))
    if transcripts:
        documents.extend(_conversation_documents(conn))
    rows = []
    pending = {"code": [], "event": [], "transcript": []}
    for kind, key, stamp, body in documents:
        spec, _ = _spec(kind)
        old = existing.get((kind, key))
        digest = old["digest"] if body is None else hashlib.sha256(body.encode()).hexdigest()
        model_version = _code_version(spec) if kind == "code" else spec.version
        metadata = (kind, key, stamp, digest, model_version)
        if (
            old
            and old["digest"] == digest
            and old["model"] == model_version
            and isinstance(old["vector"], bytes)
            and len(old["vector"]) == spec.dimension * 4
        ):
            rows.append((*metadata, old["vector"]))
        else:
            pending[kind].append((metadata, body.partition("\n")[2] if kind == "code" else body))
    for kind, changed in pending.items():
        if not changed:
            continue
        model = _model(kind)
        # Similar-length sequences waste less padding. Keep event order stable
        # because dynamic quantization can change the ranking of small batches.
        if kind == "code" and getattr(model, "spec", None) == CODERANK:
            vectors = model.encode_code(body for _, body in changed)
            for (metadata, _), vector in zip(changed, vectors, strict=True):
                rows.append((*metadata, vector.tobytes()))
            continue
        if kind == "code":
            changed.sort(key=lambda item: len(item[1]))
        for start in range(0, len(changed), 32):
            batch = changed[start : start + 32]
            vectors = model.encode([body for _, body in batch])
            for (metadata, _), vector in zip(batch, vectors, strict=True):
                rows.append((*metadata, vector.tobytes()))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("PRAGMA data_version").fetchone()[0] != version:
            raise ValueError("Project memory changed during embedding. Retry semantic indexing.")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS semantic_vectors(
                kind TEXT NOT NULL, key TEXT NOT NULL, stamp TEXT NOT NULL, digest TEXT NOT NULL,
                model TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(kind,key)
            )
        """)
        remaining = {(row[0], row[1]) for row in rows}
        conn.executemany("DELETE FROM semantic_vectors WHERE kind=? AND key=?", existing.keys() - remaining)
        conn.executemany("""
            INSERT INTO semantic_vectors VALUES (?,?,?,?,?,?)
            ON CONFLICT(kind,key) DO UPDATE SET stamp=excluded.stamp, digest=excluded.digest,
                model=excluded.model, vector=excluded.vector
            WHERE stamp<>excluded.stamp OR digest<>excluded.digest OR model<>excluded.model OR vector<>excluded.vector
        """, rows)
        # A generation belongs to the same SQLite snapshot as the vectors.
        # Out-of-band edits invalidate the generation, including on other connections.
        conn.execute("CREATE TABLE IF NOT EXISTS code_vector_snapshot(token BLOB PRIMARY KEY)")
        for action in ("INSERT", "DELETE", "UPDATE"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS invalidate_code_{action} AFTER {action} ON semantic_vectors
                BEGIN DELETE FROM code_vector_snapshot; END
            """)
        conn.execute("INSERT INTO code_vector_snapshot SELECT randomblob(16) WHERE NOT EXISTS "
                     "(SELECT 1 FROM code_vector_snapshot)")
        lookup.publish_terms(conn, code_documents)
    stats = {
        "code": sum(row[0] == "code" for row in rows),
        "events": sum(row[0] == "event" for row in rows),
        "transcripts": sum(row[0] == "transcript" for row in rows),
        "embedded": sum(map(len, pending.values())),
        "limit_per_kind": MAX_DOCUMENTS,
    }
    try:
        from memory import file_index

        stats.update(file_index.publish(conn, project))
    except Exception:
        stats["file_documents"] = 0
    return stats


# One immutable matrix (at most 10,000 x 768 float32), no source, events,
# queries or connection objects. In-memory and legacy databases bypass reuse.
_matrix_lock = Lock()
_matrix_cache = None


def _code_matrix(conn, spec, np):
    global _matrix_cache
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    token = None
    if database and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='code_vector_snapshot'").fetchone():
        token = conn.execute("SELECT token FROM code_vector_snapshot").fetchone()
    key = (database, token[0], _code_version(spec)) if token else None
    with _matrix_lock:
        if key and _matrix_cache and _matrix_cache[0] == key:
            return _matrix_cache[1:]
        # Fetch in stable ID order for ties. Avoid decoding every graph row
        # or copying the matrix through a list of sqlite.Row objects.
        cursor = conn.execute(
            "SELECT key, vector FROM semantic_vectors WHERE kind='code' AND model=? "
            "AND typeof(vector)='blob' AND length(vector)=? AND length(key)<=128 ORDER BY key LIMIT ?",
            (_code_version(spec), spec.dimension * 4, MAX_DOCUMENTS),
        )
        ids, data = [], bytearray()
        for node, blob in cursor:
            ids.append(node)
            data.extend(blob)
        matrix = np.frombuffer(data, dtype="<f4").reshape((-1, spec.dimension))
        matrix.flags.writeable = False
        if key:
            _matrix_cache = (key, tuple(ids), matrix)
        return ids, matrix


def _segment_scores(model, spec, matrix, queries):
    """Priority-weighted max cosine over query segments.

    Segments arrive in priority order (errors, frames, symbols, summary,
    remainder windows); later segments decay so generic continuation text
    cannot outvote anchored evidence, while tail information still counts.
    """
    texts = [spec.query_prefix + redact.redact_text(q[:search_routing.MAX_CODE_QUERY]) for q in queries]
    vectors = model.encode(texts)
    weights = model.np.array([1.0 / (1.0 + 0.15 * i) for i in range(len(texts))])
    return ((matrix @ vectors.T) * weights).max(axis=1)


def _code_search(conn, spec, query, scope, file, *, limit=12, queries=None):
    try:
        model = _model("code")
        np = model.np
        ids, matrix = _code_matrix(conn, spec, np)
        if not ids:
            return [], "lexical (semantic index has no current candidates)"
        # The tokenizer applies the verified model's 128-token budget.
        # Character limits otherwise cut identifiers in the middle.
        clean = redact.redact_text(query[:search_routing.MAX_CODE_QUERY])
        scores = _segment_scores(model, spec, matrix, queries or [clean])
        eligible = np.flatnonzero(np.isfinite(scores) & (scores >= MIN_SIMILARITY["code"]))
        order = eligible[np.argsort(-scores[eligible], kind="stable")]
    except (ValueError, OSError, ImportError, RuntimeError):
        return [], "lexical (local model unavailable)"
    # Scope and source stamps are checked in the current transaction even
    # after cache hits. Continue until `limit` eligible rows or exhaustion.
    sql = (
        "SELECT n.*, f.source_hash AS stamp FROM json_each(?) j CROSS JOIN graph_nodes n ON n.id=j.value "
        "JOIN structural_fragments f ON f.file=n.path "
        "JOIN semantic_vectors v ON v.kind='code' AND v.key=n.id AND v.stamp=f.source_hash "
        f"WHERE v.model=? AND n.line IS NOT NULL AND {lookup.discovery_filter(query, scope)} "
        "AND (? IS NULL OR n.path=?) ORDER BY j.key LIMIT ?"
    )
    rows = []
    for start in range(0, len(order), 64):
        keys = json.dumps([ids[i] for i in order[start:start+64]])
        rows.extend(conn.execute(sql, (keys, _code_version(spec), file, file, limit - len(rows))))
        if len(rows) == limit:
            break
    return rows, "hybrid" if rows else "lexical (no close semantic matches)"


def _rank(conn, query, kind, scope="all", *, file=None):
    if len(re.findall(r"\w+", query)) < 2:
        return [], "lexical (exact lookup)"
    if not _table_exists(conn):
        return [], "lexical (semantic index unavailable)"
    spec, folder = _spec(kind)
    if not folder:
        return [], "lexical (local model unavailable)"
    if kind == "code":
        own_transaction = not conn.in_transaction
        if own_transaction:
            conn.execute("BEGIN")
        try:
            return _code_search(conn, spec, query, scope, file)
        finally:
            if own_transaction:
                conn.rollback()
    sql = _EVENT_ROWS.replace(
        "FROM events e", "FROM events e JOIN semantic_vectors v ON v.key=CAST(e.id AS TEXT) AND v.stamp=e.timestamp"
    )
    sql += " AND v.kind='event' AND v.model=? AND (? IS NULL OR replace(e.file, char(92), '/')=?)"
    parameters = (_scope(conn), spec.version, file, file)
    sql = sql.replace("SELECT ", "SELECT v.vector AS embedding, ", 1)
    rows = conn.execute(sql, parameters).fetchall()
    if not rows:
        return [], "lexical (semantic index has no current candidates)"
    try:
        model = _model(kind)
        np = model.np
        valid = [
            row for row in rows if isinstance(row["embedding"], bytes) and len(row["embedding"]) == spec.dimension * 4
        ]
        matrix = np.frombuffer(b"".join(row["embedding"] for row in valid), dtype="<f4").reshape((-1, spec.dimension))
        clean = redact.redact_text(query[:512])
        scores = matrix @ model.encode([spec.query_prefix + clean])[0]
        if kind == "event" and not (scores >= MIN_SIMILARITY[kind]).any():
            aliases = search_routing.related_terms(clean)
            if aliases:
                scores = matrix @ model.encode([clean + " " + " ".join(aliases)])[0]
    except Exception:
        # Explicit queries stay usable when the optional model or native runtime is unavailable.
        return [], "lexical (local model unavailable)"
    # Require explicit acronym evidence for technology-specific memory questions.
    required = {t.casefold() for t in re.findall(r"\b[A-Z]{4,}\b", query)} if kind == "event" else set()
    required.difference_update({"http", "https", "json", "html", "code"})
    if query.isupper():
        required.clear()
    ranked = sorted(
        ((float(score), row) for score, row in zip(scores, valid, strict=True)
         if score >= MIN_SIMILARITY[kind] and (not required or required <= search_routing.terms(row["payload"]))),
        key=lambda item: (-item[0], str(item[1]["id"])),
    )
    return [row for _, row in ranked[:64]], "hybrid" if ranked else "lexical (no close semantic matches)"


_TRANSCRIPT_VECTOR_CACHE: dict[tuple[str, str], object] = {}
_EVENT_VECTOR_CACHE: dict[tuple[str, str], object] = {}


def rank_transcripts(
    conn,
    query,
    lexical,
    *,
    exclude_session=None,
    vector_only=False,
    allow_unindexed=False,
    lexical_weak=False,
):
    """Fuse current conversation turns, preserving transcript IDs and lexical fallback."""
    from memory.session_context import _usable_message

    if not _spec("transcript")[1]:
        return lexical
    has_table = bool(_table_exists(conn))
    if not has_table and not allow_unindexed:
        return lexical
    rows = []
    if has_table:
        rows = [
            row for row in _conversation_rows(conn, indexed=True, exclude_session=exclude_session)
            if isinstance(row["vector"], bytes) and len(row["vector"]) == MINILM.dimension * 4
        ]
    stale_keys = set()
    if has_table and allow_unindexed:
        stale_keys = {
            r[0] for r in conn.execute(
                "SELECT key FROM semantic_vectors WHERE kind='transcript' AND model=?",
                (MINILM.version,),
            )
        } - {str(r["id"]) for r in rows}
    unindexed_msgs = []
    if allow_unindexed and not rows:
        # Bounded on-the-fly corpus encoding when transcript vectors were not
        # pre-built (never mutates the database or includes stale rows).
        try:
            model = _model("transcript")
            np = model.np
        except Exception:
            return lexical
        pending_msgs = []
        pending_texts = []
        cached_vecs = {}
        for row in _conversation_rows(conn, indexed=False, exclude_session=exclude_session):
            if str(row["id"]) in stale_keys:
                continue
            msg = transcript._row_to_message(row)
            if not _usable_message(conn, msg):
                continue
            redacted_body = redact.redact_text(msg.content)
            digest = hashlib.sha256(redacted_body.encode()).hexdigest()
            cache_key = (digest, MINILM.version)
            unindexed_msgs.append((msg, digest, cache_key))
            if cache_key in _TRANSCRIPT_VECTOR_CACHE:
                cached_vecs[len(unindexed_msgs) - 1] = _TRANSCRIPT_VECTOR_CACHE[cache_key]
            else:
                pending_msgs.append(len(unindexed_msgs) - 1)
                pending_texts.append(redacted_body[:512])
            if len(unindexed_msgs) >= 1500:
                break
        if not unindexed_msgs:
            return lexical
        try:
            if pending_texts:
                for s in range(0, len(pending_texts), 64):
                    encoded = model.encode(pending_texts[s:s + 64])
                    for offset, vec in enumerate(encoded):
                        idx = pending_msgs[s + offset]
                        vec_f32 = np.asarray(vec, dtype="<f4")
                        cached_vecs[idx] = vec_f32
                        if len(_TRANSCRIPT_VECTOR_CACHE) >= 8192:
                            _TRANSCRIPT_VECTOR_CACHE.clear()
                        _TRANSCRIPT_VECTOR_CACHE[unindexed_msgs[idx][2]] = vec_f32
            matrix = np.vstack([cached_vecs[i] for i in range(len(unindexed_msgs))])
            scores = matrix @ model.encode([redact.redact_text(query)[:512]])[0]
        except Exception:
            return lexical
        dense = []
        required = {t.lower() for t in re.findall(r"\b[A-Z]{4,}\b", query)} if not query.isupper() else set()
        required -= {"http", "https", "json", "html", "code"}
        for i in np.argsort(-scores, kind="stable"):
            if not np.isfinite(scores[i]) or scores[i] < 0.24:
                break
            msg = unindexed_msgs[i][0]
            if not required <= search_routing.terms(msg.content):
                continue
            if msg.content.strip().casefold() == query.strip().casefold() and query.rstrip().endswith("?"):
                continue
            dense.append(msg)
            if len(dense) == 64:
                break
        if not dense:
            return lexical
        if vector_only or not lexical:
            return [replace(m, search_tier=0) for m in dense]
        def channel(messages):
            return [{"id": m.id, "message": m} for m in messages]
        lw, dw = (0.25, 0.75) if lexical_weak else (0.45, 0.55)
        ranked = lookup.fuse((channel(lexical), lw), (channel(dense), dw))
        return [replace(r["message"], search_tier=0) for r in ranked]
    if not rows:
        return lexical
    try:
        model = _model("transcript")
        np = model.np
        matrix = np.frombuffer(b"".join(r["vector"] for r in rows), dtype="<f4").reshape(len(rows), -1)
        scores = matrix @ model.encode([redact.redact_text(query)[:512]])[0]
    except Exception:
        return lexical
    dense = []
    # Use a deeper pool for fusion. Never fill the list with distant neighbors.
    required = {t.lower() for t in re.findall(r"\b[A-Z]{4,}\b", query)} if not query.isupper() else set()
    required -= {"http", "https", "json", "html", "code"}
    for i in np.argsort(-scores, kind="stable"):
        if not np.isfinite(scores[i]) or scores[i] < 0.24:
            break
        row = rows[i]
        msg = transcript._row_to_message(row)
        if not _usable_message(conn, msg) or not required <= search_routing.terms(msg.content):
            continue
        if hashlib.sha256(redact.redact_text(msg.content).encode()).hexdigest() != row["digest"]:
            continue
        if msg.content.strip().casefold() == query.strip().casefold() and query.rstrip().endswith("?"):
            continue
        dense.append(msg)
        if len(dense) == 64:
            break
    if not dense:
        return lexical
    if vector_only or (lexical_weak and not lexical):
        return [replace(m, search_tier=0) for m in dense]

    def channel(messages):
        return [{"id": m.id, "message": m} for m in messages]

    lw, dw = (0.25, 0.75) if lexical_weak else (0.45, 0.55)
    ranked = lookup.fuse((channel(lexical), lw), (channel(dense), dw))
    return [replace(r["message"], search_tier=0) for r in ranked]


def rank_code(conn, query, lexical, scope, *, file=None, vector_only=False):
    semantic, mode = _rank(conn, query, "code", scope, file=file)
    if semantic and vector_only:
        return semantic, "semantic"
    # Give each ranker equal weight so a confident keyword hit can compete
    # with a result found by vector similarity alone.
    ranked = lookup.fuse((lexical, 0.5), (semantic, 0.5))
    if semantic and lexical:
        # Preserve the consensus winner and a representative of each route.
        # A lone keyword hit on incidental text should not displace a close
        # semantic match when no vector candidate supports it.
        if len(lexical) == 1 and all(r["id"] != lexical[0]["id"] for r in semantic):
            return [*semantic, *lexical], mode
        leaders = {ranked[0]["id"], lexical[0]["id"], semantic[0]["id"]}
        ranked.sort(key=lambda row: row["id"] not in leaders)
    return ranked, mode


def rank_code_segmented(conn, segments, scope, *, file=None, limit=50):
    """Definition retrieval scoring the max over structured query segments.

    Returns (rows, scores_by_id, mode). Callers keep the legacy single-query
    path for short queries; this exists so long engineering queries do not
    lose their tail to the encoder's 128-token window.
    """
    segments = [s for s in (segments or []) if s and s.strip()]
    if not segments or len(re.findall(r"\w+", " ".join(segments))) < 2:
        return [], {}, "lexical (exact lookup)"
    if not _table_exists(conn):
        return [], {}, "lexical (semantic index unavailable)"
    spec, folder = _spec("code")
    if not folder:
        return [], {}, "lexical (local model unavailable)"
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN")
    try:
        rows, mode = _code_search(conn, spec, segments[0], scope, file, limit=limit, queries=segments)
        # Recompute scores for the surviving rows from the same matrix.
        scores = {}
        if rows:
            try:
                model = _model("code")
                ids, matrix = _code_matrix(conn, spec, model.np)
                all_scores = _segment_scores(model, spec, matrix, segments)
                index = {node: i for i, node in enumerate(ids)}
                scores = {row["id"]: float(all_scores[index[row["id"]]])
                          for row in rows if row["id"] in index}
            except Exception:
                scores = {}
        return rows, scores, mode
    finally:
        if own_transaction:
            conn.rollback()


def rank_files_segmented(conn, segments, scope, *, file=None, limit=50):
    """Per-file semantic ranking: centroid of each file's definition vectors.

    Reuses the existing definition index (no rebuild, no extra embeddings)
    and aggregates evidence at file granularity so many definitions from one
    file cannot displace other candidate files. Returns [(path, score)].
    """
    from memory import file_index

    segments = [s for s in (segments or []) if s and s.strip()]
    if not segments or not _table_exists(conn):
        return []
    spec, folder = _spec("code")
    if not folder:
        return []
    try:
        model = _model("code")
        np = model.np
        ids, matrix = _code_matrix(conn, spec, np)
        if not ids:
            return []
        nodes = {}
        for start in range(0, len(ids), 256):
            keys = json.dumps(list(ids[start:start + 256]))
            for row in conn.execute(
                "SELECT id, path, kind FROM graph_nodes WHERE id IN (SELECT value FROM json_each(?))", (keys,)
            ):
                nodes[row["id"]] = row
        by_file: dict[str, list[int]] = {}
        for i, node_id in enumerate(ids):
            node = nodes.get(node_id)
            if node is None or node["kind"] not in ("function", "method", "class"):
                continue
            if file is not None and node["path"] != file:
                continue
            if not file_index.scope_allows(node["path"], scope):
                continue
            by_file.setdefault(node["path"], []).append(i)
        if not by_file:
            return []
        vectors = model.encode([spec.query_prefix + redact.redact_text(s[:search_routing.MAX_CODE_QUERY])
                                for s in segments])
        ranked = []
        for path, indexes in by_file.items():
            centroid = matrix[indexes].mean(axis=0)
            norm = float(np.linalg.norm(centroid))
            if not np.isfinite(norm) or norm <= 0:
                continue
            centroid = centroid / norm
            weights = [1.0 / (1.0 + 0.15 * i) for i in range(len(segments))]
            score = float(((vectors @ centroid) * np.array(weights)).max())
            if score >= 0.20:
                ranked.append((path, score))
        ranked.sort(key=lambda item: (-item[1], item[0]))
        return ranked[:limit]
    except Exception:
        return []


def _rank_unindexed_events(conn, query, *, file=None):
    from memory.session_context import _finding_text, _is_captured_tool_activity

    spec, folder = _spec("event")
    if not folder or len(re.findall(r"\w+", query)) < 2:
        return [], "lexical (semantic index has no current candidates)"
    has_table = bool(_table_exists(conn))
    stale_keys = set()
    if has_table:
        stale_keys = {
            r[0] for r in conn.execute(
                "SELECT key FROM semantic_vectors WHERE kind='event' AND model=?",
                (spec.version,),
            )
        }
    sql = _EVENT_ROWS + " AND (? IS NULL OR replace(e.file, char(92), '/')=?) ORDER BY e.id DESC LIMIT 512"
    rows = conn.execute(sql, (_scope(conn), file, file)).fetchall()
    candidates = []
    pending_idx, pending_texts, cached = [], [], {}
    for row in rows:
        if str(row["id"]) in stale_keys:
            continue
        payload = json.loads(row["payload"])
        if _is_captured_tool_activity(payload) or not (finding := _finding_text(payload)):
            continue
        clean_body = redact.redact_text(finding[:1800])
        digest = hashlib.sha256(clean_body.encode()).hexdigest()
        key = (digest, spec.version)
        candidates.append((row, clean_body, key))
        if key in _EVENT_VECTOR_CACHE:
            cached[len(candidates) - 1] = _EVENT_VECTOR_CACHE[key]
        else:
            pending_idx.append(len(candidates) - 1)
            pending_texts.append(spec.query_prefix + clean_body)
    if not candidates:
        return [], "lexical (semantic index has no current candidates)"
    try:
        model = _model("event")
        np = model.np
        if pending_texts:
            for s in range(0, len(pending_texts), 64):
                encoded = model.encode(pending_texts[s:s + 64])
                for offset, vec in enumerate(encoded):
                    idx = pending_idx[s + offset]
                    vec_f32 = np.asarray(vec, dtype="<f4")
                    cached[idx] = vec_f32
                    if len(_EVENT_VECTOR_CACHE) >= 4096:
                        _EVENT_VECTOR_CACHE.clear()
                    _EVENT_VECTOR_CACHE[candidates[idx][2]] = vec_f32
        matrix = np.vstack([cached[i] for i in range(len(candidates))])
        clean_q = redact.redact_text(query[:512])
        scores = matrix @ model.encode([spec.query_prefix + clean_q])[0]
        if not (scores >= MIN_SIMILARITY["event"]).any():
            aliases = search_routing.related_terms(clean_q)
            if aliases:
                scores = matrix @ model.encode([clean_q + " " + " ".join(aliases)])[0]
    except Exception:
        return [], "lexical (local model unavailable)"
    required = {t.casefold() for t in re.findall(r"\b[A-Z]{4,}\b", query)}
    required.difference_update({"http", "https", "json", "html", "code"})
    if query.isupper():
        required.clear()
    valid_rows = [c[0] for c in candidates]
    ranked = sorted(
        ((float(score), row) for score, row in zip(scores, valid_rows, strict=True)
         if score >= MIN_SIMILARITY["event"] and (not required or required <= search_routing.terms(row["payload"]))),
        key=lambda item: (-item[0], str(item[1]["id"])),
    )
    return [row for _, row in ranked[:64]], "hybrid" if ranked else "lexical (no close semantic matches)"


def rank_events(conn, query, event_ids, *, file=None, vector_only=False, allow_unindexed=False):
    semantic, mode = _rank(conn, query, "event", file=file)
    if not semantic and allow_unindexed:
        unindexed, u_mode = _rank_unindexed_events(conn, query, file=file)
        if unindexed:
            semantic, mode = unindexed, u_mode
    if semantic and vector_only:
        return [row["id"] for row in semantic], "semantic"
    ranked = lookup.fuse(([{"id": event_id} for event_id in event_ids], 0.35), (semantic, 0.65)) if semantic else []
    return [row["id"] for row in ranked], mode
