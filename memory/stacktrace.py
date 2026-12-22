"""Deterministic stack-trace and error-message extraction.

Parsed frames are *untrusted contextual data*: paths are only ever resolved
to repository-relative inventory entries by suffix matching, and no file is
opened on the strength of a frame.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

_MAX_FRAMES = 64
_MAX_TEXT = 64_000


@dataclass(frozen=True)
class StackFrame:
    raw_file: str
    function: str = ""
    line: int | None = None
    column: int | None = None
    module: str = ""


@dataclass(frozen=True)
class ParsedTrace:
    error_types: tuple[str, ...] = ()
    error_messages: tuple[str, ...] = ()
    frames: tuple[StackFrame, ...] = ()
    identifiers: tuple[str, ...] = ()

    @property
    def has_frames(self) -> bool:
        return bool(self.frames)


# Indentation is [^\S\n]*, not \s*: \s* also spans blank lines, so a long run of them is rescanned from each line.
_PY_FRAME = re.compile(r'^[^\S\n]*File\s+"([^"]+)",\s*line\s+(\d+)(?:,\s*in\s+(\S+))?', re.M)
_JAVA_FRAME = re.compile(r"^[^\S\n]*at\s+([\w.$]+)\.([\w<>\$]+)\(([^():\s]+)(?::(\d+))?\)", re.M)
_JS_FRAME = re.compile(r"^[^\S\n]*at\s+(?:([\w.$<>]+(?: [\w.$<>]+)*)[ \t]+)?\(?((?:[A-Za-z]:)?[^\s():]+\.[A-Za-z][\w]*):(\d+)(?::(\d+))?\)?", re.M)
_GO_FRAME = re.compile(r"^\s*/?((?:[^\s/]+/)*[^\s(/]+\.go):(\d+)(?:\s*\+0x[0-9a-fA-F]+)?\s*$", re.M)
# Go panic goroutine headers name the function on the line before the file line.
_GO_FUNC = re.compile(r"^([\w./]+)\.([\w]+)\([^)]*\)\s*$", re.M)
_RUST_FRAME = re.compile(r"\bat\s+([^\s:\s]+):(\d+):(\d+)")
_C_FRAME = re.compile(r"^[^\S\n]*(?:#\d+\s+)?(?:0x[0-9a-fA-F]+\s+in\s+)?(?:([\w:]+)\s*)?at\s+([^\s:]+):(\d+)(?::(\d+))?", re.M)
_DIAG = re.compile(r"^([^\s:]+):(\d+):(?:(\d+):)?\s*(?:error|warning|fatal(?: error)?)\b[:\s]*(.*)$", re.M | re.I)

_ERROR_LINE = re.compile(
    r"(?:^|\n)[^\S\n]*(?:Caused by:\s*)?([A-Za-z_][\w]*(?:Exception|Error|Panic|Failure|Timeout|Abort|Interrupt)?)\s*:\s*([^\n]{3,300})"
)
_PANIC = re.compile(r"panic:\s*([^\n]{3,300})")
_ERROR_TYPE = re.compile(
    r"\b([A-Z][A-Za-z0-9_]*(?:Exception|Error|Panic|Failure|Timeout|Abort|Interrupt|Fault|Violation|Denied|NotFound|Conflict|Invalid[A-Za-z]*|Missing[A-Za-z]*))\b"
)
_IDENT = re.compile(r"\b(?:[a-z][a-z0-9]*_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]*)\b")


def _bounded(text: str) -> str:
    return text[:_MAX_TEXT] if isinstance(text, str) else ""


def parse(text: str) -> ParsedTrace:
    text = _bounded(text or "")
    if not text:
        return ParsedTrace()
    frames: list[StackFrame] = []

    for m in _PY_FRAME.finditer(text):
        frames.append(StackFrame(m[1], m[3] or "", int(m[2])))

    if not frames:
        for m in _JAVA_FRAME.finditer(text):
            frames.append(StackFrame(m[3], m[2], int(m[4]) if m[4] else None, module=m[1]))

    if not frames:
        for m in _JS_FRAME.finditer(text):
            fn = (m[1] or "").strip()
            frames.append(StackFrame(m[2], fn, int(m[3]), int(m[4]) if m[4] else None))

    if not frames:
        lines = text.splitlines()
        pending_fn = ""
        for line in lines:
            hit = _GO_FUNC.match(line)
            if hit and "/" not in line.split("(")[0].replace("/", "")[:0]:
                pending_fn = hit[2]
            m = _GO_FRAME.match(line)
            if m:
                frames.append(StackFrame(m[1], pending_fn, int(m[2])))
                pending_fn = ""

    if not frames:
        # Inline Go references inside test output, e.g. "form_mapping_test.go:368:"
        for m in re.finditer(r"([\w./-]+\.go):(\d+)\b", text):
            frames.append(StackFrame(m[1], "", int(m[2])))
            if len(frames) >= 8:
                break

    if not frames:
        for m in _RUST_FRAME.finditer(text):
            frames.append(StackFrame(m[1], "", int(m[2]), int(m[3])))

    if not frames:
        for m in _DIAG.finditer(text):
            frames.append(StackFrame(m[1], "", int(m[2]), int(m[3]) if m[3] else None))

    if not frames:
        for m in _C_FRAME.finditer(text):
            frames.append(StackFrame(m[2], m[1] or "", int(m[3]), int(m[4]) if m[4] else None))

    messages: list[str] = []
    for m in _PANIC.finditer(text):
        messages.append(m[1].strip())
    for m in _ERROR_LINE.finditer(text):
        kind, msg = m[1], m[2].strip()
        if kind.casefold() in {"file", "at", "error", "warning"}:
            continue
        if msg and msg not in messages:
            messages.append(msg)
    for m in _DIAG.finditer(text):
        if m[4] and m[4].strip() and m[4].strip() not in messages:
            messages.append(m[4].strip())

    types = list(dict.fromkeys(_ERROR_TYPE.findall(text)))
    idents = list(dict.fromkeys(_IDENT.findall(text)))
    for frame in frames:
        leaf = frame.function.rsplit(".", 1)[-1] if frame.function else ""
        if leaf and leaf not in idents and re.fullmatch(r"[A-Za-z_]\w*", leaf):
            idents.append(leaf)

    seen = set()
    unique = []
    for frame in frames:
        key = (frame.raw_file, frame.function, frame.line)
        if key not in seen:
            seen.add(key)
            unique.append(frame)
    return ParsedTrace(
        error_types=tuple(types[:16]),
        error_messages=tuple(messages[:8]),
        frames=tuple(unique[:_MAX_FRAMES]),
        identifiers=tuple(idents[:32]),
    )


def _normalize(raw: str) -> str:
    value = (raw or "").strip().strip("\"'`")
    value = value.replace("\\", "/")
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        value = value[2:]
    value = value.lstrip("/")
    while value.startswith("./"):
        value = value[2:]
    return value


def resolve_frames(frames, inventory) -> tuple[str, ...]:
    """Map raw frame paths to unambiguous inventory-relative paths (no I/O)."""
    inv = sorted({p.replace("\\", "/") for p in inventory if p})
    resolved: list[str] = []
    for frame in frames:
        raw = _normalize(frame.raw_file)
        if not raw or ".." in raw.split("/"):
            continue  # parent references are never resolved
        hits = [p for p in inv if p == raw or p.endswith("/" + raw) or raw.endswith("/" + p)]
        if len(hits) == 1 and hits[0] not in resolved:
            resolved.append(hits[0])
    return tuple(resolved)


def frame_functions(frames) -> tuple[str, ...]:
    names = []
    for frame in frames:
        leaf = (frame.function or "").rsplit(".", 1)[-1].strip()
        if leaf and re.fullmatch(r"[A-Za-z_][\w$<>]*", leaf) and leaf not in names:
            names.append(leaf)
    return tuple(names[:32])
