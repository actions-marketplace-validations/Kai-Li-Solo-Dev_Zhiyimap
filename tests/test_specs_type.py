from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re

import pytest

from zhiyimap.types.specs_type import (
    PACK_MAX_BYTES,
    PACK_TOP_K,
    PROVIDER,
    TYPE_ID,
    collect_specs,
)

HEX12_RE = re.compile(r"^[0-9a-f]{12}$")


def _make_files_envelope(
    paths: list[str],
    extra_entries: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    facts: list[dict[str, object]] = [
        {
            "fact_id": hashlib.sha1(path.encode("utf-8")).hexdigest()[:12],
            "source_ref": path,
            "data": {"path": path, "is_symlink": False},
        }
        for path in paths
    ]
    if extra_entries:
        for entry in extra_entries:
            path = str(entry["path"])
            facts.append(
                {
                    "fact_id": hashlib.sha1(path.encode("utf-8")).hexdigest()[:12],
                    "source_ref": path,
                    "data": dict(entry),
                }
            )
    return {
        "type": "files",
        "status": "ok",
        "provider": "fs_walk",
        "unchecked": [],
        "pack": {},
        "facts": facts,
    }


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel_path, content in files.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _pack_bytes(pack: dict[str, object]) -> int:
    return len(
        json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def _assert_canonical_properties(envelope: dict[str, object]) -> None:
    pack = envelope["pack"]
    assert isinstance(pack, dict)
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert len(pack["top_spec_files"]) <= PACK_TOP_K
    assert len(pack["sample_spec_ids"]) <= PACK_TOP_K

    facts = envelope["facts"]
    assert isinstance(facts, list)
    sort_keys = []
    for fact in facts:
        fid = fact["fact_id"]
        assert isinstance(fid, str)
        assert ":" not in fid
        assert HEX12_RE.match(fid)
        data = fact["data"]
        if data["kind"] == "spec_file":
            expected = hashlib.sha1(f"file:{data['path']}".encode("utf-8")).hexdigest()[:12]
        else:
            expected = hashlib.sha1(
                f"id:{data['path']}:{data['spec_id']}".encode("utf-8")
            ).hexdigest()[:12]
        assert fid == expected
        sort_keys.append(
            (data["path"], data["kind"], int(data.get("line", 0)), str(data.get("spec_id", "")))
        )
    assert sort_keys == sorted(sort_keys)


def test_sp_01_empty_files_envelope(tmp_path: Path) -> None:
    env = _make_files_envelope([])
    snapshot = copy.deepcopy(env)

    result = collect_specs(tmp_path, env)

    assert list(result.keys()) == ["type", "status", "provider", "unchecked", "pack", "facts"]
    assert result["type"] == TYPE_ID == "specs"
    assert result["status"] == "ok"
    assert result["provider"] == PROVIDER == "structured_spec_reader"
    assert result["unchecked"] == []
    assert result["facts"] == []
    assert result["pack"] == {
        "total_spec_files": 0,
        "total_spec_ids": 0,
        "top_spec_files": [],
        "sample_spec_ids": [],
    }
    assert env == snapshot
    _assert_canonical_properties(result)


def test_sp_02_readonly_no_walk_no_mutation(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            "structure_map.md": "# Map\nSPEC-MAP-01\n",
            "specs/unlisted.md": "# Unlisted\nSPEC-UNL-99\n",
        },
    )
    env = _make_files_envelope(["structure_map.md"])
    snapshot = copy.deepcopy(env)

    result = collect_specs(str(tmp_path), env)

    assert env == snapshot
    assert result["status"] == "ok"
    spec_files = [f["data"]["path"] for f in result["facts"] if f["data"]["kind"] == "spec_file"]
    spec_ids = [f["data"]["spec_id"] for f in result["facts"] if f["data"]["kind"] == "spec_id"]
    assert spec_files == ["structure_map.md"]
    assert spec_ids == ["SPEC-MAP-01"]
    assert result["pack"]["total_spec_files"] == 1
    assert result["pack"]["total_spec_ids"] == 1
    _assert_canonical_properties(result)


def test_sp_03_structured_markdown_spec_extraction(tmp_path: Path) -> None:
    files = {
        "structure_map.md": "# Architecture\nSee ADR-001 and SPEC-CORE-01.\nRepeat SPEC-CORE-01 on line 3.\n",
        "units/auth/spec.md": "# Auth\nREQ-AUTH-01 login\nACC-AUTH-02 token\n",
        "specs/v3/protocol.md": "# Proto\nSPEC-NET-01\n",
        "adr/0001-storage.md": "# Storage\nADR-0001-DB\n",
        "docs/specs/api.md": "# API\nREQ-API-1\n",
        "docs/adr/002.md": "# ADR 2\nADR-002\n",
    }
    _write_files(tmp_path, files)
    env = _make_files_envelope(list(files.keys()))

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    spec_file_facts = [f for f in result["facts"] if f["data"]["kind"] == "spec_file"]
    spec_id_facts = [f for f in result["facts"] if f["data"]["kind"] == "spec_id"]
    assert len(spec_file_facts) == 6
    assert len(spec_id_facts) == 8
    assert result["pack"]["total_spec_files"] == 6
    assert result["pack"]["total_spec_ids"] == 8

    core_facts = [
        f["data"]
        for f in spec_id_facts
        if f["data"]["path"] == "structure_map.md" and f["data"]["spec_id"] == "SPEC-CORE-01"
    ]
    assert core_facts == [
        {
            "kind": "spec_id",
            "path": "structure_map.md",
            "spec_id": "SPEC-CORE-01",
            "line": 2,
        }
    ]
    _assert_canonical_properties(result)


def test_sp_04_acceptance_json_extraction(tmp_path: Path) -> None:
    payload = {
        "unit": "specs_type",
        "cases": [
            {"id": "ACC-SP-01", "spec_id": "SPEC-SP-01"},
            {"id": "ACC-SP-02", "spec_id": "SPEC-SP-01"},
            "non-dict-entry-ignored",
            123,
            {"id": "   ", "spec_id": ""},
        ],
    }
    path = "units/specs_type/acceptance.json"
    _write_files(tmp_path, {path: json.dumps(payload)})
    env = _make_files_envelope([path])

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    spec_file_facts = [f["data"] for f in result["facts"] if f["data"]["kind"] == "spec_file"]
    spec_id_facts = [f["data"] for f in result["facts"] if f["data"]["kind"] == "spec_id"]
    assert spec_file_facts == [{"kind": "spec_file", "path": path, "id_count": 3}]
    assert [d["spec_id"] for d in spec_id_facts] == ["ACC-SP-01", "ACC-SP-02", "SPEC-SP-01"]
    assert all(d["line"] == 0 for d in spec_id_facts)
    assert result["pack"]["total_spec_files"] == 1
    assert result["pack"]["total_spec_ids"] == 3
    _assert_canonical_properties(result)


def test_sp_05_ignore_source_todo_symlinks_and_non_spec_docs(tmp_path: Path) -> None:
    files = {
        "app.py": "# TODO: implement SPEC-FAKE-01\n# FIXME: broken\n",
        "src/engine.c": "// TODO: REQ-FAKE-02\n",
        "README.md": "Mentions SPEC-DOC-99\n",
        "units/auth/design.md": "Design for SPEC-AUTH-01\n",
        "units/auth/cases.json": '{"cases":[{"id":"ACC-IGN-01"}]}',
        "specs/diagram.png": "SPEC-PNG-99\n",
        "adr/notes.txt": "ADR-TXT-99\n",
        "units/auth/spec.md": "# Auth\nSPEC-AUTH-01\n",
    }
    _write_files(tmp_path, files)
    env = _make_files_envelope(
        list(files.keys()),
        extra_entries=[{"path": "specs/link.md", "ext": ".md", "is_symlink": True}],
    )

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    assert result["unchecked"] == []
    spec_files = [f["data"]["path"] for f in result["facts"] if f["data"]["kind"] == "spec_file"]
    spec_ids = [f["data"]["spec_id"] for f in result["facts"] if f["data"]["kind"] == "spec_id"]
    assert spec_files == ["units/auth/spec.md"]
    assert spec_ids == ["SPEC-AUTH-01"]
    assert all(f["data"]["kind"] in {"spec_file", "spec_id"} for f in result["facts"])
    assert result["pack"]["total_spec_files"] == 1
    assert result["pack"]["total_spec_ids"] == 1
    _assert_canonical_properties(result)


def test_sp_06_malformed_json_and_unreadable_file_partial(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            "structure_map.md": "# Map\nSPEC-OK-01\n",
            "units/bad/acceptance.json": "{not valid json",
        },
    )
    env = _make_files_envelope(
        [
            "structure_map.md",
            "units/bad/acceptance.json",
            "specs/missing.md",
        ]
    )

    result = collect_specs(tmp_path, env)

    assert result["status"] == "partial"
    spec_files = [f["data"]["path"] for f in result["facts"] if f["data"]["kind"] == "spec_file"]
    assert spec_files == ["structure_map.md"]
    assert [u["item"] for u in result["unchecked"]] == [
        "specs/missing.md",
        "units/bad/acceptance.json",
    ]
    assert result["pack"]["total_spec_files"] == 1
    assert result["pack"]["total_spec_ids"] == 1
    _assert_canonical_properties(result)


