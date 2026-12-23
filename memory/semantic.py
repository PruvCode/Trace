"""Optional offline MiniLM retrieval over derived vectors in the project database."""

from functools import lru_cache
from importlib.util import find_spec
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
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
# Word vectors that ship inside the wordllama wheel, so no model download is needed.
STATIC = ModelSpec("wordllama-l2-256-format-1", 256, "weights/l2_supercat_256.safetensors", "", "")
MAX_DOCUMENTS = 10_000
MIN_SIMILARITY = {"code": 0.23, "event": 0.34}
MIN_TURN_SIMILARITY = 0.36
_VECTOR_TABLE = """
    CREATE TABLE IF NOT EXISTS semantic_vectors(
        kind TEXT NOT NULL, key TEXT NOT NULL, stamp TEXT NOT NULL, digest TEXT NOT NULL,
        model TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(kind,key)
    )
"""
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


class StaticModel:
    """Average the packaged word vectors: no inference, thousands of texts per second."""

    def __init__(self, folder: Path, spec: ModelSpec):
        try:
            import numpy as np
            from safetensors.numpy import load_file
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ValueError("Install TRACE with the static extra to use packaged word vectors.") from exc
        self.np = np
        self.spec = spec
        self.table = load_file(folder / spec.model_path)["embedding.weight"].astype("<f4")
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizers/l2_supercat_tokenizer_config.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(max_length=256)

    def encode(self, texts):
        np = self.np
        vectors = np.zeros((len(texts), self.spec.dimension), dtype="<f4")
        for vector, tokens in zip(vectors, self.tokenizer.encode_batch(texts, add_special_tokens=False), strict=True):
            if tokens.ids:
                vector[:] = self.table[tokens.ids].mean(axis=0)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


@lru_cache(maxsize=2)
def _open_model(folder, spec):
    return (StaticModel if spec is STATIC else LocalModel)(folder, spec)


@lru_cache(maxsize=1)
def _packaged_folder():
    found = find_spec("wordllama")
    return str(Path(found.origin).parent) if found and found.origin else None


@lru_cache(maxsize=1)
def _runtime_folder():
    """The MiniLM copy that setup downloaded. Only a runtime that setup installed for it uses it."""
    runtime = Path(sys.prefix).parent.parent
    if not runtime.name.startswith("semantic-") or runtime.parent.name != "runtimes":
        return None
    folder = runtime.parent.parent / "models" / "minilm-1110a24"
    return str(folder) if (folder / MINILM.model_path).is_file() else None


def packaged():
    """True when the active model needs no download or setup, so indexes can include it by default."""
    return _spec("transcript")[0] is STATIC


def _spec(kind):
    if kind == "code" and (code_folder := os.environ.get("TRACE_CODE_MODEL_DIR")):
        return CODERANK, code_folder
    folder = os.environ.get("TRACE_SEMANTIC_MODEL_DIR") or _runtime_folder()
    if not folder and (packaged := _packaged_folder()):
        return STATIC, packaged
    return MINILM, folder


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
        args.insert(0, _spec("transcript")[0].version)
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
        conn.execute(_VECTOR_TABLE)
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


def index_conversations(conn):
    """Embed new conversation messages, newest first, and drop vectors whose message is gone. Leaves code alone."""
    spec, folder = _spec("transcript")
    if not folder or spec is STATIC:
        return 0  # Packaged vectors are computed while searching.

    def write(sql, rows):
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            snapshots = conn.execute("SELECT 1 FROM sqlite_master WHERE name='code_vector_snapshot'").fetchone()
            token = conn.execute("SELECT token FROM code_vector_snapshot").fetchone() if snapshots else None
            conn.executemany(sql, rows)
            if token:  # Only conversations changed, so cached code vectors stay valid.
                conn.execute("INSERT OR IGNORE INTO code_vector_snapshot VALUES (?)", tuple(token))

    with conn:
        conn.execute(_VECTOR_TABLE)
    documents = {key: (stamp, hashlib.sha256(body.encode()).hexdigest(), body)
                 for _, key, stamp, body in _conversation_documents(conn)}
    known = {key: tuple(rest) for key, *rest in conn.execute(
        "SELECT key,stamp,digest,model FROM semantic_vectors WHERE kind='transcript'")}
    pending = [(key, *document) for key, document in documents.items()
               if known.get(key) != (*document[:2], spec.version)]
    for start in range(0, len(pending), 32):
        batch = pending[start:start + 32]
        vectors = _model("transcript").encode([body for *_, body in batch])
        write("INSERT OR REPLACE INTO semantic_vectors VALUES ('transcript',?,?,?,?,?)",
              [(key, stamp, digest, spec.version, vector.tobytes())
               for (key, stamp, digest, _), vector in zip(batch, vectors, strict=True)])
    if gone := known.keys() - documents.keys():
        write("DELETE FROM semantic_vectors WHERE kind='transcript' AND key=?", [(key,) for key in gone])
    return len(pending)


