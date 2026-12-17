"""Structured interpretation of engineering queries.

Separates an explicit ``--file`` scope from paths merely *mentioned* as
context (anchors), preserves stack-trace/error evidence, classifies intent
with deterministic general signals, and derives token-bounded semantic
segments so long queries do not silently lose their tail to the encoder's
128-token window.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from memory import search_routing, stacktrace, task_library

INTENTS = (
    "exact_symbol", "conceptual", "failure_localization", "test_discovery",
    "change_impact", "refactoring", "review", "config", "historical", "mixed", "unknown",
)
COMPLEX_INTENTS = frozenset({"failure_localization", "test_discovery", "change_impact", "refactoring", "review", "mixed"})

_PRESERVE = re.compile(
    r"(?:leave\s+[^!?\n]{1,120}?\s+(?:alone|unchanged|untouched)|"
    r"(?:preserve|do not (?:edit|change|modify)|don['’]t (?:edit|change|modify))\s+[^,;!?\n]{1,120}?(?=[,;!?\n]|\.(?:\s|$)|$))",
    re.I,
)
_IDENT = re.compile(r"\b(?:[a-z][a-z0-9]*_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z]*)\b")
_QUOTED_IDENT = re.compile(r"`([A-Za-z_][\w.:]*)(?:\([^`]{0,60}\))?`|\"([A-Za-z_][\w.:]*)(?:\([^\"]{0,60}\))?\"")
_FILE_EXTS = frozenset({
    "py", "js", "ts", "tsx", "jsx", "mjs", "cjs", "go", "rs", "java", "kt", "rb", "php",
    "c", "h", "cc", "cpp", "hpp", "cs", "swift", "txt", "md", "rst", "json", "yaml", "yml",
    "toml", "ini", "cfg", "xml", "html", "css", "sh", "sql", "csv",
})
_GENERIC_BUILTINS = frozenset({
    "error", "exception", "set", "map", "list", "dict", "tuple", "str", "int", "float", "bool",
    "object", "string", "number", "boolean", "array", "promise", "function", "class", "type",
    "none", "null", "true", "false", "self", "this", "args", "kwargs", "data", "value", "item",
    "name", "path", "file", "line", "text", "node", "opts", "options", "config", "result",
    "add", "get", "put", "del", "pop", "run", "cli", "api", "url", "uri", "key", "val", "len",
    "id", "ok", "err", "msg", "cmd", "env", "log", "out", "src", "dir", "tmp", "var", "let",
    "return_value", "call_args", "assert_called_once", "assert_called_with", "side_effect",
    "assertionerror", "runtimeerror", "valueerror", "typeerror", "keyerror", "oserror",
    "attributeerror", "indexerror", "notimplementederror", "popen", "subprocess",
})
_WORD = re.compile(r"[^\W\d][\w]*")

_TEST_SIGNAL = re.compile(r"\b(tests?|specs?|regression tests?|test coverage|failing test)\b", re.I)
_FAILURE_SIGNAL = re.compile(
    r"\b(traceback|stack trace|exception|panic|crash(?:es|ed)?|segfault|assertion(?:error| failed)?|"
    r"nullpointer|runtimeerror|typeerror|valueerror|keyerror|oserror|deadlock|timeout error)\b|"
    r"--- FAIL\b|build failed|compilation failed|undefined \(|cannot find (?:package|symbol)|"
    r"fatal error|test timed out", re.I)
_FAIL_BANNER = re.compile(r"\bFAIL\b|build failed|compilation failed")
_ERROR_SIGNAL = re.compile(r"\b(error|failed|failure|fails|broken|regress(?:ion|ed)?)\b[^.\n]{0,60}\b(because|when|after|on|in)\b", re.I)
_CHANGE_SIGNAL = re.compile(r"\b(change|update|fix|modify|adjust|implement|add|remove|replace)\b", re.I)
_IMPACT_SIGNAL = re.compile(r"\b(impact|affected|ripple|callers?|depend(?:s|ent|ents|ency|encies)|downstream|upstream)\b", re.I)
_REFACTOR_SIGNAL = re.compile(r"\b(rename|refactor|extract|move|reorganiz\w+|deprecat\w+|migrate|split|merge (?:the )?function|inline)\b", re.I)
_REVIEW_SIGNAL = re.compile(r"\b(review comment|code review|pr comment|pull request comment|diff hunk|reviewer (?:said|says|asked)|comment on)\b", re.I)
_CONFIG_SIGNAL = re.compile(r"\b(config(?:uration)?|settings?|environment variable|feature flag|\.env\b|defaults? (?:for|in))\b", re.I)
_HISTORICAL_SIGNAL = re.compile(r"\b(previously|earlier decision|why (?:did|does|was)|decided|history|rationale|adr)\b", re.I)
_EXACT_SIGNAL = re.compile(r"^\s*(?:[A-Za-z_][\w.\-]*(?:::[\w.\-]+)?)\s*$")


@dataclass(frozen=True)
class EngineeringQuery:
    raw_text: str
    normalized_text: str
    intent: str = "unknown"
    explicit_scope: str | None = None
    mentioned_paths: tuple[str, ...] = ()
    anchor_paths: tuple[str, ...] = ()
    symbols: tuple[str, ...] = ()
    error_types: tuple[str, ...] = ()
    error_messages: tuple[str, ...] = ()
    stack_frames: tuple[stacktrace.StackFrame, ...] = ()
    changed_symbols: tuple[str, ...] = ()
    semantic_segments: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    preserve_targets: tuple[str, ...] = ()
    trace_identifiers: tuple[str, ...] = ()

    @property
    def word_count(self) -> int:
        return len(_WORD.findall(self.raw_text or ""))

    @property
    def is_complex(self) -> bool:
        # Purely conceptual long descriptions keep the proven semantic-first
        # function-discovery route; structural engineering signals (traces,
        # multiple files, test/change/review intent) take the unified path.
        # Length alone never diverts: long descriptions are exactly the
        # conceptual case the legacy route handles well.
        return bool(
            self.intent in COMPLEX_INTENTS
            or self.stack_frames
            or len(self.mentioned_paths) >= 2
            or ("\n" in (self.raw_text or "").strip() and len(self.mentioned_paths) >= 1)
        )


def _clean_file(value: str) -> str | None:
    path = value.strip().strip("\"'`").replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if not path or ".." in path.split("/"):
        return None
    try:
        if task_library.is_git_path(path):
            return path
    except Exception:
        return None
    return None


def extract_paths(text: str) -> tuple[str, ...]:
    """Repository-relative paths mentioned in free text (never raises)."""
    found: list[str] = []
    for match in search_routing._PATH_TOKEN.finditer(text or ""):
        quoted = match["quoted"]
        value = quoted[1:-1] if quoted else match["plain"]
        if quoted and not search_routing._SINGLE_PATH.fullmatch(value):
            continue
        if "/" not in value and "\\" not in value and value.rsplit(".", 1)[-1].lower() not in search_routing._SOURCE_SUFFIXES:
            continue
        cleaned = _clean_file(value)
        if cleaned and cleaned not in found:
            found.append(cleaned)
    return tuple(found[:16])


def _symbols(text: str) -> tuple[str, ...]:
    names: list[str] = []
    for name in _IDENT.findall(text or ""):
        if name not in names:
            names.append(name)
    for match in _QUOTED_IDENT.finditer(text or ""):
        raw = match.group(1) or match.group(2) or ""
        parts = raw.split(".")
        if len(parts) == 2 and parts[1].lower() in _FILE_EXTS and "::" not in raw:
            continue
        for seg in raw.split("::"):
            clean = seg.rsplit(".", 1)[-1]
            if re.fullmatch(r"[A-Za-z_]\w*", clean) and clean not in names:
                names.append(clean)
    return tuple(names[:32])


def is_specific_symbol(symbol: str) -> bool:
    """True when ``symbol`` is a repo-specific identifier rather than a generic builtin."""
    if not symbol or len(symbol) <= 3:
        return False
    if symbol.lower() in _GENERIC_BUILTINS:
        return False
    if "_" in symbol and len(symbol) >= 5:
        return True
    if any(ch.isupper() for ch in symbol[1:]) and len(symbol) >= 5:
        return True
    if symbol[0].isupper() and any(ch.islower() for ch in symbol[1:]) and len(symbol) >= 6:
        return True
    return False


def specific_symbols(eng: "EngineeringQuery | None") -> tuple[str, ...]:
    if eng is None:
        return ()
    seen: list[str] = []
    for sym in tuple(eng.symbols or ()) + tuple(eng.trace_identifiers or ()):
        if is_specific_symbol(sym) and sym not in seen:
            seen.append(sym)
    return tuple(seen)


def evidence_obligation(eng: "EngineeringQuery | None") -> str:
    """Derive the requested evidence obligation from structured query intent."""
    if eng is None:
        return "general"
    return {
        "test_discovery": "test_relationship",
        "failure_localization": "error_origin",
        "change_impact": "change_impact",
        "refactoring": "change_impact",
        "exact_symbol": "definition",
        "review": "review_context",
        "config": "configuration",
    }.get(eng.intent, "general")


def _preserve_paths(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for clause in _PRESERVE.findall(text or ""):
        joined = clause if isinstance(clause, str) else " ".join(clause)
        for path in extract_paths(joined):
            if path not in found:
                found.append(path)
    return tuple(found)


_PROBLEM_FRAMING = re.compile(
    r"\b(is failing|started failing|keeps failing|failing when|broken|regressed|"
    r"crashes|traceback|stack trace|failing test|test fails|build failed|--- FAIL|error occurs|"
    r"exception in|panic:|throws?\s+\w*(?:error|exception))\b", re.I)
_TEST_TASK = re.compile(
    r"\b(?:find|locate|add|write|identify)\b[^.\n]{0,40}\btests?\b|"
    r"\btests?\s+(?:for|covering|that\s+(?:cover|test|verify))\b|"
    r"\btest coverage\b|\bcorresponding tests?\b|\bregression tests?\s+for\b", re.I)
_REFACTOR_TASK = re.compile(
    r"^\s*(?:please\s+)?(?:refactor|rename|move|inline|reorganize|deprecate|migrate)\b|"
    r"\b(?:refactor|rename|extract|inline|split)\b[^.\n]{0,40}\b(?:function|method|class|code|logic)\b", re.I)
# "Extract" and "split" also describe ordinary data transformations.
# A bare caller or an affected data item does not imply a dependency query.
_STRUCTURAL_OBJECT = re.compile(
    r"\b(?:modules?|packages?|functions?|methods?|classes|class|interfaces?|helpers?|components?|"
    r"services?|call sites?|dependencies|files|symbols?|apis?|tests?|codebase)\b", re.I)
_DIRECT_IMPACT = re.compile(
    r"\b(?:impact|ripple|downstream|upstream|callers|dependents|dependencies|what (?:is |will be )?affected|"
    r"what (?:else )?(?:would |will )?breaks?)\b", re.I)
_DATA_OPERATION = re.compile(r"^\s*(?:please\s+)?(?:extract|split)\b", re.I)
_SPEC_DOCSTRING = re.compile(r"^\s*1\.\s*\*\*Purpose\*\*:")
_UNIFIED_TASK_CUE = re.compile(
    r"\b(?:fixes?|closes?|resolves?)\s+#\d+\b|```|--[a-z][\w-]{2,}|"
    r"\b(?:expected|actual)\s+behaviou?r\b|\bsteps to reproduce\b|\bdescribe the bug\b|"
    r"\bpull request\b|\bfeature request\b|\binstead of\b|\bwould crash\b|"
    r"\bcurrently\b[\s\S]{0,160}\binstead\b",
    re.I,
)
_CONFIG_TASK = re.compile(
    r"\b(?:find|locate|where|which)\b[^.\n]{0,40}\b(?:config|settings?)\b|"
    r"\b(?:config|settings?) file\b|\.(?:toml|yaml|yml|ini|cfg)\b", re.I)


def classify_intent(text: str, trace: stacktrace.ParsedTrace, symbols, paths=()) -> str:
    lowered = text or ""
    signals = []
    # Descriptive prose about a function that *handles* errors is not a
    # failure report: require problem framing or structured trace evidence.
    if trace.has_frames or trace.error_messages or _PROBLEM_FRAMING.search(lowered) or _FAIL_BANNER.search(lowered):
        signals.append("failure_localization")
    if _TEST_TASK.search(lowered) or (_TEST_SIGNAL.search(lowered) and trace.has_frames):
        signals.append("test_discovery")
    structural = bool(symbols or paths or _STRUCTURAL_OBJECT.search(lowered))
    if _REFACTOR_TASK.search(lowered) or (structural and _DATA_OPERATION.search(lowered)):
        signals.append("refactoring")
    if _REVIEW_SIGNAL.search(lowered):
        signals.append("review")
    if (_IMPACT_SIGNAL.search(lowered) and _CHANGE_SIGNAL.search(lowered)
            and (structural or _DIRECT_IMPACT.search(lowered))):
        signals.append("change_impact")
    if _CONFIG_TASK.search(lowered):
        signals.append("config")
    if _HISTORICAL_SIGNAL.search(lowered) and not _CHANGE_SIGNAL.search(lowered):
        signals.append("historical")
    strong = [s for s in dict.fromkeys(signals)]
    if len(strong) >= 2:
        return "mixed"
    if strong:
        return strong[0]
    stripped = lowered.strip()
    if _EXACT_SIGNAL.match(stripped) and ("_" in stripped or "::" in stripped or any(ch.isupper() for ch in stripped[1:])):
        return "exact_symbol"
    if len(_WORD.findall(stripped)) >= 3:
        return "conceptual"
    return "unknown" if not stripped else "conceptual"


def _window(words: list[str], size: int = 80) -> list[str]:
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)] if words else []


def semantic_segments(eng: "EngineeringQuery", *, max_segments: int | None = None) -> tuple[str, ...]:
    """Token-conscious query segments for the 128-token encoder window.

    Error text and frame functions come first so a long introduction can
    never push the actual failure past the truncation boundary.
    """
    text = eng.raw_text or ""
    segments: list[str] = []

    def add(value: str) -> None:
        cleaned = " ".join((value or "").split())
        if cleaned and cleaned not in segments:
            segments.append(cleaned)

    if eng.error_messages:
        add(" ".join(eng.error_types + eng.error_messages))
    if eng.stack_frames:
        frame_text = " ".join(
            f"{(f.function or '').rsplit('.', 1)[-1]} {f.raw_file}" for f in eng.stack_frames[:12]
        )
        if frame_text.strip():
            add(frame_text)
    if eng.symbols:
        add(" ".join(eng.symbols[:16]))
    if eng.mentioned_paths:
        add(" ".join(eng.mentioned_paths[:8]))
    # Problem summary: first sentences, then sliding windows over the rest.
    prose = " ".join(text.split())
    if prose:
        add(prose[:480])
    words = _WORD.findall(prose)
    for chunk in _window(words):
        add(chunk)
    if max_segments is None:
        max_segments = 8 if len(words) > 320 else 4
    return tuple(segments[:max_segments])


def analyze(raw_text: str, *, explicit_file: str | None = None, edit_task: str | None = None) -> EngineeringQuery:
    raw = raw_text or ""
    task = edit_task or ""
    combined = f"{raw}\n{task}".strip() if task and task not in raw else raw
    trace = stacktrace.parse(combined)
    paths = extract_paths(combined)
    preserved = _preserve_paths(combined)
    scope = _clean_file(explicit_file) if explicit_file else None
    anchors = tuple(p for p in paths if p != scope)
    symbols = _symbols(combined)
    intent = classify_intent(combined, trace, symbols, paths)
    if task and intent == "conceptual":
        intent = "change_impact" if _IMPACT_SIGNAL.search(task) else ("refactoring" if _REFACTOR_SIGNAL.search(task) else "change_impact")
    normalized = " ".join(search_routing._MARKUP.sub(" ", combined).replace('"', " ").split())
    eng = EngineeringQuery(
        raw_text=combined,
        normalized_text=normalized,
        intent=intent,
        explicit_scope=scope,
        mentioned_paths=paths,
        anchor_paths=anchors,
        symbols=symbols,
        error_types=trace.error_types,
        error_messages=trace.error_messages,
        stack_frames=trace.frames,
        changed_symbols=symbols[:8] if task else (),
        preserve_targets=preserved,
        trace_identifiers=trace.identifiers,
    )
    object.__setattr__(eng, "semantic_segments", semantic_segments(eng))
    return eng


def is_complex(eng: EngineeringQuery) -> bool:
    return eng.is_complex


def is_unified_task(eng: EngineeringQuery | None) -> bool:
    """True when unified multi-channel retrieval should handle this query.

    Extends ``is_complex`` to conceptual engineering tasks that carry concrete
    localization anchors (repo paths, specific identifiers, config/history
    intent, issue/PR/CLI markers, or compact multi-line descriptions) while
    preserving the legacy semantic-first path for short exact lookups and
    structured single-function specification descriptions.
    """
    if eng is None:
        return False
    if eng.intent == "exact_symbol":
        return False
    if (
        eng.is_complex
        or eng.mentioned_paths
        or (eng.word_count >= 3 and specific_symbols(eng))
        or eng.intent in ("config", "historical")
    ):
        return True
    raw = (eng.raw_text or "").strip()
    if not raw or _SPEC_DOCSTRING.match(raw):
        return False
    if _UNIFIED_TASK_CUE.search(raw):
        return True
    return "\n" in raw and eng.word_count <= 45
