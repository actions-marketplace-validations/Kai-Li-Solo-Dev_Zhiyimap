from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from zhiyimap.types.symbols_type import (
    NON_PYTHON_CODE_EXTS,
    PACK_MAX_BYTES,
    PACK_TOP_K,
    PROVIDER,
    TYPE_ID,
    collect_symbols,
)


def _make_files_envelope(entries: list[dict[str, object]]) -> dict[str, object]:
    return {
        "type": "files",
        "status": "ok",
        "provider": "fs.walk",
        "unchecked": [],
        "pack": {"total_files": len(entries)},
        "facts": entries,
    }


def _file_fact(
    posix_path: str,
    *,
    ext: str | None = None,
    is_symlink: bool = False,
    omit_ext: bool = False,
) -> dict[str, object]:
    data: dict[str, object] = {
        "path": posix_path,
        "is_symlink": is_symlink,
    }
    if not omit_ext:
        data["ext"] = Path(posix_path).suffix.lower() if ext is None else ext
    return {
        "fact_id": hashlib.sha1(posix_path.encode("utf-8")).hexdigest()[:12],
        "source_ref": posix_path,
        "data": data,
    }


def _assert_properties(result: dict[str, object]) -> None:
    pack = result["pack"]
    assert isinstance(pack, dict)
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(raw) <= PACK_MAX_BYTES
    assert len(pack["top_files"]) <= PACK_TOP_K

    facts = result["facts"]
    assert isinstance(facts, list)
    sort_keys = []
    for fact in facts:
        data = fact["data"]
        expected_id = hashlib.sha1(
            f"{data['path']}:{data['qualname']}:{data['line']}".encode("utf-8")
        ).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert len(fact["fact_id"]) == 12
        assert fact["fact_id"] == fact["fact_id"].lower()
        assert ":" not in fact["fact_id"]
        assert fact["source_ref"] == data["path"]
        sort_keys.append((data["path"], data["line"], data["qualname"]))
    assert sort_keys == sorted(sort_keys)


def test_st_01_empty_files_envelope(tmp_path: Path) -> None:
    envelope = _make_files_envelope([])
    snapshot = copy.deepcopy(envelope)

    result = collect_symbols(tmp_path, envelope)

    assert envelope == snapshot
    assert list(result.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert result["type"] == TYPE_ID == "symbols"
    assert result["status"] == "ok"
    assert result["provider"] == PROVIDER == "python.ast"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_symbols": 0,
        "parsed_files": 0,
        "classes_count": 0,
        "functions_count": 0,
        "methods_count": 0,
        "top_files": [],
    }
    _assert_properties(result)


def test_st_02_readonly_no_rewalk(tmp_path: Path) -> None:
    (tmp_path / "listed.py").write_text("def visible():\n    return 1\n", encoding="utf-8")
    (tmp_path / "unlisted.py").write_text("def hidden():\n    return 2\n", encoding="utf-8")
    envelope = _make_files_envelope([_file_fact("listed.py")])
    snapshot = copy.deepcopy(envelope)

    result = collect_symbols(str(tmp_path), envelope)

    assert envelope == snapshot
    assert result["status"] == "ok"
    assert [f["data"]["qualname"] for f in result["facts"]] == ["visible"]
    assert result["pack"]["total_symbols"] == 1
    assert result["pack"]["parsed_files"] == 1
    assert result["pack"]["classes_count"] == 0
    assert result["pack"]["functions_count"] == 1
    assert result["pack"]["methods_count"] == 0
    _assert_properties(result)


def test_st_03_python_ast_symbol_extraction_and_fact_id(tmp_path: Path) -> None:
    mod_path = tmp_path / "pkg" / "mod.py"
    mod_path.parent.mkdir(parents=True)
    mod_path.write_text(
        "class Service:\n"
        "    def run(self, a, /, b, *args, c=1, **kwargs):\n"
        "        def inner():\n"
        "            pass\n"
        "        return a\n\n"
        "    async def fetch(self, url):\n"
        "        return url\n\n"
        "    class Nested:\n"
        "        pass\n\n"
        "def helper(x, y):\n"
        "    return x + y\n\n"
        "async def async_helper(z):\n"
        "    return z\n",
        encoding="utf-8",
    )
    envelope = _make_files_envelope([_file_fact("pkg/mod.py")])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"path": "pkg/mod.py", "name": "Service", "qualname": "Service", "kind": "class", "line": 1, "args": []},
        {"path": "pkg/mod.py", "name": "run", "qualname": "Service.run", "kind": "method", "line": 2, "args": ["self", "a", "b", "args", "c", "kwargs"]},
        {"path": "pkg/mod.py", "name": "fetch", "qualname": "Service.fetch", "kind": "async_method", "line": 7, "args": ["self", "url"]},
        {"path": "pkg/mod.py", "name": "helper", "qualname": "helper", "kind": "function", "line": 13, "args": ["x", "y"]},
        {"path": "pkg/mod.py", "name": "async_helper", "qualname": "async_helper", "kind": "async_function", "line": 16, "args": ["z"]},
    ]
    assert result["pack"]["total_symbols"] == 5
    assert result["pack"]["parsed_files"] == 1
    assert result["pack"]["classes_count"] == 1
    assert result["pack"]["functions_count"] == 2
    assert result["pack"]["methods_count"] == 2
    assert result["pack"]["top_files"] == [["pkg/mod.py", 5]]
    _assert_properties(result)


