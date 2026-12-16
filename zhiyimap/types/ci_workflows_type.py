from __future__ import annotations

import hashlib
import json
from pathlib import Path

TYPE_ID: str = "ci_workflows"
PROVIDER: str = "github_actions.structural"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
NON_GITHUB_CI_FILES: dict[str, str] = {
    ".gitlab-ci.yml": "gitlab_ci",
    "Jenkinsfile": "jenkins",
    ".circleci/config.yml": "circleci",
    "azure-pipelines.yml": "azure_pipelines",
}


def collect_ci_workflows(
    repo_root: str | Path, files_envelope: dict[str, object]
) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    file_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    parsed_workflows = 0
    for entry in file_facts:
        parsed_workflows += _process_file_fact(root, entry, facts, unchecked)
    facts.sort(key=_fact_sort_key)
    unchecked.sort(key=lambda item: (item["item"], item["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(parsed_workflows, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(facts),
        "facts": facts,
    }


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be str or Path")
    raw = str(repo_root).strip()
    if not raw:
        raise ValueError("repo_root must be non-empty")
    resolved = Path(raw).resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError(f"repo_root must be an existing directory: {repo_root}")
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


def _extract_file_entry(entry: object) -> tuple[str, bool]:
    if not isinstance(entry, dict):
        raise ValueError("files fact entry must be a dict")
    data = entry.get("data")
    if not isinstance(data, dict):
        raise ValueError("files fact entry data must be a dict")
    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("files fact entry path must be a non-empty str")
    return path, data.get("is_symlink") is True


def _compute_fact_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _is_github_workflow(path: str) -> bool:
    lower = path.lower()
    return path.startswith(".github/workflows/") and lower.endswith((".yml", ".yaml"))


def _line_indent(raw: str) -> int:
    return len(raw) - len(raw.lstrip(" "))


def _is_ignorable_line(raw: str) -> bool:
    stripped = raw.strip()
    return not stripped or stripped.startswith("#")


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _clean_scalar(value: str) -> str:
    text = value.strip()
    if text.startswith(("'", '"')):
        end = text.find(text[0], 1)
        return text[1:end] if end > 0 else text
    return _strip_quotes(text.split(" #", 1)[0])


def _split_key_value(stripped: str) -> tuple[str, str] | None:
    if ":" not in stripped:
        return None
    key, rest = stripped.split(":", 1)
    return _strip_quotes(key), rest.strip()


def _split_inline_list(inner: str) -> list[str]:
    items: list[str] = []
    for part in inner.split(","):
        cleaned = _strip_quotes(part)
        if cleaned:
            items.append(cleaned)
    return items


def _parse_inline_triggers(rest: str) -> list[str]:
    cleaned = _clean_scalar(rest)
    if not cleaned:
        return []
    if cleaned.startswith("[") and cleaned.endswith("]"):
        return _split_inline_list(cleaned[1:-1])
    return [cleaned]


def _extract_trigger_line(stripped: str) -> str | None:
    if stripped.startswith("- "):
        return _clean_scalar(stripped[2:])
    pair = _split_key_value(stripped)
    if pair is None:
        return None
    return pair[0]


def _slice_indented_section(lines: list[str], start: int) -> tuple[list[str], int]:
    idx = start
    while idx < len(lines):
        raw = lines[idx]
        if not _is_ignorable_line(raw) and _line_indent(raw) == 0:
            break
        idx += 1
    return lines[start:idx], idx


def _first_content_indent(section: list[str]) -> int | None:
    for raw in section:
        if not _is_ignorable_line(raw):
            return _line_indent(raw)
    return None


def _parse_block_triggers(section: list[str]) -> list[str]:
    child_indent = _first_content_indent(section)
    triggers: list[str] = []
    for raw in section:
        if _is_ignorable_line(raw) or _line_indent(raw) != child_indent:
            continue
        triggers.extend(filter(None, (_extract_trigger_line(raw.strip()),)))
    return triggers


def _match_job_header(raw: str, job_indent: int | None) -> str | None:
    if _is_ignorable_line(raw) or _line_indent(raw) != job_indent:
        return None
    pair = _split_key_value(raw.strip())
    if pair is None:
        return None
    return pair[0]


def _split_jobs_section(section: list[str]) -> list[tuple[str, list[str]]]:
    job_indent = _first_content_indent(section)
    blocks: list[tuple[str, list[str]]] = []
    for raw in section:
        job_id = _match_job_header(raw, job_indent)
        if job_id:
            blocks.append((job_id, []))
            continue
        if blocks:
            blocks[-1][1].append(raw)
    return blocks


def _match_run_line(raw: str) -> str | None:
    stripped = raw.strip()
    if stripped.startswith("- "):
        stripped = stripped[2:].strip()
    if not stripped.startswith("run:"):
        return None
    return stripped[4:].strip()


def _read_block_scalar(lines: list[str], start: int, base_indent: int, indicator: str) -> tuple[str, int]:
    collected: list[str] = []
    idx = start
    while idx < len(lines):
        raw = lines[idx]
        if raw.strip() and _line_indent(raw) <= base_indent:
            break
        collected.extend(filter(None, (raw.strip(),)))
        idx += 1
    sep = "\n" if indicator.startswith("|") else " "
    return sep.join(collected), idx


def _extract_job_commands(job_lines: list[str]) -> list[str]:
    commands: list[str] = []
    idx = 0
    while idx < len(job_lines):
        rhs = _match_run_line(job_lines[idx])
        if rhs is None:
            idx += 1
            continue
        if rhs.split(" #", 1)[0].strip() in ("|", "|-", "|+", ">", ">-", ">+"):
            cmd, idx = _read_block_scalar(job_lines, idx + 1, _line_indent(job_lines[idx]), rhs)
        else:
            cmd, idx = _strip_quotes(rhs), idx + 1
        commands.extend(filter(None, (cmd,)))
    return commands


def _parse_on_section(lines: list[str], idx: int, rest: str) -> tuple[list[str], int]:
    if rest:
        return _parse_inline_triggers(rest), idx + 1
    section, next_idx = _slice_indented_section(lines, idx + 1)
    return _parse_block_triggers(section), next_idx


def _parse_jobs_section(lines: list[str], idx: int) -> tuple[list[tuple[str, list[str]]], int]:
    section, next_idx = _slice_indented_section(lines, idx + 1)
    jobs = [(job_id, _extract_job_commands(job_lines)) for job_id, job_lines in _split_jobs_section(section)]
    return jobs, next_idx


def _dispatch_top_level(key: str, rest: str, lines: list[str], idx: int, state: dict[str, object]) -> int:
    if key == "name":
        state["name"] = _clean_scalar(rest)
        return idx + 1
    if key == "on":
        triggers, next_idx = _parse_on_section(lines, idx, rest)
        state["triggers"] = triggers
        return next_idx
    if key == "jobs":
        jobs, next_idx = _parse_jobs_section(lines, idx)
        state["jobs"] = jobs
        return next_idx
    return idx + 1


def _consume_top_level(lines: list[str], idx: int, state: dict[str, object]) -> int:
    raw = lines[idx]
    if _is_ignorable_line(raw) or _line_indent(raw) != 0:
        return idx + 1
    pair = _split_key_value(raw.strip())
    if pair is None:
        return idx + 1
    return _dispatch_top_level(pair[0], pair[1], lines, idx, state)


def _parse_workflow_text(text: str, default_name: str) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    lines = text.splitlines()
    state: dict[str, object] = {"name": "", "triggers": [], "jobs": []}
    idx = 0
    while idx < len(lines):
        idx = _consume_top_level(lines, idx, state)
    wf_name = str(state["name"]) or default_name
    return wf_name, sorted(set(state["triggers"])), list(state["jobs"])  # type: ignore[arg-type]


def _make_workflow_fact(path: str, name: str, triggers: list[str], job_count: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"workflow:{path}"),
        "source_ref": path,
        "data": {
            "kind": "workflow",
            "path": path,
            "name": name,
            "triggers": triggers,
            "job_count": job_count,
        },
    }


def _make_job_fact(path: str, job_id: str, commands: list[str]) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"job:{path}:{job_id}"),
        "source_ref": path,
        "data": {
            "kind": "job",
            "path": path,
            "job_id": job_id,
            "commands": commands,
        },
    }


