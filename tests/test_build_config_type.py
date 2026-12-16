from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from zhiyimap.types.build_config_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    PROVIDER,
    TYPE_ID,
    _extract_file_entry,
    _extract_pep508_name,
    _pack_byte_size,
    collect_build_config,
)


def _make_files_envelope(
    paths: list[str] | None = None,
    entries: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    facts: list[dict[str, object]] = []
    for p in paths or []:
        facts.append({
            "fact_id": hashlib.sha1(p.encode("utf-8")).hexdigest()[:12],
            "source_ref": p,
            "data": {
                "path": p,
                "ext": Path(p).suffix.lower(),
                "is_symlink": False,
            },
        })
    for entry in entries or []:
        p = str(entry["path"])
        facts.append({
            "fact_id": hashlib.sha1(p.encode("utf-8")).hexdigest()[:12],
            "source_ref": p,
            "data": dict(entry),
        })
    return {
        "type": "files",
        "status": "ok",
        "provider": "stdlib:os.walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _write_files(repo_root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = repo_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _assert_properties(envelope: dict[str, object]) -> None:
    pack = envelope["pack"]
    assert _pack_byte_size(pack) <= PACK_MAX_BYTES
    for field in ("detected_systems", "sample_dependencies", "sample_entrypoints"):
        items = pack[field]
        assert len(items) <= PACK_TOP_K
        assert items == sorted(set(items))

    facts = envelope["facts"]
    sort_keys = []
    seen_ids: set[str] = set()
    for fact in facts:
        data = fact["data"]
        expected_id = hashlib.sha1(
            f"{data['kind']}|{data['path']}|{data.get('name', '')}".encode("utf-8")
        ).hexdigest()[:12]
        assert fact["fact_id"] == expected_id
        assert len(fact["fact_id"]) == 12
        assert ":" not in fact["fact_id"]
        assert fact["fact_id"] == fact["fact_id"].lower()
        assert fact["fact_id"] not in seen_ids
        seen_ids.add(fact["fact_id"])
        sort_keys.append((data["kind"], data["path"], str(data.get("name", ""))))
    assert sort_keys == sorted(sort_keys)

    unchecked = envelope["unchecked"]
    unchecked_keys = [(u["item"], u["reason"]) for u in unchecked]
    assert unchecked_keys == sorted(unchecked_keys)


def test_bc01_empty_files_envelope(tmp_path: Path) -> None:
    env = _make_files_envelope()
    result = collect_build_config(tmp_path, env)
    assert list(result.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert result["type"] == TYPE_ID == "build_config"
    assert result["status"] == "ok"
    assert result["provider"] == PROVIDER == "stdlib:tomllib+json"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "detected_systems": [],
        "manifests_count": 0,
        "dependencies_count": 0,
        "entrypoints_count": 0,
        "sample_dependencies": [],
        "sample_entrypoints": [],
    }
    _assert_properties(result)


def test_bc02_readonly_no_walk_no_mutation(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "listed/pyproject.toml": "[project]\nname = 'listed'\nversion = '0.1.0'\n",
        "unlisted/pyproject.toml": "[project]\nname = 'unlisted'\nversion = '9.9.9'\n",
    })
    files_env = _make_files_envelope(paths=["listed/pyproject.toml"])
    snapshot = copy.deepcopy(files_env)
    result = collect_build_config(str(tmp_path), files_env)
    assert files_env == snapshot
    assert result["status"] == "ok"
    manifests = [f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "manifest"]
    assert manifests == ["listed"]
    assert result["pack"]["manifests_count"] == 1
    assert result["pack"]["dependencies_count"] == 0
    assert result["pack"]["entrypoints_count"] == 0
    _assert_properties(result)


def test_bc03_pyproject_toml_extraction(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "pyproject.toml": (
            "[build-system]\n"
            "build-backend = 'setuptools.build_meta'\n\n"
            "[project]\n"
            "name = 'demo'\n"
            "version = '1.2.3'\n"
            "dependencies = ['requests>=2.31', 'click']\n\n"
            "[project.optional-dependencies]\n"
            "dev = ['pytest>=8.0']\n\n"
            "[project.scripts]\n"
            "demo-cli = 'demo.cli:main'\n"
        ),
    })
    result = collect_build_config(tmp_path, _make_files_envelope(["pyproject.toml"]))
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    manifests = [f["data"] for f in result["facts"] if f["data"]["kind"] == "manifest"]
    assert manifests == [{
        "kind": "manifest",
        "path": "pyproject.toml",
        "name": "demo",
        "system": "python",
        "version": "1.2.3",
        "build_backend": "setuptools.build_meta",
    }]
    deps = sorted(f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "dependency")
    eps = sorted(f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "entrypoint")
    assert deps == ["click", "pytest", "requests"]
    assert eps == ["demo-cli"]
    assert result["pack"] == {
        "detected_systems": ["python"],
        "manifests_count": 1,
        "dependencies_count": 3,
        "entrypoints_count": 1,
        "sample_dependencies": ["click", "pytest", "requests"],
        "sample_entrypoints": ["demo-cli"],
    }
    _assert_properties(result)