def test_st_04_symlinks_skipped(tmp_path: Path) -> None:
    (tmp_path / "real.py").write_text("def ok():\n    pass\n", encoding="utf-8")
    envelope = _make_files_envelope([
        _file_fact("real.py"),
        _file_fact("link.py", is_symlink=True),
        _file_fact("link.c", is_symlink=True),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert [f["data"]["qualname"] for f in result["facts"]] == ["ok"]
    assert result["pack"]["total_symbols"] == 1
    assert result["pack"]["parsed_files"] == 1
    _assert_properties(result)


def test_st_05_non_python_code_unchecked_unavailable(tmp_path: Path) -> None:
    (tmp_path / "kernel.cu").write_text("__global__ void k() {}\n", encoding="utf-8")
    (tmp_path / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# docs\n", encoding="utf-8")
    envelope = _make_files_envelope([
        _file_fact("main.rs"),
        _file_fact("kernel.cu"),
        _file_fact("README.md"),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert result["unchecked"] == [
        {"item": "kernel.cu", "reason": "no_language_provider:.cu"},
        {"item": "main.rs", "reason": "no_language_provider:.rs"},
    ]
    assert result["pack"]["total_symbols"] == 0
    assert result["pack"]["parsed_files"] == 0
    _assert_properties(result)


def test_st_06_mixed_python_and_non_python_partial(tmp_path: Path) -> None:
    (tmp_path / "empty.py").write_text("# just a comment\n", encoding="utf-8")
    (tmp_path / "shader.hlsl").write_text("float4 main() : SV_Target { return 0; }\n", encoding="utf-8")
    envelope = _make_files_envelope([
        _file_fact("empty.py"),
        _file_fact("shader.hlsl"),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "partial"
    assert result["facts"] == []
    assert result["unchecked"] == [
        {"item": "shader.hlsl", "reason": "no_language_provider:.hlsl"},
    ]
    assert result["pack"]["total_symbols"] == 0
    assert result["pack"]["parsed_files"] == 1
    _assert_properties(result)


def test_st_07_python_syntax_and_os_error_disclosed(tmp_path: Path) -> None:
    (tmp_path / "good.py").write_text("def fine():\n    return 1\n", encoding="utf-8")
    (tmp_path / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    envelope = _make_files_envelope([
        _file_fact("missing.py"),
        _file_fact("broken.py"),
        _file_fact("good.py"),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "partial"
    assert [f["data"]["qualname"] for f in result["facts"]] == ["fine"]
    assert [u["item"] for u in result["unchecked"]] == ["broken.py", "missing.py"]
    assert result["unchecked"][0]["reason"].startswith("SyntaxError:")
    assert "Error:" in result["unchecked"][1]["reason"]
    assert result["pack"]["total_symbols"] == 1
    assert result["pack"]["parsed_files"] == 1
    _assert_properties(result)


def test_st_07_all_python_errors_yields_unavailable(tmp_path: Path) -> None:
    (tmp_path / "nullbyte.py").write_bytes(b"def bad():\n    return '\x00'\n")
    envelope = _make_files_envelope([
        _file_fact("nullbyte.py"),
        _file_fact("ghost.py"),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert [u["item"] for u in result["unchecked"]] == ["ghost.py", "nullbyte.py"]
    assert result["pack"]["parsed_files"] == 0
    _assert_properties(result)


def test_st_08_pack_top_k_cap_and_tiebreak(tmp_path: Path) -> None:
    counts = [
        ("m01.py", 1),
        ("m02.py", 3),
        ("m03.py", 2),
        ("m04.py", 3),
        ("m05.py", 5),
        ("m06.py", 2),
        ("m07.py", 4),
        ("m08.py", 1),
        ("m09.py", 2),
        ("m10.py", 4),
        ("m11.py", 2),
        ("m12.py", 1),
    ]
    entries = []
    for name, count in counts:
        body = "\n".join(f"def f{i}():\n    pass\n" for i in range(count))
        (tmp_path / name).write_text(body, encoding="utf-8")
        entries.append(_file_fact(name))

    result = collect_symbols(tmp_path, _make_files_envelope(entries))

    assert result["status"] == "ok"
    assert result["pack"]["total_symbols"] == sum(c for _, c in counts)
    assert result["pack"]["parsed_files"] == 12
    assert len(result["pack"]["top_files"]) == 10
    expected_top = [[p, c] for p, c in sorted(counts, key=lambda item: (-item[1], item[0]))[:10]]
    assert result["pack"]["top_files"] == expected_top
    _assert_properties(result)


def test_st_09_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    entries = []
    expected_paths = []
    seg = "a" * 80
    for i in range(10):
        rel = f"{seg}/{seg}/{seg}/{seg}/{seg}/mod_{i:02d}.py"
        full = tmp_path / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(f"def fn_{i}():\n    return {i}\n", encoding="utf-8")
        entries.append(_file_fact(rel))
        expected_paths.append(rel)

    result = collect_symbols(tmp_path, _make_files_envelope(entries))

    assert result["status"] == "ok"
    assert result["pack"]["total_symbols"] == 10
    assert result["pack"]["parsed_files"] == 10
    assert result["pack"]["functions_count"] == 10
    top_files = result["pack"]["top_files"]
    assert 0 < len(top_files) < 10
    assert [p for p, _ in top_files] == expected_paths[: len(top_files)]
    _assert_properties(result)


def test_st_10_invalid_repo_root_raises(tmp_path: Path) -> None:
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hi", encoding="utf-8")
    envelope = _make_files_envelope([])

    for bad_root in (
        "/nonexistent/path/for/zhiyimap_st_10",
        file_path,
        "",
        "   ",
        123,  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError):
            collect_symbols(bad_root, envelope)


def test_st_11_invalid_files_envelope_raises(tmp_path: Path) -> None:
    bad_envelopes = [
        "not-a-dict",
        {"type": "symbols", "facts": []},
        {"type": "files", "facts": "not-a-list"},
        {"type": "files", "facts": ["not-a-dict"]},
        {"type": "files", "facts": [{"data": "not-a-dict"}]},
        {"type": "files", "facts": [{"data": {"path": ""}}]},
        {"type": "files", "facts": [{"data": {"path": 42}}]},
    ]
    for bad in bad_envelopes:
        with pytest.raises(ValueError):
            collect_symbols(tmp_path, bad)  # type: ignore[arg-type]


def test_minimal_fixture_ext_fallback_and_case_normalization(tmp_path: Path) -> None:
    (tmp_path / "minimal.py").write_bytes("# -*- coding: latin-1 -*-\ndef café():\n    return 1\n".encode("latin-1"))
    (tmp_path / "Upper.RS").write_text("fn main() {}\n", encoding="utf-8")
    envelope = _make_files_envelope([
        _file_fact("minimal.py", omit_ext=True),
        _file_fact("Upper.RS", omit_ext=True),
    ])

    result = collect_symbols(tmp_path, envelope)

    assert result["status"] == "partial"
    assert [f["data"]["qualname"] for f in result["facts"]] == ["café"]
    assert result["unchecked"] == [{"item": "Upper.RS", "reason": "no_language_provider:.rs"}]
    assert result["pack"]["parsed_files"] == 1
    _assert_properties(result)


def test_all_non_python_code_exts_disclosed(tmp_path: Path) -> None:
    entries = [_file_fact(f"sample{ext}") for ext in sorted(NON_PYTHON_CODE_EXTS)]
    result = collect_symbols(tmp_path, _make_files_envelope(entries))

    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert len(result["unchecked"]) == len(NON_PYTHON_CODE_EXTS)
    for ext, item in zip(sorted(NON_PYTHON_CODE_EXTS), result["unchecked"], strict=True):
        assert item == {"item": f"sample{ext}", "reason": f"no_language_provider:{ext}"}
    _assert_properties(result)


def test_st_property_setter_distinct_fact_ids(tmp_path: Path) -> None:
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
    files_env = _make_files_envelope([_file_fact("prop.py")])
    env = collect_symbols(tmp_path, files_env)
    ids = [f["fact_id"] for f in env["facts"]]
    assert len(ids) == len(set(ids)) == 3
