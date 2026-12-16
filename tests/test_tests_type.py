"""Tests for zhiyimap.types.tests_type (v3.0)."""

import copy
import hashlib
import json
import re
import pytest

from zhiyimap.types.tests_type import PACK_MAX_BYTES, PACK_TOP_K, collect_tests


def _make_files_envelope(entries: list[dict[str, object]]) -> dict[str, object]:
    return {
        "type": "files",
        "status": "ok",
        "provider": "os.walk",
        "unchecked": [],
        "pack": {},
        "facts": [
            {"fact_id": f"f{idx:011d}", "source_ref": str(e.get("path", "")), "data": e}
            for idx, e in enumerate(entries)
        ],
    }


def _make_symbols_envelope(entries: list[dict[str, object]]) -> dict[str, object]:
    return {
        "type": "symbols",
        "status": "ok",
        "provider": "python.ast",
        "unchecked": [],
        "pack": {},
        "facts": [
            {"fact_id": f"s{idx:011d}", "source_ref": str(e.get("path", "")), "data": e}
            for idx, e in enumerate(entries)
        ],
    }


def _sha1_12(payload: str) -> str:
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _pack_bytes(pack: dict[str, object]) -> int:
    return len(
        json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
            "utf-8"
        )
    )


def _assert_properties(result: dict[str, object]) -> None:
    pack = result["pack"]
    facts = result["facts"]
    unchecked = result["unchecked"]
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert len(pack["top_test_files"]) <= PACK_TOP_K
    file_facts = [f for f in facts if f["data"]["kind"] == "test_file"]
    case_facts = [f for f in facts if f["data"]["kind"] == "test_case"]
    assert pack["total_test_files"] == len(file_facts)
    assert pack["total_test_cases"] == len(case_facts)
    hex12 = re.compile(r"^[0-9a-f]{12}$")
    for fact in facts:
        fid = fact["fact_id"]
        assert hex12.match(fid) and ":" not in fid
        data = fact["data"]
        if data["kind"] == "test_file":
            assert fid == _sha1_12(f"file:{data['path']}")
        else:
            assert fid == _sha1_12(f"case:{data['path']}:{data['qualname']}")
    fact_keys = [
        (f["data"]["path"], f["data"]["kind"], f["data"].get("line", 0), f["data"].get("qualname", ""))
        for f in facts
    ]
    assert fact_keys == sorted(fact_keys)
    unchecked_keys = [(u["item"], u["reason"]) for u in unchecked]
    assert unchecked_keys == sorted(unchecked_keys)


def test_tt01_empty_envelopes_zero_tests_ok() -> None:
    files_env = _make_files_envelope([])
    symbols_env = _make_symbols_envelope([])
    files_snap = copy.deepcopy(files_env)
    symbols_snap = copy.deepcopy(symbols_env)

    result = collect_tests(files_env, symbols_env)

    assert list(result.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert result["type"] == "tests"
    assert result["status"] == "ok"
    assert result["provider"] == "top_down:files+symbols"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_test_files": 0,
        "total_test_cases": 0,
        "top_test_files": [],
    }
    assert files_env == files_snap
    assert symbols_env == symbols_snap
    _assert_properties(result)


def test_tt02_zero_test_repo_and_excluded_basenames() -> None:
    files_env = _make_files_envelope(
        [
            {"path": "src/app.py", "ext": ".py", "is_symlink": False},
            {"path": "tests/__init__.py", "ext": ".py", "is_symlink": False},
            {"path": "tests/conftest.py", "ext": ".py", "is_symlink": False},
            {"path": "test/__init__.py", "ext": ".py", "is_symlink": False},
            {"path": "test/conftest.py", "ext": ".py", "is_symlink": False},
            {"path": "README.md", "ext": ".md", "is_symlink": False},
        ]
    )
    symbols_env = _make_symbols_envelope(
        [
            {"path": "src/app.py", "name": "test_helper_in_src", "qualname": "test_helper_in_src", "kind": "function", "line": 1},
            {"path": "tests/conftest.py", "name": "test_fixture_fn", "qualname": "test_fixture_fn", "kind": "function", "line": 3},
        ]
    )

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_test_files": 0,
        "total_test_cases": 0,
        "top_test_files": [],
    }
    _assert_properties(result)