def test_bc04_package_json_extraction(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "web/package.json": json.dumps({
            "name": "web-app",
            "version": "2.0.0",
            "dependencies": {"react": "^18.0.0"},
            "devDependencies": {"vitest": "^1.0.0"},
            "bin": {"web-cli": "./bin/cli.js"},
        }),
        "tool/package.json": json.dumps({
            "name": "solo-tool",
            "version": "0.5.0",
            "bin": "./index.js",
        }),
    })
    result = collect_build_config(
        tmp_path, _make_files_envelope(["web/package.json", "tool/package.json"])
    )
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    deps = sorted(f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "dependency")
    eps = sorted(f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "entrypoint")
    assert deps == ["react", "vitest"]
    assert eps == ["solo-tool", "web-cli"]
    assert result["pack"] == {
        "detected_systems": ["node"],
        "manifests_count": 2,
        "dependencies_count": 2,
        "entrypoints_count": 2,
        "sample_dependencies": ["react", "vitest"],
        "sample_entrypoints": ["solo-tool", "web-cli"],
    }
    _assert_properties(result)


def test_bc05_cargo_toml_extraction(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "Cargo.toml": (
            "[package]\n"
            "name = 'zhiyilink'\n"
            "version = '0.3.0'\n\n"
            "[dependencies]\n"
            "serde = '1.0'\n\n"
            "[dev-dependencies]\n"
            "insta = '1.34'\n"
        ),
    })
    result = collect_build_config(tmp_path, _make_files_envelope(["Cargo.toml"]))
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    manifests = [f["data"] for f in result["facts"] if f["data"]["kind"] == "manifest"]
    assert manifests == [{
        "kind": "manifest",
        "path": "Cargo.toml",
        "name": "zhiyilink",
        "system": "rust",
        "version": "0.3.0",
    }]
    deps = sorted(f["data"]["name"] for f in result["facts"] if f["data"]["kind"] == "dependency")
    assert deps == ["insta", "serde"]
    assert result["pack"] == {
        "detected_systems": ["rust"],
        "manifests_count": 1,
        "dependencies_count": 2,
        "entrypoints_count": 0,
        "sample_dependencies": ["insta", "serde"],
        "sample_entrypoints": [],
    }
    _assert_properties(result)


def test_bc06_python_main_entrypoint(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "zhiyimap/__main__.py": "from zhiyimap.cli import main\nmain()\n",
    })
    result = collect_build_config(tmp_path, _make_files_envelope(["zhiyimap/__main__.py"]))
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    eps = [f["data"] for f in result["facts"] if f["data"]["kind"] == "entrypoint"]
    assert eps == [{
        "kind": "entrypoint",
        "path": "zhiyimap/__main__.py",
        "name": "zhiyimap/__main__.py",
        "system": "python",
        "entrypoint_kind": "python_main",
    }]
    assert result["pack"] == {
        "detected_systems": ["python"],
        "manifests_count": 0,
        "dependencies_count": 0,
        "entrypoints_count": 1,
        "sample_dependencies": [],
        "sample_entrypoints": ["zhiyimap/__main__.py"],
    }
    _assert_properties(result)


def test_bc07_symlinks_and_unrelated_files_skipped(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "README.md": "# docs\n",
        "src/app.py": "print('hi')\n",
    })
    files_env = _make_files_envelope(
        paths=["README.md", "src/app.py"],
        entries=[
            {"path": "pyproject.toml", "ext": ".toml", "is_symlink": True},
            {"path": "Makefile", "ext": "", "is_symlink": True},
            {"path": "pkg/__main__.py", "ext": ".py", "is_symlink": True},
        ],
    )
    result = collect_build_config(tmp_path, files_env)
    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["facts"] == []
    _assert_properties(result)


