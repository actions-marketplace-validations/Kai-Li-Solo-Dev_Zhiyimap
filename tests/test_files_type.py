from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from zhiyimap.types.files_type import (
    DEFAULT_IGNORE_DIRS,
    PACK_MAX_BYTES,
    PACK_TOP_K,
    _trim_pack_to_budget,
    collect_files,
)


def _compact_pack_bytes(pack: dict[str, Any]) -> bytes:
    return json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def _assert_properties(
    result: dict[str, Any], *, extra_ignores: tuple[str, ...] = ()
) -> None:
    pack = result["pack"]
    # PROP-FT-01: pack <= 4096 bytes and every list field <= 10 items
    assert len(_compact_pack_bytes(pack)) <= PACK_MAX_BYTES
    for val in pack.values():
        if isinstance(val, list):
            assert len(val) <= PACK_TOP_K

    # PROP-FT-02 & PROP-FT-03: fact_id formula, ascending path order, zero ignored entries
    ignored = DEFAULT_IGNORE_DIRS | set(extra_ignores)
    paths: list[str] = []
    for fact in result["facts"]:
        posix_path = fact["data"]["path"]
        expected_id = hashlib.sha1(posix_path.encode("utf-8")).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert re.fullmatch(r"[0-9a-f]{12}", fact["fact_id"]) is not None
        assert ":" not in fact["fact_id"]
        assert fact["source_ref"] == posix_path
        parts = posix_path.split("/")
        assert not (set(parts[:-1]) & ignored)
        paths.append(posix_path)
    assert paths == sorted(paths)


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_ft01_empty_repo_envelope(tmp_path: Path) -> None:
    result = collect_files(tmp_path)
    assert set(result.keys()) == {
        "type",
        "status",
        "provider",
        "unchecked",
        "pack",
        "facts",
    }
    assert result["type"] == "files"
    assert result["status"] == "ok"
    assert result["provider"] == "os.walk"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_files": 0,
        "total_dirs": 0,
        "total_bytes": 0,
        "ignored_dirs_count": 0,
        "top_extensions": [],
        "top_dirs": [],
    }
    _assert_properties(result)


def test_ft02_canonical_facts_and_sha1_12_formula(tmp_path: Path) -> None:
    files = {
        "README.MD": "hello",
        ".gitignore": "*.pyc\n",
        "src/app.py": "print(1)\n",
        "src/sub/Util.PY": "x = 2\n",
    }
    _write_files(tmp_path, files)
    result = collect_files(str(tmp_path))

    assert result["status"] == "ok"
    paths = [f["data"]["path"] for f in result["facts"]]
    assert paths == [".gitignore", "README.MD", "src/app.py", "src/sub/Util.PY"]

    by_path = {f["data"]["path"]: f for f in result["facts"]}
    assert by_path[".gitignore"]["data"]["dir"] == "."
    assert by_path[".gitignore"]["data"]["ext"] == ""
    assert by_path[".gitignore"]["data"]["is_symlink"] is False

    assert by_path["README.MD"]["data"]["dir"] == "."
    assert by_path["README.MD"]["data"]["ext"] == ".md"
    assert by_path["README.MD"]["data"]["size_bytes"] == 5
    assert by_path["README.MD"]["data"]["is_symlink"] is False

    assert by_path["src/app.py"]["data"]["dir"] == "src"
    assert by_path["src/app.py"]["data"]["ext"] == ".py"
    assert by_path["src/app.py"]["data"]["is_symlink"] is False

    assert by_path["src/sub/Util.PY"]["data"]["dir"] == "src/sub"
    assert by_path["src/sub/Util.PY"]["data"]["ext"] == ".py"
    assert by_path["src/sub/Util.PY"]["data"]["is_symlink"] is False

    expected_bytes = sum(len(v.encode("utf-8")) for v in files.values())
    assert result["pack"]["total_files"] == 4
    assert result["pack"]["total_dirs"] == 2
    assert result["pack"]["total_bytes"] == expected_bytes
    assert result["pack"]["ignored_dirs_count"] == 0
    _assert_properties(result)