def test_tt03_python_test_files_and_test_cases_classification() -> None:
    files_env = _make_files_envelope(
        [
            {"path": "tests/test_alpha.py", "ext": ".py", "is_symlink": False},
            {"path": "pkg/beta_test.py", "ext": ".py", "is_symlink": False},
            {"path": "pkg/gamma.test.py", "ext": ".py", "is_symlink": False},
            {"path": "pkg/delta.spec.py", "ext": ".py", "is_symlink": False},
            {"path": "test/sub/helpers.py", "ext": ".py", "is_symlink": False},
        ]
    )
    symbols_env = _make_symbols_envelope(
        [
            {"path": "tests/test_alpha.py", "name": "test_sync", "qualname": "test_sync", "kind": "function", "line": 4},
            {"path": "tests/test_alpha.py", "name": "test_async", "qualname": "test_async", "kind": "async_function", "line": 8},
            {"path": "tests/test_alpha.py", "name": "TestSuite", "qualname": "TestSuite", "kind": "class", "line": 12},
            {"path": "tests/test_alpha.py", "name": "test_method", "qualname": "TestSuite.test_method", "kind": "method", "line": 13},
            {"path": "tests/test_alpha.py", "name": "test_async_method", "qualname": "TestSuite.test_async_method", "kind": "async_method", "line": 17},
            {"path": "tests/test_alpha.py", "name": "helper", "qualname": "helper", "kind": "function", "line": 1},
            {"path": "pkg/beta_test.py", "name": "test_beta", "qualname": "test_beta", "kind": "function", "line": 2},
        ]
    )
    files_snap = copy.deepcopy(files_env)
    symbols_snap = copy.deepcopy(symbols_env)

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["pack"] == {
        "total_test_files": 5,
        "total_test_cases": 5,
        "top_test_files": [
            ["tests/test_alpha.py", 4],
            ["pkg/beta_test.py", 1],
            ["pkg/delta.spec.py", 0],
            ["pkg/gamma.test.py", 0],
            ["test/sub/helpers.py", 0],
        ],
    }
    assert files_env == files_snap
    assert symbols_env == symbols_snap
    _assert_properties(result)


def test_tt04_non_python_test_files_unchecked_partial() -> None:
    files_env = _make_files_envelope(
        [
            {"path": "tests/test_py.py", "ext": ".py", "is_symlink": False},
            {"path": "cmd/worker_test.go", "ext": ".go", "is_symlink": False},
            {"path": "web/app.test.ts", "ext": ".ts", "is_symlink": False},
            {"path": "web/ui.spec.js", "ext": ".js", "is_symlink": False},
            {"path": "tests/fixture.json", "ext": ".json", "is_symlink": False},
        ]
    )
    symbols_env = _make_symbols_envelope(
        [
            {"path": "tests/test_py.py", "name": "test_one", "qualname": "test_one", "kind": "function", "line": 1},
        ]
    )

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "partial"
    assert result["unchecked"] == [
        {"item": "cmd/worker_test.go", "reason": "no_test_symbol_provider:.go"},
        {"item": "web/app.test.ts", "reason": "no_test_symbol_provider:.ts"},
        {"item": "web/ui.spec.js", "reason": "no_test_symbol_provider:.js"},
    ]
    assert result["pack"] == {
        "total_test_files": 4,
        "total_test_cases": 1,
        "top_test_files": [
            ["tests/test_py.py", 1],
            ["cmd/worker_test.go", 0],
            ["web/app.test.ts", 0],
            ["web/ui.spec.js", 0],
        ],
    }
    _assert_properties(result)


def test_tt05_only_non_python_test_files_partial() -> None:
    files_env = _make_files_envelope(
        [{"path": "pkg/parser_test.rs", "ext": ".rs", "is_symlink": False}]
    )
    symbols_env = _make_symbols_envelope([])

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "partial"
    assert result["unchecked"] == [
        {"item": "pkg/parser_test.rs", "reason": "no_test_symbol_provider:.rs"}
    ]
    assert result["pack"] == {
        "total_test_files": 1,
        "total_test_cases": 0,
        "top_test_files": [["pkg/parser_test.rs", 0]],
    }
    _assert_properties(result)


def test_tt06_symlinks_skipped_completely() -> None:
    files_env = _make_files_envelope(
        [
            {"path": "tests/test_real.py", "ext": ".py", "is_symlink": False},
            {"path": "tests/test_link.py", "ext": ".py", "is_symlink": True},
            {"path": "web/link.spec.ts", "ext": ".ts", "is_symlink": True},
        ]
    )
    symbols_env = _make_symbols_envelope(
        [
            {"path": "tests/test_real.py", "name": "test_ok", "qualname": "test_ok", "kind": "function", "line": 1},
            {"path": "tests/test_link.py", "name": "test_should_skip", "qualname": "test_should_skip", "kind": "function", "line": 1},
        ]
    )

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["pack"] == {
        "total_test_files": 1,
        "total_test_cases": 1,
        "top_test_files": [["tests/test_real.py", 1]],
    }
    _assert_properties(result)


