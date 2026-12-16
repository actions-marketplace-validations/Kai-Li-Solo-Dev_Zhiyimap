from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from zhiyimap.types import git_status_type
from zhiyimap.types.git_status_type import (
    CONFLICT_XY,
    PACK_MAX_BYTES,
    PACK_TOP_K,
    _build_pack,
    _parse_porcelain_z,
    collect_git_status,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(repo: Path, committed_files: dict[str, str]) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "builder@example.com")
    _git(repo, "config", "user.name", "Blind Builder")
    for rel, content in committed_files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    if committed_files:
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "initial commit")
    return repo


def _assert_properties(result: dict[str, object]) -> None:
    assert set(result.keys()) == {"type", "status", "provider", "unchecked", "pack", "facts"}
    assert result["type"] == "git_status"
    assert result["provider"] == "git.cli"

    pack = result["pack"]
    assert isinstance(pack, dict)
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(raw) <= PACK_MAX_BYTES
    sample_paths = pack["sample_paths"]
    assert isinstance(sample_paths, list)
    assert len(sample_paths) <= PACK_TOP_K
    assert sample_paths == sorted(set(sample_paths))
    for p in sample_paths:
        assert "\\" not in p

    facts = result["facts"]
    assert isinstance(facts, list)
    keys_seen = []
    for fact in facts:
        data = fact["data"]
        expected_id = hashlib.sha1(f"{data['xy']}:{data['path']}".encode("utf-8")).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert len(fact["fact_id"]) == 12
        assert ":" not in fact["fact_id"]
        assert fact["fact_id"] == fact["fact_id"].lower()
        assert fact["source_ref"] == data["path"]
        keys_seen.append((data["path"], data["xy"]))
    assert keys_seen == sorted(keys_seen)


# GS-01: Non-existent repo_root raises ValueError
def test_gs_01_invalid_repo_root_missing() -> None:
    with pytest.raises(ValueError):
        collect_git_status("/nonexistent/path/for/zhiyimap_gs_01")


# GS-02: Regular file as repo_root raises ValueError
def test_gs_02_invalid_repo_root_is_file(tmp_path: Path) -> None:
    f = tmp_path / "not_a_dir.txt"
    f.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_git_status(f)


# GS-03: Empty/whitespace string or non-str/Path raises ValueError
@pytest.mark.parametrize("bad_root", ["", "   ", None, 123, ["."]])
def test_gs_03_invalid_repo_root_empty_and_wrong_type(bad_root: object) -> None:
    with pytest.raises(ValueError):
        collect_git_status(bad_root)  # type: ignore[arg-type]


# GS-04: Unavailable when git missing
def test_gs_04_unavailable_when_git_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git_status_type.shutil, "which", lambda _cmd: None)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "unavailable"
    assert len(result["unchecked"]) == 1
    assert set(result["unchecked"][0].keys()) == {"item", "reason"}
    assert result["facts"] == []
    assert result["pack"] == {
        "is_clean": False,
        "total_entries": 0,
        "staged_count": 0,
        "modified_count": 0,
        "untracked_count": 0,
        "conflicted_count": 0,
        "sample_paths": [],
    }


# GS-05: Unavailable when not inside a git work tree
def test_gs_05_unavailable_when_not_git_repo(tmp_path: Path) -> None:
    non_repo = tmp_path / "plain_dir"
    non_repo.mkdir()
    (non_repo / "plain.txt").write_text("not a repo\n", encoding="utf-8")
    result = collect_git_status(non_repo)
    _assert_properties(result)
    assert result["status"] == "unavailable"
    assert len(result["unchecked"]) == 1
    assert result["facts"] == []
    assert result["pack"] == {
        "is_clean": False,
        "total_entries": 0,
        "staged_count": 0,
        "modified_count": 0,
        "untracked_count": 0,
        "conflicted_count": 0,
        "sample_paths": [],
    }


# GS-06: Unavailable on subprocess timeout, OSError, or non-zero exit
def test_gs_06_unavailable_on_subprocess_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_timeout(*_args: object, **_kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd=["git"], timeout=15)

    monkeypatch.setattr(git_status_type.subprocess, "run", _raise_timeout)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "unavailable"
    assert len(result["unchecked"]) == 1
    assert result["facts"] == []
    assert result["pack"]["total_entries"] == 0


def test_gs_06_unavailable_on_subprocess_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_oserror(*_args: object, **_kwargs: object) -> object:
        raise OSError("permission denied")

    monkeypatch.setattr(git_status_type.subprocess, "run", _raise_oserror)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "unavailable"
    assert len(result["unchecked"]) == 1
    assert result["facts"] == []


