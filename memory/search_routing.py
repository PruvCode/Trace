"""Deterministic routing and shared query constraints for explicit searches."""

from dataclasses import dataclass
import re
from typing import Literal

from memory import store, task_library

Mode = Literal["auto", "exact", "lexical", "semantic", "hybrid"]
MODES = ("auto", "exact", "lexical", "semantic", "hybrid")
MAX_CODE_QUERY = 16_384
# Operators must be standalone. A colon in a heading or an emphasis marker
# is not an FTS expression. Preserve column selectors and word prefixes.
_OPERATOR = re.compile(r"(?<!\S)(?:AND|OR|NOT)(?!\S)")
_SELECTOR = re.compile(r'(?<!\S)(?:symbol|name|body|file|path|type|content|message|text|payload):(?=\S)', re.I)
_PHRASE = re.compile(r'"[^"]+"(?:\s+"[^"]+")*')
_MARKUP = re.compile(r"(?m)^\s{0,3}(?:#{1,6}|[-+*>])\s+|\*{2,3}|\x60{1,3}")
_WORDS = re.compile(r"[^\W\d][\w]*")
_WORD = r"[\w.@+-]+"
_PATH = rf"{_WORD}(?:[/\\]{_WORD})*\.[a-zA-Z][a-zA-Z0-9]{{0,8}}"
_SINGLE_PATH = re.compile(rf"(?:\./)?{_PATH}")
_PATH_TOKEN = re.compile(
    rf'(?P<quoted>"[^"]*"|`[^`]*`)|(?<![\w./\\:@+-])(?P<plain>{_SINGLE_PATH.pattern})'
    r"(?![\w/\\:@+-]|\.[\w])"
)
_SOURCE_SUFFIXES = frozenset(
    {
        "py",
        "pyi",
        "js",
        "jsx",
        "mjs",
        "cjs",
        "ts",
        "tsx",
        "mts",
        "cts",
        "astro",
        "gs",
        "md",
        "json",
        "toml",
        "yaml",
        "yml",
        "html",
        "css",
        "sql",
        "txt",
        "go",
        "rs",
        "java", "c", "h", "cpp", "cc", "hpp", "cxx", "markdown",
    }
)
_OUTSIDE = re.compile(r'(?<!\S)["`]?(?:[a-zA-Z]:[/\\]|\.\.[/\\]|[/\\])[^\s]+\.[a-zA-Z][a-zA-Z0-9]*')


@dataclass(frozen=True)
class Query:
    text: str
    file: str | None
    literal: bool


def mode_for(mode: Mode | None, semantic: bool | None) -> Mode:
    if mode is not None:
        if mode not in MODES:
            raise ValueError("Choose auto, exact, lexical, semantic, or hybrid search.")
        if semantic is not None and mode != ("hybrid" if semantic else "lexical"):
            raise ValueError("Choose either mode or the legacy semantic option.")
        return mode
    return "auto" if semantic is None else ("hybrid" if semantic else "lexical")


def _file(value: str) -> str:
    path = value.strip().replace("\\", "/").removeprefix("./")
    if not task_library.is_git_path(path):
        raise ValueError("Use a repository-relative file path.")
    return path


def _is_prefix(word: str) -> bool:
    return (len(word) > 1 and word.endswith("*")
            and all(char.isalnum() or char in "_.-" for char in word[:-1]))


def parse(query: str, file: str | None = None) -> Query:
    paths = {_file(file)} if file is not None else set()
    query = query.strip()
    if _OUTSIDE.search(query):
        raise ValueError("Use a repository-relative file path.")
    # Explicit FTS operators stay in the text. Use the file argument to
    # scope a Boolean expression to one file.
    formatted = bool(_MARKUP.search(query) or re.search(r"(?m)^[^\S\n]*\w+[ \t]*:\s", query))
    # Check each token once so long runs of punctuation cannot restart a prefix match.
    if not formatted and (
        _OPERATOR.search(query) or _SELECTOR.search(query)
        or ("*" in query and any(_is_prefix(word) for word in query.split()))
    ):
        return Query(query, next(iter(paths), None), True)

    def extract(match):
        quoted = match["quoted"]
        value = quoted[1:-1] if quoted else match["plain"]
        if quoted and not _SINGLE_PATH.fullmatch(value):
            return match[0]
        if "/" not in value and "\\" not in value and value.rsplit(".", 1)[1] not in _SOURCE_SUFFIXES:
            return match[0]
        paths.add(_file(value))
        return " "

    text = " ".join(_PATH_TOKEN.sub(extract, query).split())
    if len(paths) > 1:
        raise ValueError("Search one repository-relative file at a time.")
    literal = bool(_PHRASE.fullmatch(text))
    if not literal:
        text = " ".join(_MARKUP.sub(" ", text).replace('"', ' ').split())
        if formatted:
            text = _OPERATOR.sub(lambda match: match[0].lower(), text)
    return Query(text, next(iter(paths), None), literal)


def terms(text: str) -> set[str]:
    return {
        part.casefold()
        for word in _WORDS.findall(text)
        for part in store._identifier_parts(word)
        if len(part) >= 3
    }.difference(store._QUERY_STOP, store._GENERIC_SINGLE_TOPICS)


def should_embed(query: Query, *, strong_lexical: bool = False, lexical_miss: bool = False) -> bool:
    """Use inference for meaningful prose and lexical misses."""
    if query.literal or strong_lexical or len(terms(query.text)) < 2:
        return False
    words = _WORDS.findall(query.text)
    return bool(
        words
        and (
            lexical_miss
            or words[0].casefold() in store._QUESTION_OPENERS
            or query.text.endswith("?")
            or len(words) >= 5
        )
    )


# General technical vocabulary. Only expand a concept when its cues co-occur.
_CONCEPT_TERMS = (
    ({"expiration"}, ("ttl", "expires")),
    ({"expiry"}, ("ttl", "expires")),
    ({"dated"}, ("expired", "timestamp")),
    ({"expiration"}, ("expired", "expire")),
    ({"authentication", "message"}, ("hmac", "digest")),
    ({"yes"}, ("confirm", "prompt")),
    ({"duplicate", "request"}, ("idempotency",)),
    ({"throttle"}, ("retry", "backoff", "rate", "limit")),
    ({"circular", "imports"}, ("dependency", "cycle", "decouple", "events", "event bus")),
    ({"persist", "disk"}, ("save", "write", "storage")),
    ({"retry", "delay"}, ("backoff",)),
    ({"cache", "remove"}, ("evict", "invalidate")),
)


def related_terms(text):
    words = terms(text)
    return list(dict.fromkeys(alias for cues, aliases in _CONCEPT_TERMS if cues <= words for alias in aliases))
