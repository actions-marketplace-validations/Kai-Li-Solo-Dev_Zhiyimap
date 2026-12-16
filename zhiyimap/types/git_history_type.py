"""Zhiyimap v3 git_history Domain Type (Layer 1, read-only git CLI)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess

TYPE_ID: str = "git_history"
PROVIDER: str = "git.cli"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
DEFAULT_MAX_COMMITS: int = 200
COCHANGE_MIN_FILES: int = 2
COCHANGE_MAX_FILES: int = 20
COCHANGE_MIN_COUNT: int = 2
GIT_TIMEOUT_SECONDS: int = 30
COMMIT_MARKER: str = "COMMIT:"


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must not be empty")
    resolved = Path(repo_root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return resolved


def _validate_max_commits(max_commits: int) -> None:
    if isinstance(max_commits, bool) or not isinstance(max_commits, int) or max_commits < 1:
        raise ValueError("max_commits must be an int >= 1")


def _run_git(repo_root: Path, args: list[str]) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
        return completed.returncode, completed.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _count_total_commits(repo_root: Path) -> int:
    rc, stdout = _run_git(repo_root, ["rev-list", "--count", "HEAD"])
    if rc != 0:
        return 0
    try:
        return max(0, int(stdout.strip()))
    except ValueError:
        return 0


def _preflight_git_repo(repo_root: Path) -> tuple[int, str | None]:
    if shutil.which("git") is None:
        return 0, "git_not_installed"
    rc, stdout = _run_git(repo_root, ["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or stdout.strip().lower() != "true":
        return 0, "not_a_git_repository"
    total_commits = _count_total_commits(repo_root)
    if total_commits <= 0:
        return 0, "no_commits"
    return total_commits, None


def _is_shallow_repo(repo_root: Path) -> bool:
    rc, stdout = _run_git(repo_root, ["rev-parse", "--is-shallow-repository"])
    return rc == 0 and stdout.strip().lower() == "true"


def _fetch_git_log(repo_root: Path, max_commits: int) -> str | None:
    args = [
        "-c", "core.quotePath=false",
        "log", "-n", str(max_commits), "--name-only", f"--format={COMMIT_MARKER}%H",
    ]
    rc, stdout = _run_git(repo_root, args)
    return stdout if rc == 0 else None


def _normalize_posix_path(raw_path: str) -> str:
    return raw_path.strip().replace("\\", "/")


def _parse_commit_files(log_output: str) -> list[set[str]]:
    commits: list[set[str]] = []
    for raw_line in log_output.splitlines():
        line = _normalize_posix_path(raw_line)
        if not line:
            continue
        if line.startswith(COMMIT_MARKER):
            commits.append(set())
            continue
        if commits:
            commits[-1].add(line)
    return commits


def _record_commit_pairs(unique_files: set[str], cochange_counts: dict[tuple[str, str], int]) -> None:
    if not (COCHANGE_MIN_FILES <= len(unique_files) <= COCHANGE_MAX_FILES):
        return
    ordered = sorted(unique_files)
    for idx, file_a in enumerate(ordered):
        for file_b in ordered[idx + 1 :]:
            pair = (file_a, file_b)
            cochange_counts[pair] = cochange_counts.get(pair, 0) + 1


def _count_churn_and_cochange(
    commits: list[set[str]],
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    churn_counts: dict[str, int] = {}
    cochange_counts: dict[tuple[str, str], int] = {}
    for unique_files in commits:
        for path in unique_files:
            churn_counts[path] = churn_counts.get(path, 0) + 1
        _record_commit_pairs(unique_files, cochange_counts)
    return churn_counts, cochange_counts


def _compute_fact_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _build_churn_facts(churn_counts: dict[str, int]) -> list[dict[str, object]]:
    ordered = sorted(churn_counts.items(), key=lambda item: (-item[1], item[0]))
    facts: list[dict[str, object]] = []
    for path, commit_count in ordered:
        facts.append({
            "fact_id": _compute_fact_id(f"churn:{path}"),
            "source_ref": path,
            "data": {
                "kind": "file_churn",
                "path": path,
                "commit_count": commit_count,
            },
        })
    return facts


def _build_cochange_facts(cochange_counts: dict[tuple[str, str], int]) -> list[dict[str, object]]:
    eligible = filter(lambda item: item[1] >= COCHANGE_MIN_COUNT, cochange_counts.items())
    ordered = sorted(eligible, key=lambda item: (-item[1], item[0][0], item[0][1]))
    facts: list[dict[str, object]] = []
    for (file_a, file_b), count in ordered:
        facts.append({
            "fact_id": _compute_fact_id(f"cochange:{file_a}:{file_b}"),
            "source_ref": file_a,
            "data": {
                "kind": "cochange_pair",
                "file_a": file_a,
                "file_b": file_b,
                "cochange_count": count,
            },
        })
    return facts


def _build_unchecked(is_shallow: bool, observed_commits: int, total_commits: int) -> list[dict[str, str]]:
    unchecked: list[dict[str, str]] = []
    if is_shallow:
        unchecked.append({"item": TYPE_ID, "reason": "shallow_repository"})
    if observed_commits < total_commits:
        unchecked.append({"item": TYPE_ID, "reason": "commit_window_capped"})
    return unchecked


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(encoded.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int) -> None:
    for key in ("top_cochange_pairs", "top_churn_files"):
        entries: list[object] = pack[key]  # type: ignore[assignment]
        while entries and _pack_byte_size(pack) > max_bytes:
            entries.pop()


def _build_pack(
    total_commits: int, observed_commits: int, is_shallow: bool,
    churn_facts: list[dict[str, object]], cochange_facts: list[dict[str, object]],
) -> dict[str, object]:
    top_churn = [[f["data"]["path"], f["data"]["commit_count"]] for f in churn_facts[:PACK_TOP_K]]
    top_cochange = [
        [f["data"]["file_a"], f["data"]["file_b"], f["data"]["cochange_count"]]
        for f in cochange_facts[:PACK_TOP_K]
    ]
    pack: dict[str, object] = {
        "total_commits": total_commits,
        "observed_commits": observed_commits,
        "is_shallow": is_shallow,
        "total_churn_files": len(churn_facts),
        "total_cochange_pairs": len(cochange_facts),
        "top_churn_files": top_churn,
        "top_cochange_pairs": top_cochange,
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack


def _unavailable_envelope(reason: str) -> dict[str, object]:
    return {
        "type": TYPE_ID,
        "status": "unavailable",
        "provider": PROVIDER,
        "unchecked": [{"item": TYPE_ID, "reason": reason}],
        "pack": {
            "total_commits": 0,
            "observed_commits": 0,
            "is_shallow": False,
            "total_churn_files": 0,
            "total_cochange_pairs": 0,
            "top_churn_files": [],
            "top_cochange_pairs": [],
        },
        "facts": [],
    }


def collect_git_history(repo_root: str | Path, *, max_commits: int = DEFAULT_MAX_COMMITS) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    _validate_max_commits(max_commits)
    total_commits, reason = _preflight_git_repo(root)
    if reason is not None:
        return _unavailable_envelope(reason)
    log_output = _fetch_git_log(root, max_commits)
    if log_output is None:
        return _unavailable_envelope("git_log_failed")
    commits = _parse_commit_files(log_output)
    if not commits:
        return _unavailable_envelope("no_commits")
    is_shallow = _is_shallow_repo(root)
    churn_counts, cochange_counts = _count_churn_and_cochange(commits)
    churn_facts = _build_churn_facts(churn_counts)
    cochange_facts = _build_cochange_facts(cochange_counts)
    unchecked = _build_unchecked(is_shallow, len(commits), total_commits)
    pack = _build_pack(total_commits, len(commits), is_shallow, churn_facts, cochange_facts)
    return {
        "type": TYPE_ID, "status": "partial" if unchecked else "ok",
        "provider": PROVIDER, "unchecked": unchecked,
        "pack": pack, "facts": churn_facts + cochange_facts,
    }