def test_tt07_pack_top_k_cap_and_byte_budget_backoff() -> None:
    file_entries: list[dict[str, object]] = []
    symbol_entries: list[dict[str, object]] = []
    expected_ordered: list[list[object]] = []
    for idx in range(12):
        long_dir = "/".join([f"seg{idx:02d}_" + "a" * 45 for _ in range(10)])
        path = f"{long_dir}/test_file_{idx:02d}.py"
        case_count = 12 - idx
        file_entries.append({"path": path, "ext": ".py", "is_symlink": False})
        expected_ordered.append([path, case_count])
        for c in range(case_count):
            symbol_entries.append(
                {
                    "path": path,
                    "name": f"test_case_{c}",
                    "qualname": f"test_case_{c}",
                    "kind": "function",
                    "line": c + 1,
                }
            )

    result = collect_tests(
        _make_files_envelope(file_entries), _make_symbols_envelope(symbol_entries)
    )

    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["total_test_files"] == 12
    assert pack["total_test_cases"] == sum(range(1, 13))
    assert 0 < len(pack["top_test_files"]) < 10
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert pack["top_test_files"] == expected_ordered[: len(pack["top_test_files"])]
    _assert_properties(result)


def test_tt08_zero_filesystem_io_with_nonexistent_paths() -> None:
    files_env = _make_files_envelope(
        [{"path": "nonexistent_dir_xyz/tests/test_virtual.py", "ext": ".py", "is_symlink": False}]
    )
    symbols_env = _make_symbols_envelope(
        [
            {
                "path": "nonexistent_dir_xyz/tests/test_virtual.py",
                "name": "test_virtual_case",
                "qualname": "test_virtual_case",
                "kind": "function",
                "line": 5,
            }
        ]
    )

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "ok"
    assert result["pack"] == {
        "total_test_files": 1,
        "total_test_cases": 1,
        "top_test_files": [["nonexistent_dir_xyz/tests/test_virtual.py", 1]],
    }
    _assert_properties(result)


@pytest.mark.parametrize(
    "bad_files",
    [
        "not-a-dict",
        {"type": "symbols", "facts": []},
        {"type": "files", "facts": "not-a-list"},
    ],
)
def test_tt09_invalid_files_envelope_raises(bad_files: object) -> None:
    with pytest.raises(ValueError):
        collect_tests(bad_files, {"type": "symbols", "facts": []})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_symbols",
    [
        "not-a-dict",
        {"type": "files", "facts": []},
        {"type": "symbols", "facts": {}},
    ],
)
def test_tt10_invalid_symbols_envelope_raises(bad_symbols: object) -> None:
    with pytest.raises(ValueError):
        collect_tests({"type": "files", "facts": []}, bad_symbols)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("files_facts", "symbols_facts"),
    [
        (["not-a-dict"], []),
        ([{"data": "not-a-dict"}], []),
        ([{"data": {"path": ""}}], []),
        ([{"data": {"path": 123}}], []),
        ([], ["not-a-dict"]),
        ([], [{"data": None}]),
        ([], [{"data": {"path": ""}}]),
    ],
)
def test_tt11_malformed_fact_entry_raises(
    files_facts: list[object], symbols_facts: list[object]
) -> None:
    with pytest.raises(ValueError):
        collect_tests(
            {"type": "files", "facts": files_facts},
            {"type": "symbols", "facts": symbols_facts},
        )


def test_mixed_case_ext_and_suffix_fallback_lowercased() -> None:
    files_env = _make_files_envelope(
        [
            {"path": "tests/test_upper.PY", "ext": ".PY", "is_symlink": False},
            {"path": "web/widget.spec.TS", "ext": ".TS", "is_symlink": False},
            {"path": "cmd/job_test.GO", "is_symlink": False},
            {"path": "pkg/no_ext_test", "ext": "", "is_symlink": False},
        ]
    )
    symbols_env = _make_symbols_envelope(
        [
            {
                "path": "tests/test_upper.PY",
                "name": "test_case_upper",
                "qualname": "test_case_upper",
                "kind": "function",
                "line": 7,
            }
        ]
    )

    result = collect_tests(files_env, symbols_env)

    assert result["status"] == "partial"
    assert result["unchecked"] == [
        {"item": "cmd/job_test.GO", "reason": "no_test_symbol_provider:.go"},
        {"item": "web/widget.spec.TS", "reason": "no_test_symbol_provider:.ts"},
    ]
    assert result["pack"] == {
        "total_test_files": 3,
        "total_test_cases": 1,
        "top_test_files": [
            ["tests/test_upper.PY", 1],
            ["cmd/job_test.GO", 0],
            ["web/widget.spec.TS", 0],
        ],
    }
    _assert_properties(result)
