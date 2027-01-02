"""Shared security helpers for path containment and bounded input validation."""

from __future__ import annotations

from pathlib import Path, PurePosixPath


MAX_SOURCE_BYTES = 16 * 1024 * 1024  # 16 MiB VSL source limit
MAX_AST_DEPTH = 64
MAX_NODES = 50_000


def normalize_rel_path(raw_path: str) -> str:
    """Normalize a relative POSIX path, rejecting absolute paths, remote URLs, and parent traversal."""
    if not raw_path or "\x00" in raw_path:
        raise ValueError(f"Invalid empty or null-containing path: {raw_path!r}")
    lowered = raw_path.lstrip().lower()
    if lowered.startswith(("http://", "https://", "file://", "ftp://", "data:")):
        raise ValueError(f"Remote or URI path rejected (default-deny network): {raw_path!r}")
    unified = raw_path.replace("\\", "/")
    if unified.startswith("/") or (len(unified) >= 2 and unified[1] == ":" and unified[0].isalpha()):
        raise ValueError(f"Absolute path rejected: {raw_path!r}")
    parts = [p for p in PurePosixPath(unified).parts if p not in ("", ".")]
    if not parts:
        raise ValueError(f"Invalid path: {raw_path!r}")
    if any(p == ".." for p in parts):
        raise ValueError(f"Path traversal rejected: {raw_path!r}")
    return "/".join(parts)


def resolve_under_root(base_dir: Path, raw_path: str) -> Path:
    """Resolve `raw_path` under `base_dir`, rejecting escapes and traversal."""
    root = base_dir.resolve()
    norm = normalize_rel_path(raw_path)
    target = (root / norm).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes project root: {raw_path!r}") from exc
    return target