def test_bc08_unstructured_build_files_disclosed_partial(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "pyproject.toml": "[project]\nname = 'hybrid'\nversion = '0.1.0'\n",
        "CMakeLists.txt": "project(native)\n",
        "Makefile": "all:\n\techo hi\n",
        "go.mod": "module example.com/app\n",
        "game/project.godot": "config_version=5\n",
        "dotnet/App.csproj": "<Project></Project>\n",
    })
    paths = [
        "pyproject.toml",
        "CMakeLists.txt",
        "Makefile",
        "go.mod",
        "game/project.godot",
        "dotnet/App.csproj",
    ]
    result = collect_build_config(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "partial"
    assert result["unchecked"] == [
        {"item": "CMakeLists.txt", "reason": "no_build_parser:cmake"},
        {"item": "Makefile", "reason": "no_build_parser:make"},
        {"item": "dotnet/App.csproj", "reason": "no_build_parser:dotnet"},
        {"item": "game/project.godot", "reason": "no_build_parser:godot"},
        {"item": "go.mod", "reason": "no_build_parser:go"},
    ]
    build_files = [f for f in result["facts"] if f["data"]["kind"] == "build_file"]
    assert len(build_files) == 5
    assert result["pack"]["manifests_count"] == 1
    assert result["pack"]["dependencies_count"] == 0
    assert result["pack"]["entrypoints_count"] == 0
    _assert_properties(result)


def test_bc09_unstructured_only_unavailable(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.20)\n",
        "GNUmakefile": "build:\n\ttrue\n",
        "build.gradle": "plugins {}\n",
        "pom.xml": "<project/>\n",
        "setup.cfg": "[metadata]\n",
        "App.sln": "Microsoft Visual Studio Solution\n",
        "Game.uproject": "{}\n",
    })
    paths = [
        "CMakeLists.txt",
        "GNUmakefile",
        "build.gradle",
        "pom.xml",
        "setup.cfg",
        "App.sln",
        "Game.uproject",
    ]
    result = collect_build_config(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "unavailable"
    assert result["unchecked"] == [
        {"item": "App.sln", "reason": "no_build_parser:dotnet"},
        {"item": "CMakeLists.txt", "reason": "no_build_parser:cmake"},
        {"item": "GNUmakefile", "reason": "no_build_parser:make"},
        {"item": "Game.uproject", "reason": "no_build_parser:unreal"},
        {"item": "build.gradle", "reason": "no_build_parser:gradle"},
        {"item": "pom.xml", "reason": "no_build_parser:maven"},
        {"item": "setup.cfg", "reason": "no_build_parser:python_setup_cfg"},
    ]
    assert result["pack"]["manifests_count"] == 0
    assert result["pack"]["dependencies_count"] == 0
    assert result["pack"]["entrypoints_count"] == 0
    _assert_properties(result)


def test_bc10_malformed_and_unreadable_manifests(tmp_path: Path) -> None:
    _write_files(tmp_path, {
        "pyproject.toml": "[project\nbroken = true\n",
        "package.json": "[1, 2, 3]",
        "Cargo.toml": "not valid toml ===",
    })
    paths = ["pyproject.toml", "package.json", "Cargo.toml", "missing/package.json"]
    result = collect_build_config(tmp_path, _make_files_envelope(paths))
    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert [u["item"] for u in result["unchecked"]] == [
        "Cargo.toml",
        "missing/package.json",
        "package.json",
        "pyproject.toml",
    ]
    _assert_properties(result)

    # When a valid __main__.py also exists, status becomes partial.
    _write_files(tmp_path, {"pkg/__main__.py": "pass\n"})
    partial_result = collect_build_config(
        tmp_path, _make_files_envelope(paths + ["pkg/__main__.py"])
    )
    assert partial_result["status"] == "partial"
    assert partial_result["pack"]["entrypoints_count"] == 1
    _assert_properties(partial_result)


def test_bc11_pack_top_k_cap_and_exact_totals(tmp_path: Path) -> None:
    deps = ", ".join(f"'dep-{i:02d}>=1.0'" for i in range(15))
    scripts = "\n".join(f"cli-{i:02d} = 'pkg.cli:run_{i}'" for i in range(12))
    _write_files(tmp_path, {
        "pyproject.toml": (
            f"[project]\nname = 'big'\nversion = '1.0.0'\ndependencies = [{deps}]\n\n"
            f"[project.scripts]\n{scripts}\n"
        ),
    })
    result = collect_build_config(tmp_path, _make_files_envelope(["pyproject.toml"]))
    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["manifests_count"] == 1
    assert pack["dependencies_count"] == 15
    assert pack["entrypoints_count"] == 12
    assert len(pack["sample_dependencies"]) == 10
    assert len(pack["sample_entrypoints"]) == 10
    assert _pack_byte_size(pack) <= 4096
    _assert_properties(result)


def test_bc12_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    deps = ", ".join(f"'dep-{i:02d}-" + ("a" * 440) + "'" for i in range(10))
    scripts = "\n".join(f"cli-{i:02d}-" + ("b" * 190) + " = 'pkg:main'" for i in range(10))
    _write_files(tmp_path, {
        "pyproject.toml": (
            f"[project]\nname = 'huge'\nversion = '1.0.0'\ndependencies = [{deps}]\n\n"
            f"[project.scripts]\n{scripts}\n"
        ),
    })
    result = collect_build_config(tmp_path, _make_files_envelope(["pyproject.toml"]))
    assert result["status"] == "ok"
    pack = result["pack"]
    assert _pack_byte_size(pack) <= 4096
    assert pack["manifests_count"] == 1
    assert pack["dependencies_count"] == 10
    assert pack["entrypoints_count"] == 10
    assert len(pack["sample_dependencies"]) < 10
    assert len(pack["sample_entrypoints"]) == 10
    _assert_properties(result)


def test_bc13_invalid_repo_root_raises(tmp_path: Path) -> None:
    env = _make_files_envelope()
    with pytest.raises(ValueError):
        collect_build_config("/nonexistent/path/for/zhiyimap_bc_13", env)
    with pytest.raises(ValueError):
        collect_build_config("   ", env)
    with pytest.raises(ValueError):
        collect_build_config(123, env)  # type: ignore[arg-type]
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_build_config(file_path, env)


def test_bc14_invalid_files_envelope_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, "not_a_dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, {"type": "symbols", "facts": []})
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, {"type": "files", "facts": "bad"})
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, {"type": "files", "facts": ["not_a_dict"]})
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, {"type": "files", "facts": [{"data": "bad"}]})
    with pytest.raises(ValueError):
        collect_build_config(tmp_path, {"type": "files", "facts": [{"data": {"path": "  "}}]})


