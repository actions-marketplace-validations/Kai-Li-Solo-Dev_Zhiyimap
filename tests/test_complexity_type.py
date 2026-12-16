from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from zhiyimap.types.complexity_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    collect_complexity,
)

FORBIDDEN_VERDICT_KEYS = {"risk", "severity", "tier", "grade", "level"}


def _make_files_envelope(entries: list[dict[str, object]]) -> dict[str, object]:
    facts = []
    for entry in entries:
        path = str(entry["path"])
        ext = str(entry.get("ext", Path(path).suffix))
        is_symlink = bool(entry.get("is_symlink", False))
        facts.append({
            "fact_id": hashlib.sha1(path.encode("utf-8")).hexdigest()[:12],
            "source_ref": path,
            "data": {
                "path": path,
                "ext": ext,
                "is_symlink": is_symlink,
            },
        })
    return {
        "type": "files",
        "status": "ok",
        "provider": "os.walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _write_files(tmp_path: Path, files: dict[str, str]) -> None:
    for rel_path, content in files.items():
        target = tmp_path.joinpath(*rel_path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _assert_properties(envelope: dict[str, object]) -> None:
    pack = envelope["pack"]
    assert isinstance(pack, dict)
    raw_pack = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(raw_pack) <= PACK_MAX_BYTES
    assert len(pack["top_cc"]) <= PACK_TOP_K
    assert FORBIDDEN_VERDICT_KEYS.isdisjoint(pack.keys())

    facts = envelope["facts"]
    assert isinstance(facts, list)
    prev_key = None
    for fact in facts:
        fid = fact["fact_id"]
        data = fact["data"]
        expected_id = hashlib.sha1(f"{data['path']}:{data['qualname']}:{data['line']}".encode("utf-8")).hexdigest()[:12]
        assert fid == expected_id
        assert len(fid) == 12
        assert ":" not in fid
        assert fid == fid.lower()
        assert FORBIDDEN_VERDICT_KEYS.isdisjoint(fact.keys())
        assert FORBIDDEN_VERDICT_KEYS.isdisjoint(data.keys())
        sort_key = (-data["cc"], -data["lines"], data["path"], data["qualname"])
        if prev_key is not None:
            assert prev_key <= sort_key
        prev_key = sort_key


def test_ct_01_empty_files_envelope_ok(tmp_path: Path) -> None:
    files_envelope = _make_files_envelope([])
    snapshot = copy.deepcopy(files_envelope)

    result = collect_complexity(tmp_path, files_envelope)

    assert set(result.keys()) == {"type", "status", "provider", "unchecked", "pack", "facts"}
    assert result["type"] == "complexity"
    assert result["status"] == "ok"
    assert result["provider"] == "python.ast"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_functions": 0,
        "parsed_files": 0,
        "max_cc": 0,
        "max_nesting": 0,
        "max_lines": 0,
        "top_cc": [],
    }
    assert files_envelope == snapshot
    _assert_properties(result)


def test_ct_02_readonly_no_filesystem_walk(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "listed.py": "def alpha():\n    return 1\n",
        "unlisted.py": "def secret():\n    return 2\n",
    })
    files_envelope = _make_files_envelope([{"path": "listed.py"}])
    snapshot = copy.deepcopy(files_envelope)

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    assert result["pack"]["parsed_files"] == 1
    assert [[f["data"]["path"], f["data"]["qualname"]] for f in result["facts"]] == [
        ["listed.py", "alpha"],
    ]
    assert files_envelope == snapshot
    _assert_properties(result)


