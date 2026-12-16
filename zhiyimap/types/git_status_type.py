from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

TYPE_ID: str = "git_status"
PROVIDER: str = "git.cli"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
GIT_TIMEOUT_SECONDS: int = 15
CONFLICT_XY: frozenset[str] = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
RENAME_COPY_CODES: frozenset[str] = frozenset({"R", "C"})


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must not be empty")
    root = Path(repo_root)
    if not root.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {root}")
    return root.resolve()


def _find_git_executable() -> str | None:
    return shutil.which("git")


def _run_git_command(git_bin: str, args: list[str], cwd: Path) -> tuple[int | None, str, str]:
    try:
        proc = subprocess.run(
            [git_bin, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return None, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def _check_git_work_tree(git_bin: str, root: Path) -> str | None:
    code, out, err = _run_git_command(git_bin, ["rev-parse", "--is-inside-work-tree"], root)
    if code is None:
        return f"git rev-parse failed: {err}"
    if code != 0 or out.strip().lower() != "true":
        return err.strip() or "repo_root is not inside a git work tree"
    return None


def _run_git_status(git_bin: str, root: Path) -> tuple[str, str | None]:
    code, out, err = _run_git_command(
        git_bin, ["status", "--porcelain=v1", "-z", "-uall"], root
    )
    if code is None:
        return "", f"git status failed: {err}"
    if code != 0:
        return "", err.strip() or f"git status exited with code {code}"
    return out, None


def _is_rename_or_copy(xy: str) -> bool:
    return xy[0] in RENAME_COPY_CODES or xy[1] in RENAME_COPY_CODES


def _parse_porcelain_z(raw: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    tokens = raw.split("\0")
    idx = 0
    while idx < len(tokens):
        token = tokens[idx]
        idx += 1
        if len(token) < 4:
            continue
        xy = token[:2]
        posix_path = token[3:].replace("\\", "/")
        entries.append((posix_path, xy))
        if _is_rename_or_copy(xy):
            idx += 1
    return entries


def _classify_xy(xy: str) -> tuple[bool, bool, bool, bool]:
    untracked = xy == "??"
    conflicted = xy in CONFLICT_XY
    regular = not (untracked or conflicted)
    staged = regular and xy[0] != " "
    modified = regular and xy[1] != " "
    return staged, modified, untracked, conflicted


def _compute_fact_id(xy: str, posix_path: str) -> str:
    digest = hashlib.sha1(f"{xy}:{posix_path}".encode("utf-8")).hexdigest()
    return digest[:12]


def _make_fact(posix_path: str, xy: str) -> dict[str, object]:
    staged, modified, untracked, conflicted = _classify_xy(xy)
    return {
        "fact_id": _compute_fact_id(xy, posix_path),
        "source_ref": posix_path,
        "data": {
            "path": posix_path,
            "xy": xy,
            "staged": staged,
            "modified": modified,
            "untracked": untracked,
            "conflicted": conflicted,
        },
    }


def _build_facts(entries: list[tuple[str, str]]) -> list[dict[str, object]]:
    return [_make_fact(path, xy) for path, xy in sorted(entries)]


def _count_flags(facts: list[dict[str, object]]) -> tuple[int, int, int, int]:
    staged_count = 0
    modified_count = 0
    untracked_count = 0
    conflicted_count = 0
    for fact in facts:
        data = fact["data"]
        staged_count += int(bool(data["staged"]))
        modified_count += int(bool(data["modified"]))
        untracked_count += int(bool(data["untracked"]))
        conflicted_count += int(bool(data["conflicted"]))
    return staged_count, modified_count, untracked_count, conflicted_count


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int) -> dict[str, object]:
    sample_paths = pack["sample_paths"]
    while sample_paths and _pack_byte_size(pack) > max_bytes:
        sample_paths.pop()
    return pack


def _build_pack(facts: list[dict[str, object]]) -> dict[str, object]:
    staged_count, modified_count, untracked_count, conflicted_count = _count_flags(facts)
    sample_paths = sorted({f["data"]["path"] for f in facts})[:PACK_TOP_K]
    pack: dict[str, object] = {
        "is_clean": len(facts) == 0,
        "total_entries": len(facts),
        "staged_count": staged_count,
        "modified_count": modified_count,
        "untracked_count": untracked_count,
        "conflicted_count": conflicted_count,
        "sample_paths": sample_paths,
    }
    return _trim_pack_to_budget(pack, PACK_MAX_BYTES)


def _make_unavailable_envelope(item: str, reason: str) -> dict[str, object]:
    return {
        "type": TYPE_ID,
        "status": "unavailable",
        "provider": PROVIDER,
        "unchecked": [{"item": item, "reason": reason}],
        "pack": {
            "is_clean": False,
            "total_entries": 0,
            "staged_count": 0,
            "modified_count": 0,
            "untracked_count": 0,
            "conflicted_count": 0,
            "sample_paths": [],
        },
        "facts": [],
    }


def collect_git_status(repo_root: str | Path) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    git_bin = _find_git_executable()
    if git_bin is None:
        return _make_unavailable_envelope("git", "git executable not found on PATH")
    work_tree_err = _check_git_work_tree(git_bin, root)
    if work_tree_err is not None:
        return _make_unavailable_envelope("repo_root", work_tree_err)
    raw_status, status_err = _run_git_status(git_bin, root)
    if status_err is not None:
        return _make_unavailable_envelope("git_status", status_err)
    entries = _parse_porcelain_z(raw_status)
    facts = _build_facts(entries)
    pack = _build_pack(facts)
    return {
        "type": TYPE_ID,
        "status": "ok",
        "provider": PROVIDER,
        "unchecked": [],
        "pack": pack,
        "facts": facts,
    }
