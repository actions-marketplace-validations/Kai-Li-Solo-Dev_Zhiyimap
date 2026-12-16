from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tomllib

TYPE_ID: str = "build_config"
PROVIDER: str = "stdlib:tomllib+json"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
PACK_BACKOFF_FIELDS: tuple[str, ...] = (
    "sample_dependencies",
    "sample_entrypoints",
    "detected_systems",
)
UNSTRUCTURED_BUILD_FILENAMES: dict[str, str] = {
    "CMakeLists.txt": "cmake",
    "Makefile": "make",
    "GNUmakefile": "make",
    "go.mod": "go",
    "build.gradle": "gradle",
    "pom.xml": "maven",
    "project.godot": "godot",
    "setup.cfg": "python_setup_cfg",
}
UNSTRUCTURED_BUILD_EXTS: dict[str, str] = {
    ".csproj": "dotnet",
    ".sln": "dotnet",
    ".uproject": "unreal",
}
_PEP508_DELIMITERS: str = "[<>=!~;@ \t\r\n"


def collect_build_config(
    repo_root: str | Path, files_envelope: dict[str, object]
) -> dict[str, object]:
    resolved_root = _resolve_repo_root(repo_root)
    file_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    parsed_count = 0
    for fact in file_facts:
        parsed_count += _process_file_fact(resolved_root, fact, facts, unchecked)
    final_facts = _finalize_facts(facts)
    unchecked.sort(key=lambda item: (item["item"], item["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(parsed_count, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(final_facts),
        "facts": final_facts,
    }


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must not be empty")
    resolved = Path(repo_root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return resolved


def _validate_files_envelope(files_envelope: dict[str, object]) -> list[object]:
    if not isinstance(files_envelope, dict):
        raise ValueError("files_envelope must be a dict")
    if files_envelope.get("type") != "files":
        raise ValueError("files_envelope type must be 'files'")
    facts = files_envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError("files_envelope facts must be a list")
    return facts


def _extract_file_entry(fact: object) -> tuple[str, str, bool]:
    if not isinstance(fact, dict):
        raise ValueError("files fact entry must be a dict")
    data = fact.get("data")
    if not isinstance(data, dict):
        raise ValueError("files fact data must be a dict")
    posix_path = data.get("path")
    if not isinstance(posix_path, str) or not posix_path.strip():
        raise ValueError("files fact data.path must be a non-empty str")
    raw_ext = data.get("ext", Path(posix_path).suffix)
    return posix_path, str(raw_ext).lower(), bool(data.get("is_symlink", False))


def _compute_fact_id(kind: str, path: str, name: str) -> str:
    raw = f"{kind}|{path}|{name}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


def _make_fact(source_ref: str, data: dict[str, object]) -> dict[str, object]:
    fact_id = _compute_fact_id(
        str(data["kind"]), str(data["path"]), str(data.get("name", ""))
    )
    return {"fact_id": fact_id, "source_ref": source_ref, "data": data}


def _str_field(mapping: dict[str, object], key: str) -> str:
    value = mapping.get(key)
    return value if isinstance(value, str) else ""


def _extract_pep508_name(raw_spec: str) -> str:
    text = raw_spec.lstrip()
    for idx, ch in enumerate(text):
        if ch in _PEP508_DELIMITERS:
            return text[:idx]
    return text


def _read_toml_manifest(
    file_path: Path, posix_path: str, unchecked: list[dict[str, str]]
) -> dict[str, object] | None:
    try:
        return tomllib.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return None


def _read_json_manifest(
    file_path: Path, posix_path: str, unchecked: list[dict[str, str]]
) -> dict[str, object] | None:
    try:
        parsed = json.loads(file_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON root must be an object")
        return parsed
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return None


def _append_python_dep_list(
    posix_path: str, raw_deps: object, group: str, facts: list[dict[str, object]]
) -> None:
    if not isinstance(raw_deps, list):
        return
    for raw_spec in raw_deps:
        dep_name = _extract_pep508_name(raw_spec) if isinstance(raw_spec, str) else ""
        if not dep_name:
            continue
        facts.append(_make_fact(posix_path, {
            "kind": "dependency", "path": posix_path, "name": dep_name,
            "system": "python", "group": group, "spec": raw_spec,
        }))


def _append_python_optional_deps(
    posix_path: str, optional_deps: object, facts: list[dict[str, object]]
) -> None:
    if not isinstance(optional_deps, dict):
        return
    for extra, raw_deps in optional_deps.items():
        _append_python_dep_list(posix_path, raw_deps, f"optional:{extra}", facts)


def _append_python_scripts(
    posix_path: str, scripts: object, facts: list[dict[str, object]]
) -> None:
    if not isinstance(scripts, dict):
        return
    for script_name, target in scripts.items():
        if not isinstance(script_name, str) or not script_name:
            continue
        facts.append(_make_fact(posix_path, {
            "kind": "entrypoint", "path": posix_path, "name": script_name,
            "system": "python", "entrypoint_kind": "console_script", "target": str(target),
        }))


def _parse_pyproject(
    repo_root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    parsed = _read_toml_manifest(repo_root / posix_path, posix_path, unchecked)
    if parsed is None:
        return 0
    raw_project = parsed.get("project")
    project = raw_project if isinstance(raw_project, dict) else {}
    raw_build = parsed.get("build-system")
    build_system = raw_build if isinstance(raw_build, dict) else {}
    facts.append(_make_fact(posix_path, {
        "kind": "manifest", "path": posix_path, "name": _str_field(project, "name"),
        "system": "python", "version": _str_field(project, "version"),
        "build_backend": _str_field(build_system, "build-backend"),
    }))
    _append_python_dep_list(posix_path, project.get("dependencies"), "main", facts)
    _append_python_optional_deps(posix_path, project.get("optional-dependencies"), facts)
    _append_python_scripts(posix_path, project.get("scripts"), facts)
    return 1


def _append_mapping_deps(
    posix_path: str, raw_deps: object, system: str, group: str, facts: list[dict[str, object]]
) -> None:
    if not isinstance(raw_deps, dict):
        return
    for dep_name in raw_deps:
        if not isinstance(dep_name, str) or not dep_name:
            continue
        facts.append(_make_fact(posix_path, {
            "kind": "dependency", "path": posix_path, "name": dep_name,
            "system": system, "group": group,
        }))


def _append_node_bins(
    posix_path: str, raw_bin: object, default_name: str, facts: list[dict[str, object]]
) -> None:
    if isinstance(raw_bin, str):
        facts.append(_make_fact(posix_path, {
            "kind": "entrypoint", "path": posix_path, "name": default_name or "bin",
            "system": "node", "entrypoint_kind": "node_bin", "target": raw_bin,
        }))
        return
    if not isinstance(raw_bin, dict):
        return
    for bin_name, target in raw_bin.items():
        facts.append(_make_fact(posix_path, {
            "kind": "entrypoint", "path": posix_path, "name": str(bin_name),
            "system": "node", "entrypoint_kind": "node_bin", "target": str(target),
        }))


def _parse_package_json(
    repo_root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    parsed = _read_json_manifest(repo_root / posix_path, posix_path, unchecked)
    if parsed is None:
        return 0
    pkg_name = _str_field(parsed, "name")
    facts.append(_make_fact(posix_path, {
        "kind": "manifest", "path": posix_path, "name": pkg_name,
        "system": "node", "version": _str_field(parsed, "version"),
    }))
    _append_mapping_deps(posix_path, parsed.get("dependencies"), "node", "main", facts)
    _append_mapping_deps(posix_path, parsed.get("devDependencies"), "node", "dev", facts)
    _append_node_bins(posix_path, parsed.get("bin"), pkg_name, facts)
    return 1


def _parse_cargo_toml(
    repo_root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    parsed = _read_toml_manifest(repo_root / posix_path, posix_path, unchecked)
    if parsed is None:
        return 0
    raw_package = parsed.get("package")
    package = raw_package if isinstance(raw_package, dict) else {}
    facts.append(_make_fact(posix_path, {
        "kind": "manifest", "path": posix_path, "name": _str_field(package, "name"),
        "system": "rust", "version": _str_field(package, "version"),
    }))
    _append_mapping_deps(posix_path, parsed.get("dependencies"), "rust", "main", facts)
    _append_mapping_deps(posix_path, parsed.get("dev-dependencies"), "rust", "dev", facts)
    return 1


def _detect_unstructured_system(basename: str, ext: str) -> str | None:
    if basename in UNSTRUCTURED_BUILD_FILENAMES:
        return UNSTRUCTURED_BUILD_FILENAMES[basename]
    return UNSTRUCTURED_BUILD_EXTS.get(ext)


def _process_structured_file(
    repo_root: Path, posix_path: str, basename: str,
    facts: list[dict[str, object]], unchecked: list[dict[str, str]],
) -> int | None:
    if basename == "pyproject.toml":
        return _parse_pyproject(repo_root, posix_path, facts, unchecked)
    if basename == "package.json":
        return _parse_package_json(repo_root, posix_path, facts, unchecked)
    if basename == "Cargo.toml":
        return _parse_cargo_toml(repo_root, posix_path, facts, unchecked)
    if basename == "__main__.py":
        facts.append(_make_fact(posix_path, {
            "kind": "entrypoint", "path": posix_path, "name": posix_path,
            "system": "python", "entrypoint_kind": "python_main",
        }))
        return 1
    return None


def _process_file_fact(
    repo_root: Path, fact: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    posix_path, ext, is_symlink = _extract_file_entry(fact)
    if is_symlink:
        return 0
    basename = posix_path.rsplit("/", 1)[-1]
    handled = _process_structured_file(repo_root, posix_path, basename, facts, unchecked)
    if handled is not None:
        return handled
    system = _detect_unstructured_system(basename, ext)
    if system is not None:
        facts.append(_make_fact(posix_path, {
            "kind": "build_file", "path": posix_path, "system": system,
        }))
        unchecked.append({"item": posix_path, "reason": f"no_build_parser:{system}"})
    return 0


def _finalize_facts(facts: list[dict[str, object]]) -> list[dict[str, object]]:
    dedup: dict[str, dict[str, object]] = {}
    for fact in facts:
        dedup.setdefault(str(fact["fact_id"]), fact)
    return sorted(
        dedup.values(),
        key=lambda f: (str(f["data"]["kind"]), str(f["data"]["path"]), str(f["data"].get("name", ""))),
    )


def _determine_status(parsed_count: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if parsed_count == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> None:
    for field in PACK_BACKOFF_FIELDS:
        items = pack[field]
        while items and _pack_byte_size(pack) > max_bytes:
            items.pop()


def _accumulate_pack_fact(
    fact: dict[str, object], systems: set[str], counts: dict[str, int], dep_names: set[str], ep_names: set[str]
) -> None:
    data = fact["data"]
    systems.add(str(data["system"]))
    kind = data["kind"]
    if kind == "manifest":
        counts["manifests"] += 1
    if kind == "dependency":
        counts["dependencies"] += 1
        dep_names.add(str(data["name"]))
    if kind == "entrypoint":
        counts["entrypoints"] += 1
        ep_names.add(str(data["name"]))


def _build_pack(facts: list[dict[str, object]]) -> dict[str, object]:
    systems: set[str] = set()
    counts = {"manifests": 0, "dependencies": 0, "entrypoints": 0}
    dep_names: set[str] = set()
    ep_names: set[str] = set()
    for fact in facts:
        _accumulate_pack_fact(fact, systems, counts, dep_names, ep_names)
    pack: dict[str, object] = {
        "detected_systems": sorted(systems)[:PACK_TOP_K],
        "manifests_count": counts["manifests"],
        "dependencies_count": counts["dependencies"],
        "entrypoints_count": counts["entrypoints"],
        "sample_dependencies": sorted(dep_names)[:PACK_TOP_K],
        "sample_entrypoints": sorted(ep_names)[:PACK_TOP_K],
    }
    _trim_pack_to_budget(pack)
    return pack