def test_ft03_default_and_extra_ignore_dirs(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            "main.py": "pass\n",
            ".git/config": "[core]\n",
            "node_modules/pkg/index.js": "export {}\n",
            "src/__pycache__/mod.cpython-311.pyc": "bin",
            "vendor/lib.py": "pass\n",
            "src/core.py": "pass\n",
        },
    )
    result = collect_files(tmp_path, extra_ignores=("vendor",))

    assert result["status"] == "ok"
    assert [f["data"]["path"] for f in result["facts"]] == ["main.py", "src/core.py"]
    assert result["pack"]["total_files"] == 2
    assert result["pack"]["total_dirs"] == 1
    assert result["pack"]["ignored_dirs_count"] == 4
    _assert_properties(result, extra_ignores=("vendor",))


def test_ft04_symlinks_file_and_dir_not_followed(tmp_path: Path) -> None:
    real_files = {
        "real.py": "x = 1\n",
        "target_dir/inside.py": "y = 2\n",
    }
    _write_files(tmp_path, real_files)
    os.symlink(tmp_path / "real.py", tmp_path / "link_file.PY")
    os.symlink(tmp_path / "target_dir", tmp_path / "link_dir")
    os.symlink(tmp_path / "target_dir", tmp_path / "link_dir.d")
    os.symlink(tmp_path / "does_not_exist.txt", tmp_path / "broken_link.txt")

    result = collect_files(tmp_path)
    assert result["status"] == "ok"
    assert [f["data"]["path"] for f in result["facts"]] == [
        "broken_link.txt",
        "link_dir",
        "link_dir.d",
        "link_file.PY",
        "real.py",
        "target_dir/inside.py",
    ]

    by_path = {f["data"]["path"]: f["data"] for f in result["facts"]}
    assert by_path["link_file.PY"] == {
        "path": "link_file.PY",
        "dir": ".",
        "ext": ".py",
        "size_bytes": 0,
        "is_symlink": True,
    }
    assert by_path["link_dir"] == {
        "path": "link_dir",
        "dir": ".",
        "ext": "",
        "size_bytes": 0,
        "is_symlink": True,
    }
    assert by_path["link_dir.d"] == {
        "path": "link_dir.d",
        "dir": ".",
        "ext": "",
        "size_bytes": 0,
        "is_symlink": True,
    }
    assert by_path["broken_link.txt"] == {
        "path": "broken_link.txt",
        "dir": ".",
        "ext": ".txt",
        "size_bytes": 0,
        "is_symlink": True,
    }

    expected_bytes = sum(len(v.encode("utf-8")) for v in real_files.values())
    assert result["pack"]["total_files"] == 6
    assert result["pack"]["total_dirs"] == 1
    assert result["pack"]["total_bytes"] == expected_bytes
    assert result["pack"]["ignored_dirs_count"] == 0
    _assert_properties(result)


def test_ft05_ignore_before_symlink_precedence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_files(repo, {"app.py": "pass\n"})

    ext_nm = tmp_path / "ext_nm"
    ext_vendor = tmp_path / "ext_vendor"
    ext_nm.mkdir()
    ext_vendor.mkdir()
    (ext_nm / "pkg.js").write_text("1", encoding="utf-8")
    (ext_vendor / "lib.py").write_text("2", encoding="utf-8")

    os.symlink(ext_nm, repo / "node_modules")
    os.symlink(ext_vendor, repo / "linked_vendor")

    result = collect_files(repo, extra_ignores=("linked_vendor",))
    assert result["status"] == "ok"
    assert [f["data"]["path"] for f in result["facts"]] == ["app.py"]
    assert result["pack"]["total_files"] == 1
    assert result["pack"]["total_dirs"] == 0
    assert result["pack"]["ignored_dirs_count"] == 2
    _assert_properties(result, extra_ignores=("linked_vendor",))


def test_ft06_pack_top_k_cap_and_tiebreak(tmp_path: Path) -> None:
    for i in range(1, 13):
        d = tmp_path / f"d{i:02d}"
        d.mkdir()
        (d / f"file.e{i:02d}").write_text("a", encoding="utf-8")

    result = collect_files(tmp_path)
    pack = result["pack"]
    assert result["status"] == "ok"
    assert pack["total_files"] == 12
    assert pack["total_dirs"] == 12
    assert len(pack["top_extensions"]) == 10
    assert len(pack["top_dirs"]) == 10
    assert pack["top_extensions"] == [[f".e{i:02d}", 1] for i in range(1, 11)]
    assert pack["top_dirs"] == [[f"d{i:02d}", 1] for i in range(1, 11)]
    _assert_properties(result)


