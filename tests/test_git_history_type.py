"""Tests for zhiyimap.types.git_history_type (SPEC-GH-01 .. SPEC-GH-04)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from zhiyimap.types import git_history_type as ght
from zhiyimap.types.git_history_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    collect_git_history,
)

FORBIDDEN_LABEL_KEYS = {"risk", "hotspot", "severity", "tier", "grade", "level"}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    return repo


def _commit_files(repo: Path, rel_paths: list[str], message: str, seq: int) -> None:
    for rel in rel_paths:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{rel}:{seq}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)


def _pack_bytes(pack: dict[str, object]) -> int:
    return len(
        json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def _assert_no_forbidden_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            assert str(key).lower() not in FORBIDDEN_LABEL_KEYS
            _assert_no_forbidden_keys(value)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_forbidden_keys(item)


def _assert_v3_invariants(envelope: dict[str, object]) -> None:
    assert list(envelope.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert envelope["type"] == "git_history"
    assert envelope["provider"] == "git.cli"
    pack = envelope["pack"]
    assert isinstance(pack, dict)
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert len(pack["top_churn_files"]) <= PACK_TOP_K
    assert len(pack["top_cochange_pairs"]) <= PACK_TOP_K
    _assert_no_forbidden_keys(pack)
    _assert_no_forbidden_keys(envelope["facts"])


# GH-01: Invalid repo_root raises ValueError
@pytest.mark.parametrize(
    "bad_root",
    [
        "/nonexistent/path/for/zhiyimap_gh_01",
        "",
        "   ",
        None,
        123,
    ],
)
def test_gh01_invalid_repo_root_raises(bad_root: object) -> None:
    with pytest.raises(ValueError):
        collect_git_history(bad_root)  # type: ignore[arg-type]


def test_gh01_file_path_repo_root_raises(tmp_path: Path) -> None:
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_git_history(file_path)


# GH-02: Invalid max_commits raises ValueError
@pytest.mark.parametrize("bad_max", [0, -5, True, False, 1.5, "10"])
def test_gh02_invalid_max_commits_raises(tmp_path: Path, bad_max: object) -> None:
    with pytest.raises(ValueError):
        collect_git_history(tmp_path, max_commits=bad_max)  # type: ignore[arg-type]


# GH-03: git not installed -> unavailable
def test_gh03_git_not_installed_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    result = collect_git_history(tmp_path)
    _assert_v3_invariants(result)
    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert result["unchecked"] == [{"item": "git_history", "reason": "git_not_installed"}]
    assert result["pack"] == {
        "total_commits": 0,
        "observed_commits": 0,
        "is_shallow": False,
        "total_churn_files": 0,
        "total_cochange_pairs": 0,
        "top_churn_files": [],
        "top_cochange_pairs": [],
    }


# GH-04: Non-git directory -> unavailable
def test_gh04_non_git_directory_unavailable(tmp_path: Path) -> None:
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    result = collect_git_history(plain_dir)
    _assert_v3_invariants(result)
    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert result["unchecked"] == [{"item": "git_history", "reason": "not_a_git_repository"}]
    assert result["pack"]["total_commits"] == 0
    assert result["pack"]["observed_commits"] == 0


# GH-05: Unborn HEAD (zero commits) -> unavailable
def test_gh05_unborn_head_zero_commits_unavailable(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "empty_repo")
    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert result["unchecked"] == [{"item": "git_history", "reason": "no_commits"}]
    assert result["pack"]["total_commits"] == 0


# GH-06: Deterministic churn and co-change facts
def test_gh06_churn_and_cochange_deterministic_ok(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "normal_repo")
    _commit_files(repo, ["src/a.py", "src/b.py"], "c1", 1)
    _commit_files(repo, ["src/a.py", "src/b.py", "src/c.py"], "c2", 2)
    _commit_files(repo, ["src/a.py"], "c3", 3)

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "ok"
    assert result["unchecked"] == []

    facts = result["facts"]
    assert isinstance(facts, list)
    assert [f["data"] for f in facts] == [
        {"kind": "file_churn", "path": "src/a.py", "commit_count": 3},
        {"kind": "file_churn", "path": "src/b.py", "commit_count": 2},
        {"kind": "file_churn", "path": "src/c.py", "commit_count": 1},
        {"kind": "cochange_pair", "file_a": "src/a.py", "file_b": "src/b.py", "cochange_count": 2},
    ]

    for fact in facts:
        fid = fact["fact_id"]
        assert isinstance(fid, str)
        assert len(fid) == 12
        assert ":" not in fid
        assert fid == fid.lower()
        data = fact["data"]
        if data["kind"] == "file_churn":
            expected_id = hashlib.sha1(f"churn:{data['path']}".encode("utf-8")).hexdigest()[:12]
            assert fid == expected_id
            assert fact["source_ref"] == data["path"]
        else:
            expected_id = hashlib.sha1(
                f"cochange:{data['file_a']}:{data['file_b']}".encode("utf-8")
            ).hexdigest()[:12]
            assert fid == expected_id
            assert fact["source_ref"] == data["file_a"]
            assert data["file_a"] < data["file_b"]

    assert result["pack"] == {
        "total_commits": 3,
        "observed_commits": 3,
        "is_shallow": False,
        "total_churn_files": 3,
        "total_cochange_pairs": 1,
        "top_churn_files": [
            ["src/a.py", 3],
            ["src/b.py", 2],
            ["src/c.py", 1],
        ],
        "top_cochange_pairs": [
            ["src/a.py", "src/b.py", 2],
        ],
    }


# GH-07: Commits touching >20 files excluded from co-change, ==20 included
def test_gh07_cochange_skips_over_20_file_commits(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "bulk_repo")
    bulk_files = [f"bulk_{i:02d}.py" for i in range(21)]
    edge_files = [f"edge_{i:02d}.py" for i in range(20)]

    _commit_files(repo, bulk_files, "bulk1", 1)
    _commit_files(repo, bulk_files, "bulk2", 2)
    _commit_files(repo, edge_files, "edge1", 3)
    _commit_files(repo, edge_files, "edge2", 4)

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "ok"

    churn_map = {
        f["data"]["path"]: f["data"]["commit_count"]
        for f in result["facts"]
        if f["data"]["kind"] == "file_churn"
    }
    for bf in bulk_files:
        assert churn_map[bf] == 2
    for ef in edge_files:
        assert churn_map[ef] == 2

    cochange_pairs = {
        (f["data"]["file_a"], f["data"]["file_b"]): f["data"]["cochange_count"]
        for f in result["facts"]
        if f["data"]["kind"] == "cochange_pair"
    }
    assert all(not a.startswith("bulk_") and not b.startswith("bulk_") for a, b in cochange_pairs)
    # C(20, 2) = 190 pairs from the two 20-file commits
    assert len(cochange_pairs) == 190
    assert cochange_pairs[("edge_00.py", "edge_01.py")] == 2


# GH-08: Capped commit window -> partial disclosure
def test_gh08_capped_commit_window_partial_disclosure(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "capped_repo")
    for idx in range(5):
        _commit_files(repo, [f"f_{idx}.py"], f"c{idx}", idx)

    result = collect_git_history(repo, max_commits=2)
    _assert_v3_invariants(result)
    assert result["status"] == "partial"
    assert result["pack"]["total_commits"] == 5
    assert result["pack"]["observed_commits"] == 2
    assert result["pack"]["is_shallow"] is False
    assert result["unchecked"] == [{"item": "git_history", "reason": "commit_window_capped"}]


# GH-09: Shallow clone -> partial disclosure
def test_gh09_shallow_repository_partial_disclosure(tmp_path: Path) -> None:
    origin = _init_repo(tmp_path / "origin")
    for idx in range(3):
        _commit_files(origin, [f"m_{idx}.py"], f"c{idx}", idx)

    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", f"file://{origin}", str(shallow)],
        check=True,
        capture_output=True,
        text=True,
    )

    result = collect_git_history(shallow)
    _assert_v3_invariants(result)
    assert result["status"] == "partial"
    assert result["pack"]["is_shallow"] is True
    assert result["pack"]["total_commits"] == 1
    assert result["pack"]["observed_commits"] == 1
    assert result["unchecked"] == [{"item": "git_history", "reason": "shallow_repository"}]


# GH-10: Shallow + capped -> both disclosed in deterministic order
def test_gh10_shallow_and_capped_both_disclosed(tmp_path: Path) -> None:
    origin = _init_repo(tmp_path / "origin10")
    for idx in range(5):
        _commit_files(origin, [f"k_{idx}.py"], f"c{idx}", idx)

    shallow = tmp_path / "shallow10"
    subprocess.run(
        ["git", "clone", "--depth", "3", f"file://{origin}", str(shallow)],
        check=True,
        capture_output=True,
        text=True,
    )

    result = collect_git_history(shallow, max_commits=2)
    _assert_v3_invariants(result)
    assert result["status"] == "partial"
    assert result["pack"]["is_shallow"] is True
    assert result["pack"]["total_commits"] == 3
    assert result["pack"]["observed_commits"] == 2
    assert result["unchecked"] == [
        {"item": "git_history", "reason": "shallow_repository"},
        {"item": "git_history", "reason": "commit_window_capped"},
    ]


# GH-11: pack top-10 and <= 4096 byte budget deterministic tail backoff
def test_gh11_pack_top_k_and_byte_budget_backoff(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "long_paths_repo")
    deep_segment = "/".join(["subsegment_alpha_beta_gamma_delta"] * 9)
    long_paths = [f"{deep_segment}/file_{i:02d}_long_identifier.py" for i in range(12)]
    assert all(len(p.encode("utf-8")) > 300 for p in long_paths)

    # Touch all 12 files together twice -> 12 churn files, C(12, 2) = 66 cochange pairs
    _commit_files(repo, long_paths, "long1", 1)
    _commit_files(repo, long_paths, "long2", 2)

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "ok"

    pack = result["pack"]
    assert pack["total_churn_files"] == 12
    assert pack["total_cochange_pairs"] == 66
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert len(pack["top_churn_files"]) <= PACK_TOP_K
    assert len(pack["top_cochange_pairs"]) <= PACK_TOP_K
    # Since top_cochange_pairs are popped before top_churn_files, cochange must be trimmed first
    assert len(pack["top_cochange_pairs"]) == 0
    assert len(pack["top_churn_files"]) > 0


# Additional advisory & edge-case tests
def test_non_ascii_paths_verbatim_utf8(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "utf8_repo")
    utf8_a = "src/資料_模組.py"
    utf8_b = "src/設定_檔案.py"
    _commit_files(repo, [utf8_a, utf8_b], "u1", 1)
    _commit_files(repo, [utf8_a, utf8_b], "u2", 2)

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    churn_paths = [f["data"]["path"] for f in result["facts"] if f["data"]["kind"] == "file_churn"]
    assert utf8_a in churn_paths
    assert utf8_b in churn_paths


def test_empty_commit_counted_and_stray_lines_ignored(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "empty_commit_repo")
    _commit_files(repo, ["a.py"], "c1", 1)
    _git(repo, "commit", "--allow-empty", "-m", "empty_merge_like")

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "ok"
    assert result["pack"]["total_commits"] == 2
    assert result["pack"]["observed_commits"] == 2

    parsed = ght._parse_commit_files("stray_before_marker.py\n\nCOMMIT:abc\n\nCOMMIT:def\ndir\\x.py\n")
    assert parsed == [set(), {"dir/x.py"}]


def test_git_log_failure_returns_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "log_fail_repo")
    _commit_files(repo, ["a.py"], "c1", 1)
    monkeypatch.setattr(ght, "_fetch_git_log", lambda _root, _max: None)

    result = collect_git_history(repo)
    _assert_v3_invariants(result)
    assert result["status"] == "unavailable"
    assert result["unchecked"] == [{"item": "git_history", "reason": "git_log_failed"}]
