"""Read local TypeScript path mappings for TRACE's static resolver."""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from memory import source_files

_JSON_STRING = r'"(?:\\.|[^"\\])*"'
_JSONC_COMMENT = re.compile(_JSON_STRING + r"|//[^\r\n]*|/\*[\s\S]*?\*/")
_TRAILING_COMMA = re.compile(_JSON_STRING + r"|,(?=\s*[}\]])")


def _jsonc(source: bytes) -> object:
    clean = _JSONC_COMMENT.sub(lambda match: " " if match[0].startswith("/") else match[0], source.decode("utf-8-sig"))
    return json.loads(_TRAILING_COMMA.sub(lambda match: "" if match[0] == "," else match[0], clean))


def _local_path(directory: str, value: str) -> str | None:
    if not value or value.startswith("/") or "\\" in value or ":" in value:
        return None
    path = posixpath.normpath(posixpath.join(directory, value))
    return None if path == ".." or path.startswith("../") else path


@dataclass(frozen=True)
class Config:
    base_url: str | None = None
    paths_directory: str = "."
    paths: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def candidates(self, module: str) -> Iterator[str]:
        if module in (".", "..") or module.startswith(("./", "../", "/")):
            return
        best = None
        for pattern, targets in self.paths:
            prefix, wildcard, suffix = pattern.partition("*")
            if not wildcard:
                if prefix == module:
                    best = (len(module), "", targets)
                    break
                continue
            if (module.startswith(prefix) and module.endswith(suffix) and len(module) >= len(prefix) + len(suffix)
                    and (best is None or len(prefix) > best[0])):
                best = (len(prefix), module[len(prefix):len(module) - len(suffix)], targets)
        if best is not None:
            _, match, targets = best
            directory = self.paths_directory if self.base_url is None else self.base_url
            for target in targets:
                if path := _local_path(directory, target.replace("*", match)):
                    yield path
        if self.base_url is not None and (path := _local_path(self.base_url, module)):
            yield path


def read_configs(root: Path, files: Collection[str]) -> tuple[dict[str, Config], dict[str, bytes | None]]:
    """Return nearest-config candidates and the exact local files used to build them."""
    sources: dict[str, bytes | None] = {}
    loaded: dict[str, Config | None] = {}

    for path in files:
        name = posixpath.basename(path)
        if name.startswith("tsconfig.") and name.endswith(".json"):
            sources[path] = source_files.read_source(root, path)

    def load(path: str, chain: tuple[str, ...] = ()) -> Config | None:
        if path in chain or len(chain) >= 32:
            return None
        if path in loaded:
            return loaded[path]
        if path not in sources:
            sources[path] = source_files.read_source(root, path)
        source = sources[path]
        try:
            document = _jsonc(source) if source is not None else None
        except (ValueError, RecursionError):
            document = None
        if not isinstance(document, dict):
            loaded[path] = None
            return None
        directory = posixpath.dirname(path)
        base = Config()
        if "extends" in document:
            extends = document["extends"]
            stem = (_local_path(directory, extends) if isinstance(extends, str)
                    and extends.startswith(("./", "../")) else None)
            candidate = next((name for name in (stem, f"{stem}.json") if name and name.endswith(".json")
                              and name in files), None) if stem is not None else None
            base = load(candidate, (*chain, path)) if candidate else None
            if base is None:
                loaded[path] = None
                return None
        options = document.get("compilerOptions", {})
        if not isinstance(options, dict):
            options = {}
        base_url = base.base_url
        if "baseUrl" in options:
            value = options["baseUrl"]
            base_url = _local_path(directory, value) if isinstance(value, str) else None
            if base_url is None:
                loaded[path] = None
                return None
        paths, paths_directory = base.paths, base.paths_directory
        if "paths" in options:
            mapping = options["paths"]
            paths_directory = directory
            paths = tuple(
                (pattern, tuple(target for target in targets if isinstance(target, str) and target.count("*") <= 1))
                for pattern, targets in mapping.items() if pattern and pattern.count("*") <= 1 and isinstance(targets, list)
            ) if isinstance(mapping, dict) else ()
        config = loaded[path] = Config(base_url, paths_directory, paths)
        return config

    configs = {posixpath.dirname(path): load(path) or Config()
               for path in files if posixpath.basename(path) == "tsconfig.json"}
    return configs, sources


def output_mappings(sources: dict[str, bytes | None]) -> dict[str, set[tuple[str, str]]]:
    """Use explicit rootDir/outDir pairs to map packaged output back to local source."""
    mappings = {}
    for path, source in sources.items():
        name = posixpath.basename(path)
        if source is None or not (name.startswith("tsconfig.") and name.endswith(".json")):
            continue
        try:
            document = _jsonc(source)
        except (ValueError, RecursionError):
            continue
        options = document.get("compilerOptions") if isinstance(document, dict) else None
        if not isinstance(options, dict) or options.get("noEmit") is True:
            continue
        root, out = options.get("rootDir"), options.get("outDir")
        if isinstance(root, str) and isinstance(out, str):
            directory = posixpath.dirname(path)
            root, out = _local_path(directory, root), _local_path(directory, out)
            package = PurePosixPath(directory)
            if (root is not None and out is not None and out != "." and root != out
                    and all(PurePosixPath(x).is_relative_to(package) for x in (root, out))):
                mappings.setdefault(directory, set()).add((out, root))
    return mappings


def nearest(path: str, configs: dict[str, Config]) -> Config | None:
    for parent in PurePosixPath(path).parents:
        directory = "" if parent == PurePosixPath(".") else parent.as_posix()
        if directory in configs:
            return configs[directory]
    return None