def test_ft07_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    seg = "a" * 80
    for i in range(10):
        nested = tmp_path / f"p{i}" / seg / seg / seg / seg / seg
        nested.mkdir(parents=True)
        (nested / f"f{i}.py").write_text("x", encoding="utf-8")

    result = collect_files(tmp_path)
    pack = result["pack"]
    assert result["status"] == "ok"
    assert len(_compact_pack_bytes(pack)) <= PACK_MAX_BYTES
    assert len(pack["top_dirs"]) < 10
    assert pack["top_extensions"] == [[".py", 10]]
    assert pack["total_files"] == 10
    assert pack["total_dirs"] == 60
    assert pack["total_bytes"] == 10
    _assert_properties(result)


def test_ft07_pack_byte_budget_exhausts_top_dirs_then_trims_top_extensions() -> None:
    pack: dict[str, Any] = {
        "total_files": 25,
        "total_dirs": 10,
        "total_bytes": 12345,
        "ignored_dirs_count": 3,
        "top_dirs": [[f"dir_{i}/" + ("d" * 200), 1] for i in range(10)],
        "top_extensions": [[f".ext{i}_" + ("x" * 500), 1] for i in range(10)],
    }
    assert len(_compact_pack_bytes(pack)) > PACK_MAX_BYTES
    _trim_pack_to_budget(pack)
    assert len(_compact_pack_bytes(pack)) <= PACK_MAX_BYTES
    assert pack["top_dirs"] == []
    assert 0 < len(pack["top_extensions"]) < 10
    assert pack["top_extensions"] == [
        [f".ext{i}_" + ("x" * 500), 1] for i in range(len(pack["top_extensions"]))
    ]
    assert pack["total_files"] == 25
    assert pack["total_dirs"] == 10
    assert pack["total_bytes"] == 12345
    assert pack["ignored_dirs_count"] == 3


def test_ft08_unreadable_walk_onerror_and_none_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_files(tmp_path, {"ok.py": "pass\n"})
    real_walk = os.walk

    def fake_walk(top: str, **kwargs: Any):
        onerror = kwargs.get("onerror")
        if onerror is not None:
            onerror(PermissionError(13, "Permission denied", os.path.join(top, "secret")))
            onerror(OSError("synthetic error without filename"))
        yield from real_walk(top, **kwargs)

    monkeypatch.setattr(os, "walk", fake_walk)
    result = collect_files(tmp_path)

    assert result["status"] == "partial"
    assert [f["data"]["path"] for f in result["facts"]] == ["ok.py"]
    assert len(result["unchecked"]) == 2
    items = [entry["item"] for entry in result["unchecked"]]
    assert items == [".", "secret"]
    for entry in result["unchecked"]:
        assert set(entry.keys()) == {"item", "reason"}
        assert entry["reason"]
    _assert_properties(result)


def test_ft08_unreadable_lstat_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_files(tmp_path, {"ok.py": "pass\n", "secret/hidden.py": "pass\n"})
    real_lstat = os.lstat

    def fake_lstat(path: str | os.PathLike[str], *args: Any, **kwargs: Any):
        if os.fspath(path).endswith("hidden.py"):
            raise PermissionError(13, "Permission denied", os.fspath(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    result = collect_files(tmp_path)

    assert result["status"] == "partial"
    assert [f["data"]["path"] for f in result["facts"]] == ["ok.py"]
    assert len(result["unchecked"]) == 1
    assert result["unchecked"][0]["item"] == "secret/hidden.py"
    assert "PermissionError" in result["unchecked"][0]["reason"]
    _assert_properties(result)


def test_ft09_invalid_repo_root_missing() -> None:
    with pytest.raises(ValueError):
        collect_files("/nonexistent/path/for/zhiyimap_ft_09")


def test_ft10_invalid_repo_root_is_file(tmp_path: Path) -> None:
    f = tmp_path / "not_a_dir.txt"
    f.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_files(f)


def test_ft11_invalid_repo_root_empty_string() -> None:
    with pytest.raises(ValueError):
        collect_files("   ")
    with pytest.raises(ValueError):
        collect_files(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        collect_files(".", extra_ignores=(123,))  # type: ignore[arg-type]