def test_sp_07_all_spec_files_failed_unavailable(tmp_path: Path) -> None:
    _write_files(
        tmp_path,
        {
            "units/bad/acceptance.json": '["not-an-object"]',
            "units/bad_cases/acceptance.json": '{"cases": "not-a-list"}',
        },
    )
    env = _make_files_envelope(
        [
            "adr/missing.md",
            "units/bad/acceptance.json",
            "units/bad_cases/acceptance.json",
        ]
    )

    result = collect_specs(tmp_path, env)

    assert result["status"] == "unavailable"
    assert result["facts"] == []
    assert [u["item"] for u in result["unchecked"]] == [
        "adr/missing.md",
        "units/bad/acceptance.json",
        "units/bad_cases/acceptance.json",
    ]
    assert result["pack"]["total_spec_files"] == 0
    assert result["pack"]["total_spec_ids"] == 0
    _assert_canonical_properties(result)


def test_sp_08_pack_top_k_and_tiebreak(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    # 12 spec files with 15 distinct SPEC IDs plus a shared ID across files to verify totals vs dedup
    files["specs/f01.md"] = "SPEC-ID-01 SPEC-ID-02 SPEC-ID-03\n"
    files["specs/f02.md"] = "SPEC-ID-04 SPEC-ID-05\n"
    files["specs/f03.md"] = "SPEC-ID-06 SPEC-ID-07\n"
    for idx in range(4, 12):
        files[f"specs/f{idx:02d}.md"] = f"SPEC-ID-{idx + 4:02d}\n"
    # 12th file has 0 IDs
    files["specs/f12.md"] = "# Empty spec\n"

    _write_files(tmp_path, files)
    env = _make_files_envelope(list(files.keys()))

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    pack = result["pack"]
    assert pack["total_spec_files"] == 12
    assert pack["total_spec_ids"] == 15
    assert len(pack["top_spec_files"]) == 10
    assert len(pack["sample_spec_ids"]) == 10
    assert pack["top_spec_files"][0] == ["specs/f01.md", 3]
    assert pack["top_spec_files"][1] == ["specs/f02.md", 2]
    assert pack["top_spec_files"][2] == ["specs/f03.md", 2]
    assert pack["top_spec_files"] == sorted(
        pack["top_spec_files"], key=lambda item: (-item[1], item[0])
    )
    assert pack["sample_spec_ids"] == sorted(pack["sample_spec_ids"])
    _assert_canonical_properties(result)


def test_sp_08b_duplicate_id_across_files_totals_vs_dedup_sample(tmp_path: Path) -> None:
    files = {
        "specs/a.md": "SPEC-SHARED-01\n",
        "specs/b.md": "SPEC-SHARED-01\n",
    }
    _write_files(tmp_path, files)
    env = _make_files_envelope(list(files.keys()))

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    assert result["pack"]["total_spec_files"] == 2
    assert result["pack"]["total_spec_ids"] == 2
    assert result["pack"]["sample_spec_ids"] == ["SPEC-SHARED-01"]
    _assert_canonical_properties(result)


def test_sp_09_pack_byte_budget_deterministic_backoff(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    for idx in range(10):
        seg = f"d{idx:02d}_" + ("a" * 80)
        rel_path = f"specs/{seg}/{seg}/{seg}/{seg}/{seg}.md"
        long_id = f"SPEC-LONG-{idx:02d}-" + ("X" * 110)
        files[rel_path] = f"# Long\n{long_id}\n"

    _write_files(tmp_path, files)
    env = _make_files_envelope(list(files.keys()))

    result = collect_specs(tmp_path, env)

    assert result["status"] == "ok"
    pack = result["pack"]
    assert _pack_bytes(pack) <= PACK_MAX_BYTES
    assert pack["total_spec_files"] == 10
    assert pack["total_spec_ids"] == 10
    # sample_spec_ids must be completely trimmed before top_spec_files starts trimming
    assert pack["sample_spec_ids"] == []
    assert len(pack["top_spec_files"]) < 10
    _assert_canonical_properties(result)


def test_sp_10_invalid_repo_root_raises(tmp_path: Path) -> None:
    env = _make_files_envelope([])
    file_path = tmp_path / "not_a_dir.txt"
    file_path.write_text("hi", encoding="utf-8")

    with pytest.raises(ValueError):
        collect_specs("/nonexistent/path/for/zhiyimap_sp_10", env)
    with pytest.raises(ValueError):
        collect_specs("   ", env)
    with pytest.raises(ValueError):
        collect_specs(file_path, env)
    with pytest.raises(ValueError):
        collect_specs(123, env)  # type: ignore[arg-type]


def test_sp_11_invalid_files_envelope_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_specs(tmp_path, "not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        collect_specs(tmp_path, {"type": "symbols", "facts": []})
    with pytest.raises(ValueError):
        collect_specs(tmp_path, {"type": "files", "facts": "not-a-list"})
    with pytest.raises(ValueError):
        collect_specs(tmp_path, {"type": "files", "facts": ["not-a-dict"]})
    with pytest.raises(ValueError):
        collect_specs(tmp_path, {"type": "files", "facts": [{"data": "not-a-dict"}]})
    with pytest.raises(ValueError):
        collect_specs(tmp_path, {"type": "files", "facts": [{"data": {"path": "   "}}]})