def test_gs_06_unavailable_on_git_status_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "true\n", "")
        return subprocess.CompletedProcess(cmd, 128, "", "fatal: corrupt index")

    monkeypatch.setattr(git_status_type.subprocess, "run", _fake_run)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "unavailable"
    assert len(result["unchecked"]) == 1
    assert result["unchecked"][0]["item"] == "git_status"
    assert "corrupt index" in result["unchecked"][0]["reason"]
    assert result["facts"] == []
    assert result["pack"]["total_entries"] == 0


# GS-07: Clean git repo
def test_gs_07_clean_git_repo(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "clean_repo", {"README.md": "clean repo\n"})
    result = collect_git_status(str(repo))
    _assert_properties(result)
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "is_clean": True,
        "total_entries": 0,
        "staged_count": 0,
        "modified_count": 0,
        "untracked_count": 0,
        "conflicted_count": 0,
        "sample_paths": [],
    }


# GS-08: Staged, modified, dual, and untracked entries
def test_gs_08_staged_modified_dual_and_untracked(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "dirty_repo",
        {
            "a_staged.py": "v1\n",
            "b_modified.py": "v1\n",
            "c_dual.py": "v1\n",
        },
    )
    (repo / "a_staged.py").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "a_staged.py")

    (repo / "b_modified.py").write_text("v2\n", encoding="utf-8")

    (repo / "c_dual.py").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "c_dual.py")
    (repo / "c_dual.py").write_text("v3\n", encoding="utf-8")

    untracked = repo / "d_new" / "untracked.py"
    untracked.parent.mkdir(parents=True, exist_ok=True)
    untracked.write_text("new\n", encoding="utf-8")

    result = collect_git_status(repo)
    _assert_properties(result)
    assert result["status"] == "ok"
    assert result["unchecked"] == []

    paths = [f["data"]["path"] for f in result["facts"]]
    assert paths == ["a_staged.py", "b_modified.py", "c_dual.py", "d_new/untracked.py"]

    by_path = {f["data"]["path"]: f["data"] for f in result["facts"]}
    assert by_path["a_staged.py"] == {
        "path": "a_staged.py",
        "xy": "M ",
        "staged": True,
        "modified": False,
        "untracked": False,
        "conflicted": False,
    }
    assert by_path["b_modified.py"] == {
        "path": "b_modified.py",
        "xy": " M",
        "staged": False,
        "modified": True,
        "untracked": False,
        "conflicted": False,
    }
    assert by_path["c_dual.py"] == {
        "path": "c_dual.py",
        "xy": "MM",
        "staged": True,
        "modified": True,
        "untracked": False,
        "conflicted": False,
    }
    assert by_path["d_new/untracked.py"] == {
        "path": "d_new/untracked.py",
        "xy": "??",
        "staged": False,
        "modified": False,
        "untracked": True,
        "conflicted": False,
    }
    assert result["pack"] == {
        "is_clean": False,
        "total_entries": 4,
        "staged_count": 2,
        "modified_count": 2,
        "untracked_count": 1,
        "conflicted_count": 0,
        "sample_paths": ["a_staged.py", "b_modified.py", "c_dual.py", "d_new/untracked.py"],
    }


# GS-09: Renamed and special-char paths NUL-delimited
def test_gs_09_renamed_and_special_char_paths(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "rename_repo",
        {"old name.txt": "content line 1\ncontent line 2\n"},
    )
    dest_dir = repo / "dir with spaces"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_rel = 'dir with spaces/new "quoted" name.txt'
    _git(repo, "mv", "old name.txt", dest_rel)

    unicode_file = repo / "notes" / "café file.md"
    unicode_file.parent.mkdir(parents=True, exist_ok=True)
    unicode_file.write_text("bonjour\n", encoding="utf-8")

    result = collect_git_status(repo)
    _assert_properties(result)
    assert result["status"] == "ok"

    paths = [f["data"]["path"] for f in result["facts"]]
    assert paths == [dest_rel, "notes/café file.md"]
    assert "old name.txt" not in paths

    by_path = {f["data"]["path"]: f["data"] for f in result["facts"]}
    assert by_path[dest_rel]["xy"] == "R "
    assert by_path[dest_rel]["staged"] is True
    assert by_path[dest_rel]["modified"] is False
    assert by_path["notes/café file.md"]["xy"] == "??"
    assert by_path["notes/café file.md"]["untracked"] is True

    assert result["pack"]["is_clean"] is False
    assert result["pack"]["total_entries"] == 2
    assert result["pack"]["staged_count"] == 1
    assert result["pack"]["untracked_count"] == 1


