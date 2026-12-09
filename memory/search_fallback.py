"""Project-local query variants for explicit memory search."""

from pathlib import Path
import tomllib

from memory import search_routing

PATH = ".trace/memory-fallback.toml"
NO_MATCH = "No relevant memory found"
_MAX_BYTES = 32 * 1024
_MAX_QUERIES = 64
_MAX_VARIANTS = 5
_MAX_LENGTH = 512


def _key(text: str) -> str:
    return " ".join(text.strip().rstrip("?!.,").casefold().replace("\\", "/").split())


def variants(root: Path | None, *queries: str) -> tuple[str, ...]:
    if root is None:
        return ()
    path = root / PATH
    try:
        if not path.exists():
            return ()
        path = path.resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError("use a regular file inside the project")
        with path.open("rb") as file:
            content = file.read(_MAX_BYTES + 1)
        if len(content) > _MAX_BYTES:
            raise ValueError("the file exceeds 32 KiB")
        config = tomllib.loads(content.decode("utf-8"))
    except (OSError, RuntimeError, ValueError) as exc:
        # A malformed setup should be distinguishable from a genuine miss.
        raise ValueError(f"Could not read {PATH}. Check that it is a valid project-local TOML file.") from exc
    entries = config.get("variants")
    if config.keys() != {"variants"} or not isinstance(entries, dict) or len(entries) > _MAX_QUERIES:
        raise ValueError(f"Use a [variants] table with up to {_MAX_QUERIES} queries in {PATH}.")
    variants_by_query = {}
    for text, alternatives in entries.items():
        key = _key(text)
        if (not key or key in variants_by_query or len(text) > _MAX_LENGTH or not isinstance(alternatives, list)
                or not 1 <= len(alternatives) <= _MAX_VARIANTS):
            raise ValueError(f"Give each unique query one to {_MAX_VARIANTS} alternatives in {PATH}.")
        options = {}
        for alternative in alternatives:
            if not isinstance(alternative, str) or len(alternative) > _MAX_LENGTH:
                raise ValueError(f"Use query variants up to {_MAX_LENGTH} characters in {PATH}.")
            parsed = search_routing.parse(alternative)
            if parsed.file or parsed.literal or not any(char.isalnum() for char in parsed.text):
                raise ValueError(f"Use keywords without file paths or search operators for variants in {PATH}.")
            if (normalized := _key(parsed.text)) != key:
                options.setdefault(normalized, parsed.text)
        variants_by_query[key] = tuple(options.values())
    return next((variants_by_query[key] for query in queries if (key := _key(query)) in variants_by_query), ())