def test_ct_03_top_level_and_class_methods_metrics_and_sha1(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "pkg/mod.py": (
            "def simple():\n"
            "    return 42\n"
            "\n"
            "async def fetch(items, flag):\n"
            "    total = 0\n"
            "    for x in items:\n"
            "        if x > 0 and flag:\n"
            "            total += x\n"
            "    return total\n"
            "\n"
            "class Worker:\n"
            "    def run(self, a, b):\n"
            "        try:\n"
            "            with open('x') as f:\n"
            "                return a if b else f\n"
            "        except OSError:\n"
            "            return None\n"
            "\n"
            "    async def ping(self):\n"
            "        return True\n"
        ),
    })
    files_envelope = _make_files_envelope([{"path": "pkg/mod.py"}])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    expected_data = [
        {"path": "pkg/mod.py", "qualname": "Worker.run", "line": 12, "cc": 4, "nesting": 2, "lines": 6},
        {"path": "pkg/mod.py", "qualname": "fetch", "line": 4, "cc": 4, "nesting": 2, "lines": 6},
        {"path": "pkg/mod.py", "qualname": "Worker.ping", "line": 19, "cc": 1, "nesting": 0, "lines": 2},
        {"path": "pkg/mod.py", "qualname": "simple", "line": 1, "cc": 1, "nesting": 0, "lines": 2},
    ]
    assert [f["data"] for f in result["facts"]] == expected_data
    assert result["pack"]["total_functions"] == 4
    assert result["pack"]["parsed_files"] == 1
    assert result["pack"]["max_cc"] == 4
    assert result["pack"]["max_nesting"] == 2
    assert result["pack"]["max_lines"] == 6
    _assert_properties(result)


def test_ct_04_all_branch_nodes_and_flat_elif_nesting(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "branches.py": (
            "def classify(x, y, z, items):\n"
            "    vals = [i for i in items if i > 0 if i < 10]\n"
            "    if x == 1:\n"
            "        return 1\n"
            "    elif x == 2:\n"
            "        return 2\n"
            "    elif x == 3:\n"
            "        return 3\n"
            "    else:\n"
            "        return 0\n"
            "\n"
            "def matcher(val, a, b, c):\n"
            "    match val:\n"
            "        case 1:\n"
            "            return a and b and c\n"
            "        case 2:\n"
            "            while val > 0:\n"
            "                val -= 1\n"
            "            return val\n"
            "        case _:\n"
            "            return 0\n"
            "\n"
            "async def stream(ctx, items):\n"
            "    total = 0\n"
            "    async with ctx:\n"
            "        async for item in items:\n"
            "            total += item\n"
            "    return total\n"
        ),
    })
    files_envelope = _make_files_envelope([{"path": "branches.py"}])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    by_key = {
        f"{f['data']['path']}:{f['data']['qualname']}": {
            "cc": f["data"]["cc"],
            "nesting": f["data"]["nesting"],
        }
        for f in result["facts"]
    }
    assert by_key["branches.py:classify"] == {"cc": 6, "nesting": 1}
    assert by_key["branches.py:matcher"] == {"cc": 7, "nesting": 2}
    assert by_key["branches.py:stream"] == {"cc": 3, "nesting": 2}
    _assert_properties(result)


def test_ct_05_nested_inner_function_not_double_counted(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "nested.py": (
            "def outer(x):\n"
            "    def inner(y):\n"
            "        if y > 0:\n"
            "            for i in range(y):\n"
            "                if i % 2 == 0:\n"
            "                    return i\n"
            "        return 0\n"
            "    if x:\n"
            "        return inner(x)\n"
            "    return 0\n"
        ),
    })
    files_envelope = _make_files_envelope([{"path": "nested.py"}])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    assert len(result["facts"]) == 1
    assert result["facts"][0]["data"] == {
        "path": "nested.py",
        "qualname": "outer",
        "line": 1,
        "cc": 2,
        "nesting": 1,
        "lines": 10,
    }
    _assert_properties(result)