def index_conversations_later(db):
    """Embed new messages in a separate process, so capture never waits for the model."""
    if not _runtime_folder():
        return None
    return subprocess.Popen(
        [sys.executable, "-I", "-m", "memory.semantic", str(db)], cwd=sys.prefix,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def main(db):
    from contextlib import closing

    from memory.opencode_files import require_local_paths
    from memory.opencode_service import LockHandle, SERVICE_DIR_NAME

    project = db.parent.parent
    guard = project / SERVICE_DIR_NAME / "embed.lock"
    require_local_paths(project, db, guard)
    lock = LockHandle(guard)
    # A waiting run picks up messages saved after the current one started.
    if not db.is_file() or not lock.acquire(wait=60):
        return
    try:
        with closing(store.connect(db)) as conn:
            index_conversations(conn)
    finally:
        lock.release()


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


def _topic(text):
    """Averaged word vectors weigh every word alike, so shared fillers would make any two questions look close."""
    return " ".join(transcript.informative_words(text))


def message_scores(conn, query, messages):
    """Similarity of each (id, text) to the query; empty when no local model is ready."""
    spec, folder = _spec("transcript")
    if not folder or not messages:
        return {}
    digests = {}
    try:
        model = _model("transcript")
        if spec is STATIC:
            ids = [key for key, _ in messages]
            matrix = model.encode([_topic(text) for _, text in messages])
        elif _table_exists(conn):
            rows = conn.execute(
                "SELECT key, vector, digest FROM semantic_vectors WHERE kind='transcript' AND model=? AND length(vector)=?"
                " AND key IN (SELECT CAST(value AS TEXT) FROM json_each(?))",
                (spec.version, spec.dimension * 4, json.dumps([key for key, _ in messages]))).fetchall()
            digests = {int(row[0]): row[2] for row in rows}
            ids = list(digests)
            matrix = model.np.frombuffer(b"".join(row[1] for row in rows), dtype="<f4").reshape(len(rows), -1)
        else:
            return {}
        query = redact.redact_text(query)[:512]
        wanted = model.encode([_topic(query) if spec is STATIC else query])[0]
        scores = dict(zip(ids, map(float, matrix @ wanted)))
    except Exception:
        return {}  # Recall must keep working when the optional model does not.
    # A message edited since indexing must not match through its old vector. Hashing is slow, so check only matches.
    texts = dict(messages)
    return {key: score for key, score in scores.items() if key not in digests or score < MIN_TURN_SIMILARITY
            or hashlib.sha256(redact.redact_text(texts[key]).encode()).hexdigest() == digests[key]}


def text_scores(query, texts):
    """Similarity of each short text to the query; empty when no local model is ready."""
    spec, folder = _spec("transcript")
    if not folder or not texts:
        return []
    prepare = _topic if spec is STATIC else str
    try:
        vectors = _model("transcript").encode([prepare(redact.redact_text(text)[:512]) for text in (query, *texts)])
        return list(map(float, vectors[1:] @ vectors[0]))
    except Exception:
        return []  # Recall must keep working when the optional model does not.


def rank_transcripts(conn, query, lexical, *, exclude_session=None, vector_only=False, floor=0.24):
    """Fuse current conversation turns, preserving transcript IDs and lexical fallback."""
    from memory.session_context import _usable_message

    if not _spec("transcript")[1] or not _table_exists(conn):
        return lexical
    rows = [row for row in _conversation_rows(conn, indexed=True, exclude_session=exclude_session)
            if isinstance(row["vector"], bytes) and len(row["vector"]) == _spec("transcript")[0].dimension * 4]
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
        if not np.isfinite(scores[i]) or scores[i] < floor:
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
    if vector_only:
        return dense

    def channel(messages):
        return [{"id": m.id, "message": m} for m in messages]

    ranked = lookup.fuse((channel(lexical), 0.45), (channel(dense), 0.55))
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


def rank_events(conn, query, event_ids, *, file=None, vector_only=False):
    semantic, mode = _rank(conn, query, "event", file=file)
    if semantic and vector_only:
        return [row["id"] for row in semantic], "semantic"
    ranked = lookup.fuse(([{"id": event_id} for event_id in event_ids], 0.35), (semantic, 0.65)) if semantic else []
    return [row["id"] for row in ranked], mode


if __name__ == "__main__":
    from memory import semantic

    semantic.main(Path(sys.argv[1]))
