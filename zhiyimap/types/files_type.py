from __future__ import annotations

import hashlib
import json
import os
import posixpath
from collections.abc import Callable
from pathlib import Path
from typing import Any

TYPE_ID: str = "files"
PROVIDER: str = "os.walk"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)


def _resolve_repo_root(repo_root: str | Path) -> str:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must not be empty")
    resolved = os.path.abspath(os.fspath(repo_root))
    if not os.path.isdir(resolved):
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return resolved


def _build_ignore_set(extra_ignores: tuple[str, ...]) -> frozenset[str]:
    if not all(isinstance(name, str) for name in extra_ignores):
        raise ValueError("extra_ignores entries must be strings")
    return DEFAULT_IGNORE_DIRS | frozenset(extra_ignores)


def _to_posix_rel(root: str, target: str) -> str:
    rel = os.path.relpath(target, root)
    if rel == ".":
        return "."
    return rel.replace(os.sep, "/")


def _compute_fact_id(posix_path: str) -> str:
    return hashlib.sha1(posix_path.encode("utf-8")).hexdigest()[:12]


def _extract_ext(filename: str) -> str:
    return Path(filename).suffix.lower()


def _make_fact(posix_path: str, ext: str, size_bytes: int, is_symlink: bool) -> dict[str, Any]:
    parent = posixpath.dirname(posix_path) or "."
    return {
        "fact_id": _compute_fact_id(posix_path),
        "source_ref": posix_path,
        "data": {
            "path": posix_path,
            "dir": parent,
            "ext": ext,
            "size_bytes": size_bytes,
            "is_symlink": is_symlink,
        },
    }


def _make_walk_error_handler(root: str, unchecked: list[dict[str, str]]) -> Callable[[OSError], None]:
    return lambda err: unchecked.append(
        {
            "item": _to_posix_rel(root, os.fsdecode(err.filename)) if err.filename else ".",
            "reason": f"{type(err).__name__}: {err}",
        }
    )


def _partition_dirnames(
    root: str, dirpath: str, dirnames: list[str], ignore_set: frozenset[str], facts: list[dict[str, Any]]
) -> tuple[int, int]:
    kept: list[str] = []
    ignored_count = 0
    for name in sorted(dirnames):
        if name in ignore_set:
            ignored_count += 1
            continue
        full_path = os.path.join(dirpath, name)
        if os.path.islink(full_path):
            facts.append(_make_fact(_to_posix_rel(root, full_path), "", 0, True))
            continue
        kept.append(name)
    dirnames[:] = kept
    return ignored_count, len(kept)


def _collect_file_entry(
    root: str, dirpath: str, filename: str, facts: list[dict[str, Any]], unchecked: list[dict[str, str]]
) -> None:
    full_path = os.path.join(dirpath, filename)
    rel_path, ext = _to_posix_rel(root, full_path), _extract_ext(filename)
    if os.path.islink(full_path):
        facts.append(_make_fact(rel_path, ext, 0, True))
        return
    try:
        size_bytes = os.lstat(full_path).st_size
    except OSError as exc:
        unchecked.append({"item": rel_path, "reason": f"{type(exc).__name__}: {exc}"})
        return
    facts.append(_make_fact(rel_path, ext, size_bytes, False))


def _process_filenames(root: str, dirpath: str, filenames: list[str], facts: list[dict[str, Any]], unchecked: list[dict[str, str]]) -> None:
    for filename in sorted(filenames):
        _collect_file_entry(root, dirpath, filename, facts, unchecked)


def _pack_byte_size(pack: dict[str, Any]) -> int:
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(raw.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, Any], max_bytes: int = PACK_MAX_BYTES) -> None:
    for field in ("top_dirs", "top_extensions"):
        entries = pack[field]
        while entries and _pack_byte_size(pack) > max_bytes:
            entries.pop()


def _build_pack(facts: list[dict[str, Any]], total_dirs: int, ignored_dirs_count: int) -> dict[str, Any]:
    ext_counts: dict[str, int] = {}
    dir_counts: dict[str, int] = {}
    total_bytes = 0
    for fact in facts:
        data = fact["data"]
        ext_counts[data["ext"]] = ext_counts.get(data["ext"], 0) + 1
        dir_counts[data["dir"]] = dir_counts.get(data["dir"], 0) + 1
        total_bytes += data["size_bytes"]
    top_ext = sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:PACK_TOP_K]
    top_dir = sorted(dir_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:PACK_TOP_K]
    pack: dict[str, Any] = {
        "total_files": len(facts), "total_dirs": total_dirs,
        "total_bytes": total_bytes, "ignored_dirs_count": ignored_dirs_count,
        "top_extensions": [[k, v] for k, v in top_ext], "top_dirs": [[k, v] for k, v in top_dir],
    }
    _trim_pack_to_budget(pack)
    return pack


def collect_files(repo_root: str | Path, *, extra_ignores: tuple[str, ...] = ()) -> dict[str, object]:
    root, ignore_set = _resolve_repo_root(repo_root), _build_ignore_set(extra_ignores)
    facts: list[dict[str, Any]] = []
    unchecked: list[dict[str, str]] = []
    total_dirs, ignored_dirs_count = 0, 0
    on_error = _make_walk_error_handler(root, unchecked)
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, onerror=on_error, followlinks=False):
        ign, dirs = _partition_dirnames(root, dirpath, dirnames, ignore_set, facts)
        ignored_dirs_count, total_dirs = ignored_dirs_count + ign, total_dirs + dirs
        _process_filenames(root, dirpath, filenames, facts, unchecked)
    facts.sort(key=lambda item: item["data"]["path"])
    unchecked.sort(key=lambda item: (item["item"], item["reason"]))
    return {
        "type": TYPE_ID,
        "status": "partial" if unchecked else "ok",
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(facts, total_dirs, ignored_dirs_count),
        "facts": facts,
    }
