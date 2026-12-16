"""Environment variable name collector (env_vars_type) for Zhiyimap v3."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path, PurePosixPath

TYPE_ID: str = "env_vars"
PROVIDER: str = "python.ast+dotenv"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
NON_PY_CODE_EXTS: frozenset[str] = frozenset({
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".cu",
    ".cuh",
    ".rs",
    ".go",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".cs",
    ".java",
    ".gd",
    ".glsl",
    ".hlsl",
})


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must be non-empty")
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
        raise ValueError("file fact must be a dict")
    data = fact.get("data")
    if not isinstance(data, dict):
        raise ValueError("file fact data must be a dict")
    posix_path = data.get("path")
    if not isinstance(posix_path, str) or not posix_path.strip():
        raise ValueError("file fact data.path must be a non-empty string")
    raw_ext = data.get("ext", PurePosixPath(posix_path).suffix)
    ext = str(raw_ext).lower()
    is_symlink = data.get("is_symlink") is True
    return posix_path, ext, is_symlink


def _is_dotenv_path(posix_path: str) -> bool:
    name = PurePosixPath(posix_path).name
    return name == ".env" or name.startswith(".env.")


def _compute_fact_id(kind: str, name: str, posix_path: str, line: int) -> str:
    payload = f"{kind}:{name}:{posix_path}:{line}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def _make_fact(kind: str, name: str, posix_path: str, line: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(kind, name, posix_path, line),
        "source_ref": posix_path,
        "data": {
            "kind": kind,
            "name": name,
            "path": posix_path,
            "line": line,
        },
    }


def _parse_dotenv_line(raw_line: str) -> str | None:
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith(("export ", "export\t")):
        stripped = stripped[6:].lstrip()
    key, sep, _ = stripped.partition("=")
    name = key.strip()
    if sep != "=" or not name.isidentifier():
        return None
    return name


def _parse_dotenv_file(
    root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    try:
        text = (root / posix_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    for line_no, raw_line in enumerate(text.removeprefix("\ufeff").splitlines(), start=1):
        name = _parse_dotenv_line(raw_line)
        if name is not None:
            facts.append(_make_fact("declared", name, posix_path, line_no))
    return 1


def _is_os_environ_attr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def _is_os_getenv_call(func: ast.AST) -> bool:
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "getenv"
        and isinstance(func.value, ast.Name)
        and func.value.id == "os"
    )


def _is_os_environ_method_call(func: ast.AST) -> bool:
    return (
        isinstance(func, ast.Attribute)
        and func.attr in {"get", "pop"}
        and _is_os_environ_attr(func.value)
    )


def _extract_string_literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value:
        return node.value
    return None


def _extract_call_key_arg(call: ast.Call) -> str | None:
    if call.args:
        return _extract_string_literal(call.args[0])
    for kw in call.keywords:
        if kw.arg == "key":
            return _extract_string_literal(kw.value)
    return None


def _extract_call_env_name(call: ast.Call) -> str | None:
    if _is_os_getenv_call(call.func) or _is_os_environ_method_call(call.func):
        return _extract_call_key_arg(call)
    return None


def _extract_node_env_ref(node: ast.AST) -> tuple[str, int] | None:
    name: str | None = None
    if isinstance(node, ast.Call):
        name = _extract_call_env_name(node)
    if isinstance(node, ast.Subscript) and _is_os_environ_attr(node.value):
        name = _extract_string_literal(node.slice)
    if name is None:
        return None
    return name, int(getattr(node, "lineno", 1))


def _extract_refs_from_tree(tree: ast.AST) -> list[tuple[str, int]]:
    refs: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        ref = _extract_node_env_ref(node)
        if ref is not None:
            refs.add(ref)
    return sorted(refs)


def _parse_python_file(
    root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    try:
        source = (root / posix_path).read_bytes()
        tree = ast.parse(source, filename=posix_path)
    except (OSError, SyntaxError, ValueError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    for name, line_no in _extract_refs_from_tree(tree):
        facts.append(_make_fact("referenced", name, posix_path, line_no))
    return 1


def _process_file_fact(
    root: Path, fact: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> tuple[int, int]:
    posix_path, ext, is_symlink = _extract_file_entry(fact)
    if is_symlink:
        return 0, 0
    if _is_dotenv_path(posix_path):
        ok = _parse_dotenv_file(root, posix_path, facts, unchecked)
        return ok, ok
    if ext == ".py":
        return _parse_python_file(root, posix_path, facts, unchecked), 0
    if ext in NON_PY_CODE_EXTS:
        unchecked.append({"item": posix_path, "reason": f"no_env_provider:{ext}"})
    return 0, 0


def _determine_status(succeeded_files: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if succeeded_files == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(raw.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int) -> None:
    for field in ("unique_referenced_keys", "unique_declared_keys"):
        items = pack[field]
        while items and _pack_byte_size(pack) > max_bytes:
            items.pop()  # type: ignore[union-attr]


def _build_pack(facts: list[dict[str, object]], declared_files_count: int) -> dict[str, object]:
    declared_names: list[str] = []
    referenced_names: list[str] = []
    for fact in facts:
        data = fact["data"]
        if data["kind"] == "declared":  # type: ignore[index]
            declared_names.append(data["name"])  # type: ignore[index]
        else:
            referenced_names.append(data["name"])  # type: ignore[index]
    pack: dict[str, object] = {
        "declared_files_count": declared_files_count,
        "declared_keys_count": len(declared_names),
        "referenced_keys_count": len(referenced_names),
        "unique_declared_keys": sorted(set(declared_names))[:PACK_TOP_K],
        "unique_referenced_keys": sorted(set(referenced_names))[:PACK_TOP_K],
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack


def collect_env_vars(
    repo_root: str | Path, files_envelope: dict[str, object]
) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    file_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    succeeded_files = 0
    declared_files_count = 0
    for file_fact in file_facts:
        ok_delta, decl_delta = _process_file_fact(root, file_fact, facts, unchecked)
        succeeded_files += ok_delta
        declared_files_count += decl_delta
    facts.sort(key=lambda f: (f["data"]["name"], f["data"]["kind"], f["data"]["path"], f["data"]["line"]))  # type: ignore[index]
    unchecked.sort(key=lambda u: (u["item"], u["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(succeeded_files, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(facts, declared_files_count),
        "facts": facts,
    }
