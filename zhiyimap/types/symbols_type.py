from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

TYPE_ID: str = "symbols"
PROVIDER: str = "python.ast"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
NON_PYTHON_CODE_EXTS: frozenset[str] = frozenset({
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
    raw = str(repo_root).strip()
    if not raw:
        raise ValueError("repo_root must be non-empty")
    root = Path(raw)
    if not root.is_dir():
        raise ValueError(f"repo_root must be an existing directory: {repo_root}")
    return root.resolve()


def _validate_files_envelope(files_envelope: dict[str, object]) -> list[object]:
    if not isinstance(files_envelope, dict):
        raise ValueError("files_envelope must be a dict")
    if files_envelope.get("type") != "files":
        raise ValueError("files_envelope type must be 'files'")
    facts = files_envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError("files_envelope facts must be a list")
    return facts


def _extract_file_meta(entry: object) -> tuple[str, str, bool]:
    if not isinstance(entry, dict):
        raise ValueError("file fact entry must be a dict")
    data = entry.get("data")
    if not isinstance(data, dict):
        raise ValueError("file fact data must be a dict")
    posix_path = data.get("path")
    if (isinstance(posix_path, str), bool(posix_path)) != (True, True):
        raise ValueError("file fact path must be a non-empty str")
    raw_ext = data.get("ext", Path(posix_path).suffix)
    lowercase_ext = str(raw_ext).lower()
    return posix_path, lowercase_ext, bool(data.get("is_symlink", False))


def _compute_fact_id(posix_path: str, qualname: str, line: int) -> str:
    payload = f"{posix_path}:{qualname}:{line}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def _extract_arg_names(arguments: ast.arguments) -> list[str]:
    names = [arg.arg for arg in arguments.posonlyargs]
    names.extend(arg.arg for arg in arguments.args)
    if arguments.vararg is not None:
        names.append(arguments.vararg.arg)
    names.extend(arg.arg for arg in arguments.kwonlyargs)
    if arguments.kwarg is not None:
        names.append(arguments.kwarg.arg)
    return names


def _make_symbol_fact(
    posix_path: str, name: str, qualname: str, kind: str, line: int, args: list[str]
) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(posix_path, qualname, line),
        "source_ref": posix_path,
        "data": {
            "path": posix_path,
            "name": name,
            "qualname": qualname,
            "kind": kind,
            "line": line,
            "args": args,
        },
    }


def _extract_class_symbols(posix_path: str, cls_node: ast.ClassDef) -> list[dict[str, object]]:
    facts = [_make_symbol_fact(posix_path, cls_node.name, cls_node.name, "class", cls_node.lineno, [])]
    for child in cls_node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = "async_method" if isinstance(child, ast.AsyncFunctionDef) else "method"
            qualname = f"{cls_node.name}.{child.name}"
            args = _extract_arg_names(child.args)
            facts.append(_make_symbol_fact(posix_path, child.name, qualname, kind, child.lineno, args))
    return facts


def _extract_module_symbols(posix_path: str, tree: ast.Module) -> list[dict[str, object]]:
    facts: list[dict[str, object]] = []
    func_kinds = {ast.FunctionDef: "function", ast.AsyncFunctionDef: "async_function"}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            facts.extend(_extract_class_symbols(posix_path, node))
        if type(node) in func_kinds:
            kind = func_kinds[type(node)]
            args = _extract_arg_names(node.args)
            facts.append(_make_symbol_fact(posix_path, node.name, node.name, kind, node.lineno, args))
    return facts


def _parse_python_file(
    root: Path, posix_path: str
) -> tuple[list[dict[str, object]], dict[str, str] | None]:
    try:
        source = (root / posix_path).read_bytes()
        tree = ast.parse(source, filename=posix_path)
    except (OSError, SyntaxError, ValueError) as exc:
        return [], {"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"}
    return _extract_module_symbols(posix_path, tree), None


def _process_file_entry(
    root: Path, entry: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    posix_path, ext, is_symlink = _extract_file_meta(entry)
    if is_symlink:
        return 0
    if ext == ".py":
        file_facts, error_entry = _parse_python_file(root, posix_path)
        if error_entry is not None:
            unchecked.append(error_entry)
            return 0
        facts.extend(file_facts)
        return 1
    if ext in NON_PYTHON_CODE_EXTS:
        unchecked.append({"item": posix_path, "reason": f"no_language_provider:{ext}"})
    return 0


def _resolve_status(facts_count: int, unchecked_count: int, parsed_files: int) -> str:
    if unchecked_count == 0:
        return "ok"
    if facts_count == 0 and parsed_files == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> None:
    top_files: list[list[object]] = pack["top_files"]  # type: ignore[assignment]
    while top_files and _pack_byte_size(pack) > max_bytes:
        top_files.pop()


def _build_pack(facts: list[dict[str, object]], parsed_files: int) -> dict[str, object]:
    kind_counts = {"class": 0, "function": 0, "async_function": 0, "method": 0, "async_method": 0}
    file_counts: dict[str, int] = {}
    for fact in facts:
        data: dict[str, object] = fact["data"]  # type: ignore[assignment]
        path = str(data["path"])
        kind = str(data["kind"])
        file_counts[path] = file_counts.get(path, 0) + 1
        if kind in kind_counts:
            kind_counts[kind] += 1
    sorted_files = sorted(file_counts.items(), key=lambda item: (-item[1], item[0]))
    top_files = [[path, count] for path, count in sorted_files[:PACK_TOP_K]]
    pack: dict[str, object] = {
        "total_symbols": len(facts),
        "parsed_files": parsed_files,
        "classes_count": kind_counts["class"],
        "functions_count": kind_counts["function"] + kind_counts["async_function"],
        "methods_count": kind_counts["method"] + kind_counts["async_method"],
        "top_files": top_files,
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack


def collect_symbols(
    repo_root: str | Path, files_envelope: dict[str, object]
) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    file_entries = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    parsed_files = 0
    for entry in file_entries:
        parsed_files += _process_file_entry(root, entry, facts, unchecked)
    facts.sort(key=lambda f: (f["data"]["path"], f["data"]["line"], f["data"]["qualname"]))  # type: ignore[index]
    unchecked.sort(key=lambda u: (u["item"], u["reason"]))
    status = _resolve_status(len(facts), len(unchecked), parsed_files)
    pack = _build_pack(facts, parsed_files)
    return {
        "type": TYPE_ID,
        "status": status,
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": pack,
        "facts": facts,
    }