def test_ct_06_non_python_code_unchecked_partial_status(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "app.py": "def ok():\n    return 1\n",
        "src/kernel.cu": "__global__ void k() { if (1) {} }\n",
        "src/engine.c": "int main() { return 0; }\n",
        "src/lib.rs": "fn f() {}\n",
        "README.md": "# docs\n",
    })
    files_envelope = _make_files_envelope([
        {"path": "app.py"},
        {"path": "src/kernel.cu"},
        {"path": "src/engine.c"},
        {"path": "src/lib.rs"},
        {"path": "README.md"},
    ])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "partial"
    assert result["pack"]["parsed_files"] == 1
    assert len(result["facts"]) == 1
    assert result["unchecked"] == [
        {"item": "src/engine.c", "reason": "no_language_provider:.c"},
        {"item": "src/kernel.cu", "reason": "no_language_provider:.cu"},
        {"item": "src/lib.rs", "reason": "no_language_provider:.rs"},
    ]
    _assert_properties(result)


def test_ct_07_only_non_python_code_unavailable_status(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "main.go": "package main\nfunc main() {}\n",
        "shader.hlsl": "float4 main() : SV_Target { return 0; }\n",
    })
    files_envelope = _make_files_envelope([
        {"path": "main.go"},
        {"path": "shader.hlsl"},
    ])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "unavailable"
    assert result["pack"]["parsed_files"] == 0
    assert result["facts"] == []
    assert result["unchecked"] == [
        {"item": "main.go", "reason": "no_language_provider:.go"},
        {"item": "shader.hlsl", "reason": "no_language_provider:.hlsl"},
    ]
    _assert_properties(result)


def test_ct_08_python_syntax_error_and_os_error_unchecked(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "good.py": "def fine():\n    return 1\n",
        "broken.py": "def bad(:\n    pass\n",
    })
    files_envelope = _make_files_envelope([
        {"path": "good.py"},
        {"path": "broken.py"},
        {"path": "vanished.py"},
    ])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "partial"
    assert result["pack"]["parsed_files"] == 1
    assert [[f["data"]["path"], f["data"]["qualname"]] for f in result["facts"]] == [
        ["good.py", "fine"],
    ]
    assert [u["item"] for u in result["unchecked"]] == ["broken.py", "vanished.py"]
    assert result["unchecked"][0]["reason"].startswith("SyntaxError:")
    assert "Error:" in result["unchecked"][1]["reason"]
    _assert_properties(result)

    # When zero .py files succeed, status must be "unavailable"
    only_broken_env = _make_files_envelope([{"path": "broken.py"}, {"path": "vanished.py"}])
    only_broken = collect_complexity(tmp_path, only_broken_env)
    assert only_broken["status"] == "unavailable"
    assert only_broken["pack"]["parsed_files"] == 0
    _assert_properties(only_broken)


def test_ct_09_symlinks_skipped(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "real.py": "def real_fn():\n    return 1\n",
    })
    files_envelope = _make_files_envelope([
        {"path": "real.py", "ext": ".py", "is_symlink": False},
        {"path": "link.py", "ext": ".py", "is_symlink": True},
        {"path": "link.c", "ext": ".c", "is_symlink": True},
    ])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    assert result["pack"]["parsed_files"] == 1
    assert [[f["data"]["path"], f["data"]["qualname"]] for f in result["facts"]] == [
        ["real.py", "real_fn"],
    ]
    assert result["unchecked"] == []
    _assert_properties(result)