# GS-10: Conflicted entries (all 7 codes)
def test_gs_10_conflicted_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = "UU conflict_both.py\0AA conflict_added.py\0UD conflict_del.py\0"

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "true\n", "")
        return subprocess.CompletedProcess(cmd, 0, payload, "")

    monkeypatch.setattr(git_status_type.subprocess, "run", _fake_run)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "ok"
    assert [f["data"]["path"] for f in result["facts"]] == [
        "conflict_added.py",
        "conflict_both.py",
        "conflict_del.py",
    ]
    for fact in result["facts"]:
        data = fact["data"]
        assert data["conflicted"] is True
        assert data["staged"] is False
        assert data["modified"] is False
        assert data["untracked"] is False

    assert result["pack"]["is_clean"] is False
    assert result["pack"]["total_entries"] == 3
    assert result["pack"]["staged_count"] == 0
    assert result["pack"]["modified_count"] == 0
    assert result["pack"]["untracked_count"] == 0
    assert result["pack"]["conflicted_count"] == 3


def test_gs_10_all_seven_conflict_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = "".join(f"{xy} file_{xy}.txt\0" for xy in sorted(CONFLICT_XY))

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "true\n", "")
        return subprocess.CompletedProcess(cmd, 0, payload, "")

    monkeypatch.setattr(git_status_type.subprocess, "run", _fake_run)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["pack"]["conflicted_count"] == 7
    assert result["pack"]["staged_count"] == 0
    assert result["pack"]["modified_count"] == 0
    assert result["pack"]["untracked_count"] == 0


# GS-11: sample_paths capped at top 10 unique sorted paths
def test_gs_11_pack_sample_paths_top_k_cap(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "many_files", {"base.txt": "base\n"})
    for idx in range(1, 16):
        (repo / f"f{idx:02d}.txt").write_text(f"{idx}\n", encoding="utf-8")

    result = collect_git_status(repo)
    _assert_properties(result)
    assert result["status"] == "ok"
    assert result["pack"]["is_clean"] is False
    assert result["pack"]["total_entries"] == 15
    assert result["pack"]["untracked_count"] == 15
    assert len(result["pack"]["sample_paths"]) == 10
    assert result["pack"]["sample_paths"] == [f"f{idx:02d}.txt" for idx in range(1, 11)]


# GS-12: Pack byte budget deterministic tail backoff
def test_gs_12_pack_byte_budget_deterministic_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long_paths = [f"p{idx:02d}/" + ("a" * 500) + ".txt" for idx in range(10)]
    payload = "".join(f"?? {p}\0" for p in long_paths)

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "true\n", "")
        return subprocess.CompletedProcess(cmd, 0, payload, "")

    monkeypatch.setattr(git_status_type.subprocess, "run", _fake_run)
    result = collect_git_status(tmp_path)
    _assert_properties(result)
    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["total_entries"] == 10
    assert pack["untracked_count"] == 10
    assert 0 < len(pack["sample_paths"]) < 10
    assert pack["sample_paths"] == long_paths[: len(pack["sample_paths"])]


# Advisory 1: Safe cursor advancement on truncated/malformed rename/copy payloads
def test_parse_porcelain_z_truncated_rename_and_malformed_tokens() -> None:
    # Truncated rename with no trailing ORIG_PATH should not raise IndexError
    assert _parse_porcelain_z("R  new_only.txt") == [("new_only.txt", "R ")]
    # Rename followed by ORIG_PATH consumes ORIG_PATH cleanly
    assert _parse_porcelain_z("C  copied.txt\0orig.txt\0?? extra.txt\0") == [
        ("copied.txt", "C "),
        ("extra.txt", "??"),
    ]
    # Short/malformed tokens are skipped safely
    assert _parse_porcelain_z("\0x\0ab\0M \0 M ok.py\0") == [("ok.py", " M")]


# Advisory 2: Deduplicate sample_paths before trimming
def test_build_pack_deduplicates_sample_paths() -> None:
    facts = [
        {
            "fact_id": "aaaaaaaaaaaa",
            "source_ref": "dup.py",
            "data": {
                "path": "dup.py",
                "xy": "M ",
                "staged": True,
                "modified": False,
                "untracked": False,
                "conflicted": False,
            },
        },
        {
            "fact_id": "bbbbbbbbbbbb",
            "source_ref": "dup.py",
            "data": {
                "path": "dup.py",
                "xy": " M",
                "staged": False,
                "modified": True,
                "untracked": False,
                "conflicted": False,
            },
        },
    ]
    pack = _build_pack(facts)
    assert pack["total_entries"] == 2
    assert pack["sample_paths"] == ["dup.py"]
