from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from zhiyimap.types.imports_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    PROVIDER,
    TYPE_ID,
    collect_imports,
)


def _make_files_envelope(entries: list[dict[str, object]]) -> dict[str, object]:
    facts = []
    for entry in entries:
        path = str(entry["path"])
        ext = str(entry.get("ext", Path(path).suffix))
        is_symlink = bool(entry.get("is_symlink", False))
        facts.append({
            "fact_id": hashlib.sha1(path.encode("utf-8")).hexdigest()[:12],
            "source_ref": path,
            "data": {"path": path, "ext": ext, "is_symlink": is_symlink},
        })
    return {
        "type": "files",
        "status": "ok",
        "provider": "fs.walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _pack_bytes(pack: dict[str, object]) -> int:
    return len(
        json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def _assert_properties(envelope: dict[str, object]) -> None:
    pack = envelope["pack"]
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert len(pack["top_fan_in"]) <= PACK_TOP_K
    assert len(pack["top_fan_out"]) <= PACK_TOP_K

    seen_pairs: list[tuple[str, str]] = []
    for fact in envelope["facts"]:
        data = fact["data"]
        expected_id = hashlib.sha1(
            f"{data['path']}->{data['target']}".encode("utf-8")
        ).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert len(fact["fact_id"]) == 12
        assert fact["fact_id"] == fact["fact_id"].lower()
        assert ":" not in fact["fact_id"]
        assert fact["source_ref"] == data["path"]
        seen_pairs.append((data["path"], data["target"]))
    assert seen_pairs == sorted(seen_pairs)
    assert len(seen_pairs) == len(set(seen_pairs))


def test_it_01_empty_files_envelope(tmp_path: Path) -> None:
    env = _make_files_envelope([])
    res = collect_imports(tmp_path, env)
    assert list(res.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert res["type"] == TYPE_ID == "imports"
    assert res["status"] == "ok"
    assert res["provider"] == PROVIDER == "python.ast"
    assert res["unchecked"] == []
    assert res["facts"] == []
    assert res["pack"] == {
        "total_edges": 0,
        "parsed_files": 0,
        "unique_targets": 0,
        "top_fan_in": [],
        "top_fan_out": [],
    }
    _assert_properties(res)


def test_it_02_readonly_no_walk_no_mutation(tmp_path: Path) -> None:
    (tmp_path / "listed.py").write_text("import json\n", encoding="utf-8")
    (tmp_path / "unlisted.py").write_text("import os\n", encoding="utf-8")
    env = _make_files_envelope([{"path": "listed.py"}])
    snapshot = copy.deepcopy(env)

    res = collect_imports(tmp_path, env)

    assert env == snapshot
    assert res["status"] == "ok"
    assert [(f["data"]["path"], f["data"]["target"]) for f in res["facts"]] == [
        ("listed.py", "json")
    ]
    assert res["pack"]["total_edges"] == 1
    assert res["pack"]["parsed_files"] == 1
    assert res["pack"]["unique_targets"] == 1
    _assert_properties(res)


def test_it_03_import_and_from_import_extraction(tmp_path: Path) -> None:
    mod_path = tmp_path / "pkg" / "mod.py"
    mod_path.parent.mkdir(parents=True)
    mod_path.write_text(
        "import os, sys as system\n"
        "from pathlib import Path\n"
        "from . import helpers\n"
        "from ..core import engine\n",
        encoding="utf-8",
    )
    env = _make_files_envelope([{"path": "pkg/mod.py"}])
    res = collect_imports(tmp_path, env)

    assert res["status"] == "ok"
    assert [f["data"] for f in res["facts"]] == [
        {"path": "pkg/mod.py", "target": ".", "kind": "from_import", "line": 3},
        {"path": "pkg/mod.py", "target": "..core", "kind": "from_import", "line": 4},
        {"path": "pkg/mod.py", "target": "os", "kind": "import", "line": 1},
        {"path": "pkg/mod.py", "target": "pathlib", "kind": "from_import", "line": 2},
        {"path": "pkg/mod.py", "target": "sys", "kind": "import", "line": 1},
    ]
    pathlib_importers = [
        f["data"]["path"] for f in res["facts"] if f["data"]["target"] == "pathlib"
    ]
    core_importers = [
        f["data"]["path"] for f in res["facts"] if f["data"]["target"] == "..core"
    ]
    assert pathlib_importers == ["pkg/mod.py"]
    assert core_importers == ["pkg/mod.py"]
    _assert_properties(res)


def test_it_04_duplicate_target_keeps_earliest_line(tmp_path: Path) -> None:
    (tmp_path / "dup.py").write_text(
        "def f():\n"
        "    import json\n"
        "\n"
        "from json import loads\n"
        "import json\n",
        encoding="utf-8",
    )
    env = _make_files_envelope([{"path": "dup.py"}])
    res = collect_imports(tmp_path, env)

    assert res["status"] == "ok"
    assert [f["data"] for f in res["facts"]] == [
        {"path": "dup.py", "target": "json", "kind": "import", "line": 2}
    ]
    assert res["pack"]["total_edges"] == 1
    assert res["pack"]["parsed_files"] == 1
    assert res["pack"]["unique_targets"] == 1
    _assert_properties(res)


def test_it_05_symlinks_and_non_code_skipped(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("import math\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# docs\n", encoding="utf-8")
    (tmp_path / "config.json").write_text("{}\n", encoding="utf-8")
    env = _make_files_envelope([
        {"path": "app.py"},
        {"path": "README.md"},
        {"path": "config.json"},
        {"path": "link.py", "ext": ".py", "is_symlink": True},
        {"path": "link.c", "ext": ".c", "is_symlink": True},
    ])
    res = collect_imports(tmp_path, env)

    assert res["status"] == "ok"
    assert res["unchecked"] == []
    assert [(f["data"]["path"], f["data"]["target"]) for f in res["facts"]] == [
        ("app.py", "math")
    ]
    assert res["pack"]["total_edges"] == 1
    assert res["pack"]["parsed_files"] == 1
    assert res["pack"]["unique_targets"] == 1
    _assert_properties(res)


def test_it_06_non_python_code_no_regex_partial(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text("import ast\n", encoding="utf-8")
    (tmp_path / "native").mkdir()
    (tmp_path / "native" / "kernel.cu").write_text("#include <cuda_runtime.h>\n", encoding="utf-8")
    (tmp_path / "native" / "helper.c").write_text("#include <stdio.h>\n", encoding="utf-8")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.ts").write_text("import x from 'y';\n", encoding="utf-8")

    env = _make_files_envelope([
        {"path": "main.py"},
        {"path": "native/kernel.cu"},
        {"path": "native/helper.c"},
        {"path": "web/index.ts"},
    ])
    res = collect_imports(tmp_path, env)

    assert res["status"] == "partial"
    assert [(f["data"]["path"], f["data"]["target"]) for f in res["facts"]] == [
        ("main.py", "ast")
    ]
    assert res["unchecked"] == [
        {"item": "native/helper.c", "reason": "no_language_provider:.c"},
        {"item": "native/kernel.cu", "reason": "no_language_provider:.cu"},
        {"item": "web/index.ts", "reason": "no_language_provider:.ts"},
    ]
    assert res["pack"]["total_edges"] == 1
    assert res["pack"]["parsed_files"] == 1
    assert res["pack"]["unique_targets"] == 1
    _assert_properties(res)


def test_it_07_syntax_error_oserror_and_nul_bytes_unavailable(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    (tmp_path / "nul_file.py").write_bytes(b"import os\x00\n")
    env = _make_files_envelope([
        {"path": "broken.py"},
        {"path": "missing.py"},
        {"path": "nul_file.py"},
    ])
    res = collect_imports(tmp_path, env)

    assert res["status"] == "unavailable"
    assert res["facts"] == []
    assert [u["item"] for u in res["unchecked"]] == ["broken.py", "missing.py", "nul_file.py"]
    assert res["unchecked"][0]["reason"].startswith("SyntaxError:")
    assert res["unchecked"][1]["reason"].startswith("FileNotFoundError:")
    assert res["unchecked"][2]["reason"].startswith(("ValueError:", "SyntaxError:"))
    assert res["pack"]["total_edges"] == 0
    assert res["pack"]["parsed_files"] == 0
    assert res["pack"]["unique_targets"] == 0
    _assert_properties(res)


def test_it_08_pack_top_k_and_tiebreak(tmp_path: Path) -> None:
    entries = []
    for i in range(12):
        fname = f"f{i:02d}.py"
        targets = [f"mod_{j:02d}" for j in range((i % 3) + 1)]
        if i == 0:
            targets = [f"mod_{j:02d}" for j in range(12)]
        (tmp_path / fname).write_text(
            "\n".join(f"import {t}" for t in targets) + "\n", encoding="utf-8"
        )
        entries.append({"path": fname})

    res = collect_imports(tmp_path, _make_files_envelope(entries))
    pack = res["pack"]
    assert res["status"] == "ok"
    assert pack["parsed_files"] == 12
    assert pack["unique_targets"] == 12
    assert len(pack["top_fan_in"]) == 10
    assert len(pack["top_fan_out"]) == 10
    assert pack["top_fan_in"] == sorted(pack["top_fan_in"], key=lambda kv: (-kv[1], kv[0]))
    assert pack["top_fan_out"] == sorted(pack["top_fan_out"], key=lambda kv: (-kv[1], kv[0]))
    _assert_properties(res)


def test_it_09_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    entries = []
    for i in range(10):
        seg = f"dir_{i:02d}_" + ("a" * 80)
        rel = f"{seg}/{seg}/{seg}/{seg}/{seg}/mod_{i:02d}.py"
        full = tmp_path / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        target = ".".join([f"pkg_{i:02d}_" + ("b" * 20)] * 4)
        full.write_text(f"import {target}\n", encoding="utf-8")
        entries.append({"path": rel})

    res = collect_imports(tmp_path, _make_files_envelope(entries))
    pack = res["pack"]
    assert res["status"] == "ok"
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert pack["total_edges"] == 10
    assert pack["parsed_files"] == 10
    assert pack["unique_targets"] == 10
    assert len(pack["top_fan_out"]) < 10
    assert len(pack["top_fan_in"]) == 10
    _assert_properties(res)


@pytest.mark.parametrize(
    "bad_root",
    [
        "/nonexistent/path/for/zhiyimap_it_10",
        "",
        "   ",
        123,
    ],
)
def test_it_10_invalid_repo_root_raises(bad_root: object) -> None:
    with pytest.raises(ValueError):
        collect_imports(bad_root, _make_files_envelope([]))  # type: ignore[arg-type]


def test_it_10_file_as_repo_root_raises(tmp_path: Path) -> None:
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_imports(file_path, _make_files_envelope([]))


@pytest.mark.parametrize(
    "bad_env",
    [
        "not a dict",
        {"type": "symbols", "facts": []},
        {"type": "files", "facts": "not a list"},
        {"type": "files", "facts": ["not a dict"]},
        {"type": "files", "facts": [{"data": "not a dict"}]},
        {"type": "files", "facts": [{"data": {"path": ""}}]},
        {"type": "files", "facts": [{"data": {"path": "   "}}]},
        {"type": "files", "facts": [{"data": {"path": 42}}]},
    ],
)
def test_it_11_invalid_files_envelope_raises(tmp_path: Path, bad_env: object) -> None:
    with pytest.raises(ValueError):
        collect_imports(tmp_path, bad_env)  # type: ignore[arg-type]
