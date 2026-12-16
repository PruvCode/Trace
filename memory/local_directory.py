"""Validate local directory settings before accessing project or model files."""

from pathlib import Path


def local_directory(value: str | Path) -> Path:
    path = Path(value).expanduser().absolute()
    anchor, *components = path.parts
    if not path.is_absolute() or not components or ".." in components:
        raise ValueError("Expected a directory below the filesystem root without parent traversal")
    root = Path(anchor, *components).resolve()
    if root == root.parent:
        raise ValueError("Refusing filesystem root")
    return root