def _make_ci_file_fact(path: str, system: str) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"ci_file:{path}"),
        "source_ref": path,
        "data": {
            "kind": "ci_file",
            "path": path,
            "system": system,
        },
    }


def _fact_sort_key(fact: dict[str, object]) -> tuple[str, str, str]:
    data = fact["data"]
    assert isinstance(data, dict)
    label = data.get("job_id", data.get("name", data.get("system", "")))
    return str(data["path"]), str(data["kind"]), str(label)


def _parse_github_workflow(
    root: Path, path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    try:
        text = (root / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        unchecked.append({"item": path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    wf_name, triggers, jobs = _parse_workflow_text(text, path)
    facts.append(_make_workflow_fact(path, wf_name, triggers, len(jobs)))
    for job_id, commands in jobs:
        facts.append(_make_job_fact(path, job_id, commands))
    return 1


def _process_file_fact(
    root: Path, entry: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    path, is_symlink = _extract_file_entry(entry)
    if is_symlink:
        return 0
    if _is_github_workflow(path):
        return _parse_github_workflow(root, path, facts, unchecked)
    system = NON_GITHUB_CI_FILES.get(path)
    if system is not None:
        facts.append(_make_ci_file_fact(path, system))
        unchecked.append({"item": path, "reason": f"no_ci_parser:{system}"})
    return 0


def _determine_status(parsed_workflows: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if parsed_workflows == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(encoded.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> None:
    for field in ("job_names", "triggers", "workflow_names"):
        items = pack[field]
        assert isinstance(items, list)
        while items and _pack_byte_size(pack) > max_bytes:
            items.pop()


def _build_pack(facts: list[dict[str, object]]) -> dict[str, object]:
    workflow_names: list[str] = []
    triggers: set[str] = set()
    job_ids: list[str] = []
    for fact in facts:
        data = fact["data"]
        assert isinstance(data, dict)
        if data["kind"] == "workflow":
            workflow_names.append(str(data["name"]))
            triggers.update(data["triggers"])  # type: ignore[arg-type]
        if data["kind"] == "job":
            job_ids.append(str(data["job_id"]))
    pack: dict[str, object] = {
        "total_workflows": len(workflow_names),
        "total_jobs": len(job_ids),
        "workflow_names": sorted(workflow_names)[:PACK_TOP_K],
        "triggers": sorted(triggers)[:PACK_TOP_K],
        "job_names": sorted(set(job_ids))[:PACK_TOP_K],
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack
