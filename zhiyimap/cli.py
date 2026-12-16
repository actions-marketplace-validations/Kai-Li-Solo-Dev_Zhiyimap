"""Thin Layer 3 I/O shell for Zhiyimap v3 (full-scan preset + optional partial/intake)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from zhiyimap.core.catalog_collect_core import assemble_catalog
from zhiyimap.core.catalog_query_core import find_importers, list_packs, query_facts
from zhiyimap.core.citation_verify_core import verify_citations
from zhiyimap.core.intake_receiver_core import materialize_type_envelope, receive_and_route
from zhiyimap.types.build_config_type import collect_build_config
from zhiyimap.types.ci_workflows_type import collect_ci_workflows
from zhiyimap.types.complexity_type import collect_complexity
from zhiyimap.types.env_vars_type import collect_env_vars
from zhiyimap.types.files_type import collect_files
from zhiyimap.types.git_history_type import collect_git_history
from zhiyimap.types.git_status_type import collect_git_status
from zhiyimap.types.imports_type import collect_imports
from zhiyimap.types.specs_type import collect_specs
from zhiyimap.types.symbols_type import collect_symbols
from zhiyimap.types.tests_type import collect_tests

CollectorFn = Callable[[Path, dict[str, dict[str, object]], int], dict[str, object]]

TYPE_REGISTRY: tuple[tuple[str, CollectorFn], ...] = (
    ("files", lambda root, ctx, mc: collect_files(root)),
    ("symbols", lambda root, ctx, mc: collect_symbols(root, ctx["files"])),
    ("imports", lambda root, ctx, mc: collect_imports(root, ctx["files"])),
    ("complexity", lambda root, ctx, mc: collect_complexity(root, ctx["files"])),
    ("tests", lambda root, ctx, mc: collect_tests(ctx["files"], ctx["symbols"])),
    ("git_history", lambda root, ctx, mc: collect_git_history(root, max_commits=mc)),
    ("git_status", lambda root, ctx, mc: collect_git_status(root)),
    ("env_vars", lambda root, ctx, mc: collect_env_vars(root, ctx["files"])),
    ("build_config", lambda root, ctx, mc: collect_build_config(root, ctx["files"])),
    ("ci_workflows", lambda root, ctx, mc: collect_ci_workflows(root, ctx["files"])),
    ("specs", lambda root, ctx, mc: collect_specs(root, ctx["files"])),
)

REGISTERED_TYPES: tuple[str, ...] = tuple(name for name, _ in TYPE_REGISTRY)
AUTO_INTAKE_CANDIDATES: tuple[str, ...] = ("compile_commands.json", "build/compile_commands.json")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump_json(payload: object) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _load_json_file(path_str: str) -> dict[str, object]:
    raw = Path(path_str).read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path_str}")
    return data


def _parse_intake_text(raw: str) -> object:
    stripped = raw.strip()
    if not stripped:
        raise ValueError("Intake input is empty.")
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict) and parsed.get("_type") == "tag":
            return [parsed]
        return parsed
    except json.JSONDecodeError:
        lines = [line.strip() for line in stripped.splitlines() if line.strip()]
        return [json.loads(line) for line in lines]


def _write_catalog_output(catalog: dict[str, object], output: str) -> int:
    if output == "-":
        print(_dump_json(catalog))
        return 0
    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_dump_json(catalog), encoding="utf-8")
    summary = {"status": "ok", "output": str(out_path), "types": len(REGISTERED_TYPES)}
    print(_dump_json(summary))
    return 0


def _skipped_envelope(type_name: str) -> dict[str, object]:
    return {
        "type": type_name,
        "status": "unavailable",
        "provider": "skipped",
        "unchecked": [{"item": type_name, "reason": "skipped_by_user"}],
        "pack": {"total_facts": 0, "skipped": True},
        "facts": [],
    }


def _resolve_selected_types(only: list[str] | None) -> set[str]:
    if not only:
        return set(REGISTERED_TYPES)
    unknown = [t for t in only if t not in REGISTERED_TYPES]
    if unknown:
        raise ValueError(f"Unknown type(s) in --only: {', '.join(unknown)}")
    return set(only)


def _needs_upstream(selected: set[str]) -> set[str]:
    required = set(selected)
    if required - {"files", "git_history", "git_status"}:
        required.add("files")
    if "tests" in required:
        required.add("symbols")
    return required


def _collect_all_types(
    repo_root: Path, max_commits: int, only: list[str] | None = None
) -> list[dict[str, object]]:
    selected = _resolve_selected_types(only)
    needed = _needs_upstream(selected)
    ctx: dict[str, dict[str, object]] = {}
    envelopes: list[dict[str, object]] = []
    for type_name, collector in TYPE_REGISTRY:
        env = collector(repo_root, ctx, max_commits) if type_name in needed else _skipped_envelope(type_name)
        ctx[type_name] = env
        envelopes.append(env if type_name in selected else _skipped_envelope(type_name))
    return envelopes


def _dedup_intake_facts(
    base_facts: list[dict[str, object]], extra_facts: list[dict[str, object]]
) -> tuple[list[dict[str, object]], set[str]]:
    base_refs = {str(f.get("source_ref", "")) for f in base_facts if f.get("source_ref")}
    kept = [f for f in extra_facts if str(f.get("source_ref", "")) not in base_refs]
    resolved_refs = {str(f.get("source_ref", "")) for f in kept if f.get("source_ref")}
    return kept, resolved_refs


def _merge_single_envelope(base: dict[str, object], extra: dict[str, object]) -> dict[str, object]:
    if not extra["facts"] and not extra["unchecked"]:
        return base
    if base["provider"] == "skipped":
        return extra
    kept_facts, resolved_refs = _dedup_intake_facts(list(base["facts"]), list(extra["facts"]))
    kept_unchecked = [u for u in base["unchecked"] if str(u.get("item", "")) not in resolved_refs]
    providers = [str(base["provider"])]
    if str(extra["provider"]) not in providers:
        providers.append(str(extra["provider"]))
    bucket = {
        "type": base["type"],
        "provider": "+".join(providers),
        "records": list(base["facts"]) + kept_facts,
        "unchecked": kept_unchecked + list(extra["unchecked"]),
    }
    return materialize_type_envelope(bucket)


def _refresh_tests_envelope(envelopes: list[dict[str, object]]) -> list[dict[str, object]]:
    by_type = {str(e["type"]): e for e in envelopes}
    tests_env = by_type.get("tests")
    if not tests_env or tests_env.get("provider") == "skipped":
        return envelopes
    derived = collect_tests(by_type["files"], by_type["symbols"])
    refreshed = _merge_single_envelope(derived, tests_env)
    return [refreshed if e["type"] == "tests" else e for e in envelopes]


def _merge_intake_payloads(
    envelopes: list[dict[str, object]], payloads: list[object]
) -> list[dict[str, object]]:
    merged = list(envelopes)
    for payload in payloads:
        routed = receive_and_route(payload, registered_types=REGISTERED_TYPES)
        merged = [_merge_single_envelope(b, e) for b, e in zip(merged, routed)]
    return _refresh_tests_envelope(merged)


def _discover_intake_payloads(repo_root: Path, extra_paths: list[str]) -> list[object]:
    paths: list[Path] = []
    for rel in AUTO_INTAKE_CANDIDATES:
        candidate = repo_root / rel
        if candidate.is_file():
            paths.append(candidate)
    paths.extend(Path(p) for p in extra_paths)
    return [_parse_intake_text(p.read_text(encoding="utf-8")) for p in paths]


def _cmd_scan(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo).resolve()
    envelopes = _collect_all_types(repo_root, args.max_commits, only=args.only)
    payloads = _discover_intake_payloads(repo_root, args.intake or [])
    if payloads:
        envelopes = _merge_intake_payloads(envelopes, payloads)
    catalog = assemble_catalog(
        envelopes,
        registered_types=REGISTERED_TYPES,
        repo_name=repo_root.name,
        generated_at=_utc_now_iso(),
    )
    return _write_catalog_output(catalog, args.output)


def _cmd_ingest(args: argparse.Namespace) -> int:
    raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
    payload = _parse_intake_text(raw)
    envelopes = receive_and_route(payload, registered_types=REGISTERED_TYPES)
    repo_name = args.repo_name or ("stdin" if args.input == "-" else Path(args.input).stem)
    catalog = assemble_catalog(
        envelopes,
        registered_types=REGISTERED_TYPES,
        repo_name=repo_name,
        generated_at=_utc_now_iso(),
    )
    return _write_catalog_output(catalog, args.output)


def _cmd_packs(args: argparse.Namespace) -> int:
    catalog = _load_json_file(args.catalog)
    print(_dump_json(list_packs(catalog)))
    return 0


def _cmd_get(args: argparse.Namespace) -> int:
    catalog = _load_json_file(args.catalog)
    result = query_facts(
        catalog,
        args.types,
        path_prefix=args.path_prefix,
        query=args.query,
        limit=args.limit,
    )
    print(_dump_json(result))
    return 0


def _cmd_importers(args: argparse.Namespace) -> int:
    catalog = _load_json_file(args.catalog)
    print(_dump_json(find_importers(catalog, args.target, limit=args.limit)))
    return 0


def _cmd_verify_report(args: argparse.Namespace) -> int:
    catalog = _load_json_file(args.catalog)
    text = Path(args.report).read_text(encoding="utf-8")
    result = verify_citations(catalog, text, min_citations=args.min_citations)
    print(_dump_json(result))
    return 0 if result["ok"] else 1


def _add_query_subparser(sub: argparse._SubParsersAction, name: str) -> None:
    p = sub.add_parser(name, help="Drill up into specific registered Type facts.")
    p.add_argument("catalog", help="Path to catalog JSON file.")
    p.add_argument("types", nargs="+", help="One or more registered Type IDs.")
    p.add_argument("--path-prefix", default=None, help="Filter facts by POSIX path prefix.")
    p.add_argument("--query", default=None, help="Case-insensitive substring filter.")
    p.add_argument("--limit", type=int, default=50, help="Max facts returned (default: 50).")
    p.set_defaults(handler=_cmd_get)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zhiyimap", description="Zhiyimap v3 repository fact collector.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan", help="Full repository scan (preset) into a unified v3.0 catalog.")
    p_scan.add_argument("repo", nargs="?", default=".", help="Repository root directory.")
    p_scan.add_argument("-o", "--output", default="-", help="Output catalog path or '-' for stdout.")
    p_scan.add_argument("--max-commits", type=int, default=200, help="Max git commits to observe.")
    p_scan.add_argument("--intake", action="append", default=[], help="Extra upstream JSON/JSONL file(s) to merge.")
    p_scan.add_argument("--only", nargs="+", default=None, help="Optional partial scan: run only named Type(s).")
    p_scan.set_defaults(handler=_cmd_scan)
    p_ing = sub.add_parser("ingest", help="Optional standalone intake of raw upstream JSON/JSONL.")
    p_ing.add_argument("input", help="Path to JSON/JSONL intake file or '-' for stdin.")
    p_ing.add_argument("-o", "--output", default="-", help="Output catalog path or '-' for stdout.")
    p_ing.add_argument("--repo-name", default=None, help="Optional repo_name metadata label.")
    p_ing.set_defaults(handler=_cmd_ingest)
    p_packs = sub.add_parser("packs", help="List wide-zone packs for all registered Types.")
    p_packs.add_argument("catalog", help="Path to catalog JSON file.")
    p_packs.set_defaults(handler=_cmd_packs)
    _add_query_subparser(sub, "get")
    _add_query_subparser(sub, "search")
    p_imp = sub.add_parser("importers", help="Reverse-lookup importers of a target module.")
    p_imp.add_argument("catalog", help="Path to catalog JSON file.")
    p_imp.add_argument("target", help="Module name to search in imports facts.")
    p_imp.add_argument("--limit", type=int, default=50, help="Max importers returned.")
    p_imp.set_defaults(handler=_cmd_importers)
    p_ver = sub.add_parser("verify-report", help="Verify [type:fact_id] citations in a text file.")
    p_ver.add_argument("catalog", help="Path to catalog JSON file.")
    p_ver.add_argument("report", help="Path to Markdown or plain-text file.")
    p_ver.add_argument("--min-citations", type=int, default=0, help="Minimum unique valid citations.")
    p_ver.set_defaults(handler=_cmd_verify_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