def test_ct_10_pack_top_k_cap_and_byte_budget_backoff(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    entries: list[dict[str, object]] = []
    # 12 functions across deeply nested ~450-byte POSIX paths so 10-item top_cc exceeds 4096 bytes
    for idx in range(12):
        seg = "/".join(f"segment_{idx:02d}_{'a' * 35}_{k}" for k in range(9))
        rel_path = f"{seg}/mod_{idx:02d}.py"
        branches = "\n".join(f"    if x == {b}:\n        return {b}" for b in range(idx + 1))
        files[rel_path] = f"def fn_{idx:02d}_{'n' * 30}(x):\n{branches}\n    return -1\n"
        entries.append({"path": rel_path})

    _write_files(tmp_path, files)
    files_envelope = _make_files_envelope(entries)

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["total_functions"] == 12
    assert pack["parsed_files"] == 12
    assert pack["max_cc"] == 13
    assert pack["max_nesting"] == 1
    assert len(pack["top_cc"]) < PACK_TOP_K
    assert len(pack["top_cc"]) > 0
    # Verify top_cc is a strict prefix of the sorted facts (tail-trimmed only)
    expected_prefix = [
        [f["data"]["path"], f["data"]["qualname"], f["data"]["cc"], f["data"]["lines"]]
        for f in result["facts"][: len(pack["top_cc"])]
    ]
    assert pack["top_cc"] == expected_prefix
    _assert_properties(result)


def test_ct_11_invalid_repo_root_raises(tmp_path: Path) -> None:
    files_envelope = _make_files_envelope([])
    with pytest.raises(ValueError):
        collect_complexity("/nonexistent/path/for/zhiyimap_ct_11", files_envelope)
    with pytest.raises(ValueError):
        collect_complexity("   ", files_envelope)
    file_not_dir = tmp_path / "not_a_dir.txt"
    file_not_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_complexity(file_not_dir, files_envelope)


def test_ct_12_invalid_files_envelope_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_complexity(tmp_path, {"type": "symbols", "facts": []})
    with pytest.raises(ValueError):
        collect_complexity(tmp_path, "not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        collect_complexity(tmp_path, {"type": "files", "facts": "not-a-list"})
    with pytest.raises(ValueError):
        collect_complexity(tmp_path, {"type": "files", "facts": [{"data": {"path": ""}}]})


def test_ct_13_nul_byte_python_file_recorded_in_unchecked(tmp_path: Path) -> None:
    (tmp_path / "good.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    (tmp_path / "has_nul.py").write_bytes(b"def broken():\n    return 1\x00\n")
    files_envelope = _make_files_envelope([{"path": "good.py"}, {"path": "has_nul.py"}])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "partial"
    assert result["pack"]["parsed_files"] == 1
    assert [[f["data"]["path"], f["data"]["qualname"]] for f in result["facts"]] == [
        ["good.py", "ok"],
    ]
    assert len(result["unchecked"]) == 1
    assert result["unchecked"][0]["item"] == "has_nul.py"
    assert result["unchecked"][0]["reason"].startswith(("ValueError:", "SyntaxError:"))
    _assert_properties(result)


def test_ct_14_pep263_non_utf8_python_file_parsed_cleanly(tmp_path: Path) -> None:
    latin1_src = (
        "# -*- coding: latin-1 -*-\n"
        "def greet(flag):\n"
        "    if flag:\n"
        "        return 'café'\n"
        "    return 'tea'\n"
    ).encode("latin-1")
    (tmp_path / "latin1_mod.py").write_bytes(latin1_src)
    files_envelope = _make_files_envelope([{"path": "latin1_mod.py"}])

    result = collect_complexity(tmp_path, files_envelope)

    assert result["status"] == "ok"
    assert result["pack"]["parsed_files"] == 1
    assert result["unchecked"] == []
    assert [f["data"] for f in result["facts"]] == [
        {
            "path": "latin1_mod.py",
            "qualname": "greet",
            "line": 2,
            "cc": 2,
            "nesting": 1,
            "lines": 4,
        },
    ]
    _assert_properties(result)


def test_ct_property_setter_distinct_fact_ids(tmp_path: Path) -> None:
    src = tmp_path / "prop.py"
    src.write_text(
        "class Box:\n"
        "    @property\n"
        "    def value(self):\n"
        "        return 1\n"
        "    @value.setter\n"
        "    def value(self, v):\n"
        "        pass\n",
        encoding="utf-8",
    )
    files_env = _make_files_envelope([{"path": "prop.py", "ext": ".py"}])
    env = collect_complexity(tmp_path, files_env)
    ids = [f["fact_id"] for f in env["facts"]]
    assert len(ids) == len(set(ids)) == 2
