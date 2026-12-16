"""Tests for zhiyimap.types.env_vars_type (v3.0)."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path, PurePosixPath

import pytest

from zhiyimap.types.env_vars_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    PROVIDER,
    TYPE_ID,
    collect_env_vars,
)


def _make_files_envelope(
    paths: list[str],
    extra_entries: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    facts: list[dict[str, object]] = []
    for p in paths:
        facts.append({
            "fact_id": hashlib.sha1(p.encode("utf-8")).hexdigest()[:12],
            "source_ref": p,
            "data": {
                "path": p,
                "ext": PurePosixPath(p).suffix,
                "is_symlink": False,
            },
        })
    for entry in extra_entries or []:
        p = str(entry["path"])
        facts.append({
            "fact_id": hashlib.sha1(p.encode("utf-8")).hexdigest()[:12],
            "source_ref": p,
            "data": dict(entry),
        })
    return {
        "type": "files",
        "status": "ok",
        "provider": "python.os.walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _write_files(tmp_path: Path, files: dict[str, str | bytes]) -> list[str]:
    paths: list[str] = []
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        paths.append(rel)
    return paths


def _assert_properties(envelope: dict[str, object]) -> None:
    # PROP-EV-01
    pack = envelope["pack"]
    assert isinstance(pack, dict)
    serialized_pack = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(serialized_pack) <= PACK_MAX_BYTES
    assert len(pack["unique_declared_keys"]) <= PACK_TOP_K
    assert len(pack["unique_referenced_keys"]) <= PACK_TOP_K

    # PROP-EV-02 & PROP-EV-03 (sorting)
    facts = envelope["facts"]
    assert isinstance(facts, list)
    sort_keys = []
    for fact in facts:
        data = fact["data"]
        expected_id = hashlib.sha1(
            f"{data['kind']}:{data['name']}:{data['path']}:{data['line']}".encode("utf-8")
        ).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert len(fact["fact_id"]) == 12
        assert ":" not in fact["fact_id"]
        assert fact["fact_id"] == fact["fact_id"].lower()
        assert fact["source_ref"] == data["path"]
        sort_keys.append((data["name"], data["kind"], data["path"], data["line"]))
    assert sort_keys == sorted(sort_keys)


def test_ev_01_empty_files_envelope(tmp_path: Path) -> None:
    files_env = _make_files_envelope([])
    result = collect_env_vars(tmp_path, files_env)
    assert list(result.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert result["type"] == TYPE_ID == "env_vars"
    assert result["status"] == "ok"
    assert result["provider"] == PROVIDER == "python.ast+dotenv"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "declared_files_count": 0,
        "declared_keys_count": 0,
        "referenced_keys_count": 0,
        "unique_declared_keys": [],
        "unique_referenced_keys": [],
    }
    _assert_properties(result)


def test_ev_02_readonly_no_walk_no_mutation(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            ".env": "LISTED_KEY=super_secret_1\n",
            "unlisted.env": "UNLISTED_KEY=super_secret_2\n",
            "unlisted.py": "import os\nos.getenv('UNLISTED_PY')\n",
        },
    )
    files_env = _make_files_envelope([".env"])
    snapshot = copy.deepcopy(files_env)

    result = collect_env_vars(str(tmp_path), files_env)
    assert files_env == snapshot
    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "declared", "name": "LISTED_KEY", "path": ".env", "line": 1}
    ]
    serialized = json.dumps(result)
    for forbidden in ["super_secret_1", "super_secret_2", "UNLISTED_KEY", "UNLISTED_PY"]:
        assert forbidden not in serialized
    _assert_properties(result)


def test_ev_03_dotenv_declarations_names_only_no_secrets(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            ".env": (
                "# comment\n\n"
                "API_TOKEN=sk_live_SECRET_99999\n"
                'export DB_PASS="hunter2_secret"\n'
                "NOT_AN_ASSIGNMENT\n"
                "123BAD=ignored\n"
            ),
            "deploy/.env.example": (
                "export APP_ENV=staging_val\n"
                "REDIS_URL=redis://user:pass@host/0\n"
            ),
        },
    )
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "declared", "name": "API_TOKEN", "path": ".env", "line": 3},
        {"kind": "declared", "name": "APP_ENV", "path": "deploy/.env.example", "line": 1},
        {"kind": "declared", "name": "DB_PASS", "path": ".env", "line": 4},
        {"kind": "declared", "name": "REDIS_URL", "path": "deploy/.env.example", "line": 2},
    ]
    serialized = json.dumps(result)
    for secret in ["sk_live_SECRET_99999", "hunter2_secret", "staging_val", "redis://user:pass@host/0"]:
        assert secret not in serialized
    assert result["pack"] == {
        "declared_files_count": 2,
        "declared_keys_count": 4,
        "referenced_keys_count": 0,
        "unique_declared_keys": ["API_TOKEN", "APP_ENV", "DB_PASS", "REDIS_URL"],
        "unique_referenced_keys": [],
    }
    _assert_properties(result)


def test_dotenv_utf8_bom_and_tab_export(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            ".env": "\ufeffBOM_KEY=secret_bom\nexport\tTAB_KEY=secret_tab\n".encode("utf-8"),
        },
    )
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "declared", "name": "BOM_KEY", "path": ".env", "line": 1},
        {"kind": "declared", "name": "TAB_KEY", "path": ".env", "line": 2},
    ]
    serialized = json.dumps(result)
    assert "secret_bom" not in serialized
    assert "secret_tab" not in serialized
    _assert_properties(result)


def test_ev_04_python_ast_env_references(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            "app/config.py": (
                "import os\n"
                "a = os.getenv('ALPHA_KEY', 'default_a')\n"
                "b = os.environ.get('BETA_KEY', 'default_b')\n"
                "c = os.environ.pop('GAMMA_KEY', None)\n"
                "d = os.environ['DELTA_KEY']\n"
                "e = os.getenv(key='EPSILON_KEY')\n"
                "dyn = 'DYNAMIC_KEY'\n"
                "f = os.getenv(dyn)\n"
                "g = other.getenv('IGNORED_KEY')\n"
                "h = os.getenv('')\n"
                "i = os.environ[0]\n"
            ),
        },
    )
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "referenced", "name": "ALPHA_KEY", "path": "app/config.py", "line": 2},
        {"kind": "referenced", "name": "BETA_KEY", "path": "app/config.py", "line": 3},
        {"kind": "referenced", "name": "DELTA_KEY", "path": "app/config.py", "line": 5},
        {"kind": "referenced", "name": "EPSILON_KEY", "path": "app/config.py", "line": 6},
        {"kind": "referenced", "name": "GAMMA_KEY", "path": "app/config.py", "line": 4},
    ]
    assert result["pack"] == {
        "declared_files_count": 0,
        "declared_keys_count": 0,
        "referenced_keys_count": 5,
        "unique_declared_keys": [],
        "unique_referenced_keys": ["ALPHA_KEY", "BETA_KEY", "DELTA_KEY", "EPSILON_KEY", "GAMMA_KEY"],
    }
    _assert_properties(result)


def test_ev_05_mixed_sorting_dedup_and_no_verdicts(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            ".env": "SHARED_KEY=secret_shared\nONLY_DECLARED=secret_only\n",
            "svc.py": (
                "import os\n"
                "x = os.getenv('SHARED_KEY') or os.getenv('SHARED_KEY')\n"
                "y = os.environ['ONLY_REFERENCED']\n"
            ),
        },
    )
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "declared", "name": "ONLY_DECLARED", "path": ".env", "line": 2},
        {"kind": "referenced", "name": "ONLY_REFERENCED", "path": "svc.py", "line": 3},
        {"kind": "declared", "name": "SHARED_KEY", "path": ".env", "line": 1},
        {"kind": "referenced", "name": "SHARED_KEY", "path": "svc.py", "line": 2},
    ]
    serialized = json.dumps(result)
    assert "secret_shared" not in serialized
    assert "secret_only" not in serialized
    assert list(result["pack"].keys()) == [
        "declared_files_count",
        "declared_keys_count",
        "referenced_keys_count",
        "unique_declared_keys",
        "unique_referenced_keys",
    ]
    _assert_properties(result)


def test_ev_06_symlinks_and_non_code_skipped(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            "main.py": "import os\nos.getenv('REAL_KEY')\n",
            "README.md": "os.getenv('DOC_KEY')\n",
            "settings.json": "{}\n",
        },
    )
    files_env = _make_files_envelope(
        paths,
        extra_entries=[
            {"path": ".env.link", "ext": ".link", "is_symlink": True},
            {"path": "link.py", "ext": ".py", "is_symlink": True},
            {"path": "link.c", "ext": ".c", "is_symlink": True},
        ],
    )
    result = collect_env_vars(tmp_path, files_env)
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "referenced", "name": "REAL_KEY", "path": "main.py", "line": 2}
    ]
    _assert_properties(result)


def test_ev_07_non_python_code_no_regex_partial(tmp_path: Path) -> None:
    paths = _write_files(
        tmp_path,
        {
            "main.py": "import os\nos.getenv('PY_KEY')\n",
            "native/helper.c": 'const char *v = getenv("C_KEY");\n',
            "native/kernel.cu": 'const char *v = getenv("CU_KEY");\n',
            "web/app.ts": "const v = process.env.TS_KEY;\n",
        },
    )
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "partial"
    assert [f["data"] for f in result["facts"]] == [
        {"kind": "referenced", "name": "PY_KEY", "path": "main.py", "line": 2}
    ]
    assert result["unchecked"] == [
        {"item": "native/helper.c", "reason": "no_env_provider:.c"},
        {"item": "native/kernel.cu", "reason": "no_env_provider:.cu"},
        {"item": "web/app.ts", "reason": "no_env_provider:.ts"},
    ]
    _assert_properties(result)


def test_ev_08_syntax_nul_byte_and_oserror_unavailable(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            "broken.py": "def bad(:\n",
            "nul_byte.py": b'import os\x00os.getenv("X")\n',
            ".env.bad": b"\xff\xfeBAD=1\n",
        },
    )
    files_env = _make_files_envelope([".env.bad", "broken.py", "missing.py", "nul_byte.py"])
    result = collect_env_vars(tmp_path, files_env)
    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert [u["item"] for u in result["unchecked"]] == [
        ".env.bad",
        "broken.py",
        "missing.py",
        "nul_byte.py",
    ]
    assert result["pack"] == {
        "declared_files_count": 0,
        "declared_keys_count": 0,
        "referenced_keys_count": 0,
        "unique_declared_keys": [],
        "unique_referenced_keys": [],
    }
    _assert_properties(result)


def test_ev_09_pack_top_k_and_sorting(tmp_path: Path) -> None:
    env_lines = "\n".join(f"DECL_{i:02d}=secret_{i}" for i in range(12, 0, -1)) + "\n"
    py_lines = "import os\n" + "\n".join(f"os.getenv('REF_{i:02d}')" for i in range(12, 0, -1)) + "\n"
    paths = _write_files(tmp_path, {".env": env_lines, "app.py": py_lines})
    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["declared_files_count"] == 1
    assert pack["declared_keys_count"] == 12
    assert pack["referenced_keys_count"] == 12
    assert pack["unique_declared_keys"] == [f"DECL_{i:02d}" for i in range(1, 11)]
    assert pack["unique_referenced_keys"] == [f"REF_{i:02d}" for i in range(1, 11)]
    _assert_properties(result)


def test_ev_10_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    decl_keys = [f"DECL_{i:02d}_" + ("D" * 340) for i in range(10)]
    ref_keys = [f"REF_{i:02d}_" + ("R" * 340) for i in range(10)]
    env_lines = "\n".join(f"{k}=secret_val" for k in decl_keys) + "\n"
    py_lines = "import os\n" + "\n".join(f"os.getenv('{k}')" for k in ref_keys) + "\n"
    paths = _write_files(tmp_path, {".env": env_lines, "app.py": py_lines})

    result = collect_env_vars(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["declared_files_count"] == 1
    assert pack["declared_keys_count"] == 10
    assert pack["referenced_keys_count"] == 10
    assert len(pack["unique_referenced_keys"]) < len(pack["unique_declared_keys"])
    assert len(pack["unique_declared_keys"]) == 10
    assert pack["unique_referenced_keys"] == sorted(ref_keys)[: len(pack["unique_referenced_keys"])]
    _assert_properties(result)


@pytest.mark.parametrize(
    "bad_root",
    [
        "/nonexistent/path/for/zhiyimap_ev_11",
        "",
        "   ",
        123,  # type: ignore[list-item]
    ],
)
def test_ev_11_invalid_repo_root_raises(bad_root: object) -> None:
    with pytest.raises(ValueError):
        collect_env_vars(bad_root, _make_files_envelope([]))  # type: ignore[arg-type]


def test_ev_11_file_as_repo_root_raises(tmp_path: Path) -> None:
    f = tmp_path / "not_a_dir.txt"
    f.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_env_vars(f, _make_files_envelope([]))


@pytest.mark.parametrize(
    "bad_envelope",
    [
        "not_a_dict",
        {"type": "symbols", "facts": []},
        {"type": "files", "facts": "not_a_list"},
        {"type": "files", "facts": ["not_a_dict"]},
        {"type": "files", "facts": [{"data": "not_a_dict"}]},
        {"type": "files", "facts": [{"data": {"path": ""}}]},
        {"type": "files", "facts": [{"data": {"path": "   "}}]},
        {"type": "files", "facts": [{"data": {"path": 42}}]},
    ],
)
def test_ev_12_invalid_files_envelope_raises(tmp_path: Path, bad_envelope: object) -> None:
    with pytest.raises(ValueError):
        collect_env_vars(tmp_path, bad_envelope)  # type: ignore[arg-type]
