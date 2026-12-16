from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from zhiyimap.types.ci_workflows_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    collect_ci_workflows,
)


def _sha1_12(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _make_files_envelope(
    paths: list[str],
    symlink_entries: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    facts: list[dict[str, object]] = []
    for path in paths:
        facts.append(
            {
                "fact_id": _sha1_12(f"file:{path}"),
                "source_ref": path,
                "data": {
                    "kind": "file",
                    "path": path,
                    "is_symlink": False,
                },
            }
        )
    for entry in symlink_entries or []:
        path = str(entry["path"])
        facts.append(
            {
                "fact_id": _sha1_12(f"file:{path}"),
                "source_ref": path,
                "data": {
                    "kind": "file",
                    "path": path,
                    "is_symlink": bool(entry.get("is_symlink", True)),
                },
            }
        )
    return {
        "type": "files",
        "status": "ok",
        "provider": "fs.walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel_path, content in files.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def _pack_bytes(pack: dict[str, object]) -> int:
    return len(
        json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def test_cw01_empty_files_envelope(tmp_path: Path) -> None:
    files_env = _make_files_envelope([])
    result = collect_ci_workflows(tmp_path, files_env)

    assert set(result.keys()) == {"type", "status", "provider", "unchecked", "pack", "facts"}
    assert result["type"] == "ci_workflows"
    assert result["status"] == "ok"
    assert result["provider"] == "github_actions.structural"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_workflows": 0,
        "total_jobs": 0,
        "workflow_names": [],
        "triggers": [],
        "job_names": [],
    }


def test_cw02_readonly_no_walk_no_mutation(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            ".github/workflows/listed.yml": (
                "name: Listed\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: pytest -q\n"
            ),
            ".github/workflows/unlisted.yml": (
                "name: Unlisted\non: push\njobs:\n  lint:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: ruff check .\n"
            ),
        },
    )
    files_env = _make_files_envelope([".github/workflows/listed.yml"])
    snapshot = copy.deepcopy(files_env)

    result = collect_ci_workflows(tmp_path, files_env)

    assert files_env == snapshot
    assert result["status"] == "ok"
    wf_facts = [f for f in result["facts"] if f["data"]["kind"] == "workflow"]
    assert [f["data"]["path"] for f in wf_facts] == [".github/workflows/listed.yml"]
    assert result["pack"]["total_workflows"] == 1
    assert result["pack"]["total_jobs"] == 1


def test_cw03_github_actions_triggers_jobs_commands(tmp_path: Path) -> None:
    files = {
        ".github/workflows/ci.yml": (
            "name: Main CI\n"
            "on:\n"
            "  push:\n"
            "    branches:\n"
            "      - main\n"
            "  pull_request:\n"
            "    types: [opened]\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - name: Install\n"
            "        run: pip install -e .\n"
            "      - name: Test\n"
            "        run: |\n"
            "          pytest -q\n"
            "          ruff check .\n"
            "  docs:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: mkdocs build\n"
        ),
        ".github/workflows/release.yaml": (
            "name: 'Release'\n"
            "on: [workflow_dispatch, release]\n"
            "jobs:\n"
            "  publish:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: >\n"
            "          python -m build\n"
            "          --wheel\n"
        ),
    }
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "ok"
    assert result["unchecked"] == []

    wf_facts = [f for f in result["facts"] if f["data"]["kind"] == "workflow"]
    job_facts = [f for f in result["facts"] if f["data"]["kind"] == "job"]

    assert [
        {
            "path": f["data"]["path"],
            "name": f["data"]["name"],
            "triggers": f["data"]["triggers"],
            "job_count": f["data"]["job_count"],
        }
        for f in wf_facts
    ] == [
        {
            "path": ".github/workflows/ci.yml",
            "name": "Main CI",
            "triggers": ["pull_request", "push"],
            "job_count": 2,
        },
        {
            "path": ".github/workflows/release.yaml",
            "name": "Release",
            "triggers": ["release", "workflow_dispatch"],
            "job_count": 1,
        },
    ]

    assert [
        {
            "path": f["data"]["path"],
            "job_id": f["data"]["job_id"],
            "commands": f["data"]["commands"],
        }
        for f in job_facts
    ] == [
        {
            "path": ".github/workflows/ci.yml",
            "job_id": "build",
            "commands": ["pip install -e .", "pytest -q\nruff check ."],
        },
        {
            "path": ".github/workflows/ci.yml",
            "job_id": "docs",
            "commands": ["mkdocs build"],
        },
        {
            "path": ".github/workflows/release.yaml",
            "job_id": "publish",
            "commands": ["python -m build --wheel"],
        },
    ]

    for wf in wf_facts:
        assert wf["fact_id"] == _sha1_12(f"workflow:{wf['data']['path']}")
        assert ":" not in wf["fact_id"] and len(wf["fact_id"]) == 12
    for job in job_facts:
        assert job["fact_id"] == _sha1_12(f"job:{job['data']['path']}:{job['data']['job_id']}")
        assert ":" not in job["fact_id"] and len(job["fact_id"]) == 12

    assert result["pack"] == {
        "total_workflows": 2,
        "total_jobs": 3,
        "workflow_names": ["Main CI", "Release"],
        "triggers": ["pull_request", "push", "release", "workflow_dispatch"],
        "job_names": ["build", "docs", "publish"],
    }


def test_cw04_scalar_and_list_block_triggers_default_name(tmp_path: Path) -> None:
    files = {
        ".github/workflows/scalar.yml": (
            "on: push\njobs:\n  check:\n    runs-on: ubuntu-latest\n"
            "    steps:\n      - run: echo ok\n"
        ),
        ".github/workflows/list_on.yml": (
            "name: List Triggers\non:\n  - schedule\n  - workflow_dispatch\n"
            "jobs:\n  cron:\n    runs-on: ubuntu-latest\n    steps:\n      - run: python job.py\n"
        ),
    }
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "ok"
    wf_facts = [f["data"] for f in result["facts"] if f["data"]["kind"] == "workflow"]
    assert wf_facts == [
        {
            "kind": "workflow",
            "path": ".github/workflows/list_on.yml",
            "name": "List Triggers",
            "triggers": ["schedule", "workflow_dispatch"],
            "job_count": 1,
        },
        {
            "kind": "workflow",
            "path": ".github/workflows/scalar.yml",
            "name": ".github/workflows/scalar.yml",
            "triggers": ["push"],
            "job_count": 1,
        },
    ]


def test_cw05_symlinks_and_non_ci_files_skipped(tmp_path: Path) -> None:
    files = {
        "README.md": "# docs\n",
        "config/settings.yml": "name: not-a-workflow\n",
    }
    _write_files(tmp_path, files)
    files_env = _make_files_envelope(
        list(files.keys()),
        symlink_entries=[
            {"path": ".github/workflows/link.yml", "is_symlink": True},
            {"path": ".gitlab-ci.yml", "is_symlink": True},
        ],
    )
    result = collect_ci_workflows(tmp_path, files_env)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    assert result["facts"] == []


def test_cw06_non_github_ci_disclosure_unavailable(tmp_path: Path) -> None:
    files = {
        ".gitlab-ci.yml": "stages:\n  - test\n",
        "Jenkinsfile": "pipeline { agent any }\n",
        ".circleci/config.yml": "version: 2.1\n",
        "azure-pipelines.yml": "trigger:\n- main\n",
    }
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "unavailable"
    assert [
        {"path": f["data"]["path"], "system": f["data"]["system"]} for f in result["facts"]
    ] == [
        {"path": ".circleci/config.yml", "system": "circleci"},
        {"path": ".gitlab-ci.yml", "system": "gitlab_ci"},
        {"path": "Jenkinsfile", "system": "jenkins"},
        {"path": "azure-pipelines.yml", "system": "azure_pipelines"},
    ]
    for f in result["facts"]:
        assert f["data"]["kind"] == "ci_file"
        assert f["fact_id"] == _sha1_12(f"ci_file:{f['data']['path']}")
    assert result["unchecked"] == [
        {"item": ".circleci/config.yml", "reason": "no_ci_parser:circleci"},
        {"item": ".gitlab-ci.yml", "reason": "no_ci_parser:gitlab_ci"},
        {"item": "Jenkinsfile", "reason": "no_ci_parser:jenkins"},
        {"item": "azure-pipelines.yml", "reason": "no_ci_parser:azure_pipelines"},
    ]
    assert result["pack"]["total_workflows"] == 0
    assert result["pack"]["total_jobs"] == 0


def test_cw07_mixed_github_and_non_github_partial(tmp_path: Path) -> None:
    files = {
        ".github/workflows/test.yml": (
            "name: Tests\non: push\njobs:\n  unit:\n    runs-on: ubuntu-latest\n"
            "    steps:\n      - run: pytest\n"
        ),
        ".gitlab-ci.yml": "test:\n  script:\n    - pytest\n",
    }
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "partial"
    assert result["unchecked"] == [
        {"item": ".gitlab-ci.yml", "reason": "no_ci_parser:gitlab_ci"},
    ]
    assert result["pack"]["total_workflows"] == 1
    assert result["pack"]["total_jobs"] == 1


def test_cw08_unreadable_workflow_disclosure(tmp_path: Path) -> None:
    _write_files(tmp_path, {".github/workflows/bad_utf8.yml": b"\xff\xfe\xfa"})
    files_env = _make_files_envelope(
        [".github/workflows/bad_utf8.yml", ".github/workflows/missing.yml"]
    )
    result = collect_ci_workflows(tmp_path, files_env)

    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert [u["item"] for u in result["unchecked"]] == [
        ".github/workflows/bad_utf8.yml",
        ".github/workflows/missing.yml",
    ]
    assert result["pack"]["total_workflows"] == 0
    assert result["pack"]["total_jobs"] == 0

    _write_files(
        tmp_path,
        {
            ".github/workflows/good.yml": (
                "name: Good\non: push\njobs:\n  ok:\n    steps:\n      - run: echo ok\n"
            )
        },
    )
    mixed_env = _make_files_envelope(
        [
            ".github/workflows/bad_utf8.yml",
            ".github/workflows/good.yml",
            ".github/workflows/missing.yml",
        ]
    )
    mixed_result = collect_ci_workflows(tmp_path, mixed_env)
    assert mixed_result["status"] == "partial"
    assert mixed_result["pack"]["total_workflows"] == 1


def test_cw09_pack_top_k_cap_and_exact_totals(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    for i in range(12):
        files[f".github/workflows/wf_{i:02d}.yml"] = (
            f"name: Workflow {i:02d}\n"
            f"on: trigger_{i:02d}\n"
            f"jobs:\n"
            f"  job_{i:02d}:\n"
            f"    steps:\n"
            f"      - run: echo {i}\n"
        )
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["total_workflows"] == 12
    assert pack["total_jobs"] == 12
    assert len(pack["workflow_names"]) == PACK_TOP_K
    assert len(pack["triggers"]) == PACK_TOP_K
    assert len(pack["job_names"]) == PACK_TOP_K
    assert pack["workflow_names"] == sorted(pack["workflow_names"])
    assert pack["triggers"] == sorted(pack["triggers"])
    assert pack["job_names"] == sorted(pack["job_names"])
    assert _pack_bytes(pack) <= PACK_MAX_BYTES


def test_cw10_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    for i in range(10):
        wf_name = f"wf_{i:02d}_" + ("w" * 240)
        trig = f"trig_{i:02d}_" + ("t" * 240)
        job = f"job_{i:02d}_" + ("j" * 240)
        files[f".github/workflows/long_{i:02d}.yml"] = (
            f"name: {wf_name}\n"
            f"on: {trig}\n"
            f"jobs:\n"
            f"  {job}:\n"
            f"    steps:\n"
            f"      - run: echo {i}\n"
        )
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "ok"
    pack = result["pack"]
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert pack["total_workflows"] == 10
    assert pack["total_jobs"] == 10
    assert len(pack["job_names"]) == 0
    assert len(pack["triggers"]) < 10
    assert len(pack["workflow_names"]) == 10


def test_cw11_invalid_repo_root_raises(tmp_path: Path) -> None:
    valid_env = _make_files_envelope([])
    with pytest.raises(ValueError):
        collect_ci_workflows("/nonexistent/path/for/zhiyimap_cw_11", valid_env)
    with pytest.raises(ValueError):
        collect_ci_workflows("   ", valid_env)
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        collect_ci_workflows(file_path, valid_env)


def test_cw12_invalid_files_envelope_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_ci_workflows(tmp_path, {"type": "symbols", "facts": []})
    with pytest.raises(ValueError):
        collect_ci_workflows(tmp_path, "not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        collect_ci_workflows(tmp_path, {"type": "files", "facts": "not-a-list"})
    with pytest.raises(ValueError):
        collect_ci_workflows(tmp_path, {"type": "files", "facts": [{"data": {"path": ""}}]})


def test_co_auditor_advisories_edge_cases(tmp_path: Path) -> None:
    files = {
        ".github/workflows/quoted_hash.yml": (
            'name: "CI #1 Build" # trailing comment\n'
            "'on':\n"
            "  push:\n"
            "jobs:\n"
            "  step_block:\n"
            "    steps:\n"
            "      - run: |\n"
            "        echo first\n"
            "\n"
            "        echo second\n"
            "      - run: >-\n"
            "        part one\n"
            "        part two\n"
        ),
        ".github/workflows/empty_sections.yml": (
            "name: 'Alpha #2'\n"
            "on:\n"
            "jobs:\n"
        ),
    }
    _write_files(tmp_path, files)
    result = collect_ci_workflows(tmp_path, _make_files_envelope(list(files.keys())))

    assert result["status"] == "ok"
    wf_by_path = {
        f["data"]["path"]: f["data"]
        for f in result["facts"]
        if f["data"]["kind"] == "workflow"
    }
    job_by_key = {
        (f["data"]["path"], f["data"]["job_id"]): f["data"]
        for f in result["facts"]
        if f["data"]["kind"] == "job"
    }
    assert wf_by_path[".github/workflows/quoted_hash.yml"]["name"] == "CI #1 Build"
    assert wf_by_path[".github/workflows/quoted_hash.yml"]["triggers"] == ["push"]
    assert job_by_key[(".github/workflows/quoted_hash.yml", "step_block")]["commands"] == [
        "echo first\necho second",
        "part one part two",
    ]
    assert wf_by_path[".github/workflows/empty_sections.yml"]["name"] == "Alpha #2"
    assert wf_by_path[".github/workflows/empty_sections.yml"]["triggers"] == []
    assert wf_by_path[".github/workflows/empty_sections.yml"]["job_count"] == 0