def test_advisories_pep508_ext_fallback_workspace_and_dedup(tmp_path: Path) -> None:
    # Advisory 1: PEP 508 delimiters without regex & empty results skipped.
    assert _extract_pep508_name("  requests[security]>=2.31 ; python_version >= '3.11'") == "requests"
    assert _extract_pep508_name("pkg@https://example.com/pkg.whl") == "pkg"
    assert _extract_pep508_name("foo~=1.0") == "foo"
    assert _extract_pep508_name("bar!=2.0") == "bar"
    assert _extract_pep508_name("baz<3") == "baz"
    assert _extract_pep508_name("qux==1.2") == "qux"
    assert _extract_pep508_name("   >=1.0") == ""
    assert _extract_pep508_name("   ") == ""

    # Advisory 2: absent ext derived from posix_path and is_symlink defaults to False.
    assert _extract_file_entry({"data": {"path": "dotnet/App.CSPROJ"}}) == (
        "dotnet/App.CSPROJ",
        ".csproj",
        False,
    )

    # Advisory 3 & 4: minimal/workspace TOML manifests & first-seen deduplication.
    _write_files(tmp_path, {
        "ws_py/pyproject.toml": (
            "[project]\n"
            "dependencies = ['dup>=1.0', '   >=2.0', '']\n"
            "[project.optional-dependencies]\n"
            "dev = ['dup>=2.0']\n"
        ),
        "ws_rust/Cargo.toml": "[workspace]\nmembers = ['crates/*']\n",
        "ws_node/package.json": json.dumps({"bin": "./cli.js"}),
    })
    files_env = _make_files_envelope(entries=[
        {"path": "ws_py/pyproject.toml"},
        {"path": "ws_rust/Cargo.toml"},
        {"path": "ws_node/package.json"},
    ])
    result = collect_build_config(tmp_path, files_env)
    assert result["status"] == "ok"
    dup_facts = [
        f["data"] for f in result["facts"]
        if f["data"]["kind"] == "dependency" and f["data"]["name"] == "dup"
    ]
    assert len(dup_facts) == 1
    assert dup_facts[0]["group"] == "main"
    node_eps = [
        f["data"] for f in result["facts"]
        if f["data"]["kind"] == "entrypoint" and f["data"]["system"] == "node"
    ]
    assert node_eps[0]["name"] == "bin"
    _assert_properties(result)
