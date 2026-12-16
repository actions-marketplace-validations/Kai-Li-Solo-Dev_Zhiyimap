from __future__ import annotations

import copy
import json

import pytest

from zhiyimap.core.catalog_collect_core import (
    DEFAULT_MAX_LIST_ITEMS,
    DEFAULT_MAX_PACK_BYTES,
    SCHEMA_VERSION,
    assemble_catalog,
    validate_pack_budget,
    validate_type_envelope,
)


def _valid_envelope(
    type_id: str = "files",
    *,
    status: str = "ok",
    provider: str = "os.walk",
    unchecked: list[dict[str, object]] | None = None,
    pack: dict[str, object] | None = None,
    facts: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "type": type_id,
        "status": status,
        "provider": provider,
        "unchecked": [] if unchecked is None else unchecked,
        "pack": {} if pack is None else pack,
        "facts": [] if facts is None else facts,
    }


def test_ccc_01_valid_envelope_ok() -> None:
    envelope = {
        "type": "files",
        "status": "ok",
        "provider": "os.walk",
        "unchecked": [],
        "pack": {"total_files": 2, "top_extensions": [".py"]},
        "facts": [
            {
                "fact_id": "f_001",
                "source_ref": "src/app.py",
                "data": {"size": 120, "ext": ".py"},
            },
            {
                "fact_id": "f_002",
                "source_ref": "",
                "data": {"size": 0, "ext": ""},
            },
        ],
    }
    result = validate_type_envelope(envelope)
    assert result == envelope
    assert result is envelope


def test_ccc_02_valid_envelope_partial_with_unchecked() -> None:
    envelope = {
        "type": "symbols",
        "status": "partial",
        "provider": "python:ast",
        "unchecked": [{"item": "src/kernel.cu", "reason": "clang_unavailable"}],
        "pack": {"total_symbols": 5},
        "facts": [],
    }
    assert validate_type_envelope(envelope) == envelope


def test_ccc_03_reject_non_dict_envelope() -> None:
    with pytest.raises(ValueError, match="<unknown>"):
        validate_type_envelope(["not", "a", "dict"])


def test_ccc_04_reject_missing_key_names_type_id() -> None:
    envelope = {
        "type": "imports",
        "status": "ok",
        "provider": "python:ast",
        "unchecked": [],
        "pack": {},
    }
    with pytest.raises(ValueError, match="imports"):
        validate_type_envelope(envelope)


def test_ccc_05_reject_extra_key_names_type_id() -> None:
    envelope = _valid_envelope("imports", provider="python:ast")
    envelope["reconcile"] = {}
    with pytest.raises(ValueError, match="imports"):
        validate_type_envelope(envelope)


def test_ccc_06_reject_blank_provider_names_type_id() -> None:
    envelope = _valid_envelope("files", provider="   ")
    with pytest.raises(ValueError, match="files"):
        validate_type_envelope(envelope)


@pytest.mark.parametrize("bad_type", ["", "   ", 123, None, ["files"]])
def test_reject_blank_or_non_str_type_uses_unknown_fallback(bad_type: object) -> None:
    envelope = _valid_envelope("files")
    envelope["type"] = bad_type
    with pytest.raises(ValueError, match="<unknown>"):
        validate_type_envelope(envelope)


def test_ccc_07_reject_invalid_status() -> None:
    envelope = _valid_envelope("git_status", status="degraded", provider="git")
    with pytest.raises(ValueError, match="git_status"):
        validate_type_envelope(envelope)


def test_ccc_08_reject_invalid_unchecked_entry() -> None:
    envelope = _valid_envelope(
        "env_vars",
        status="partial",
        provider="dotenv",
        unchecked=[{"item": ".env.prod", "reason": "   "}],
    )
    with pytest.raises(ValueError, match="env_vars"):
        validate_type_envelope(envelope)


def test_ccc_09_reject_non_dict_pack() -> None:
    envelope = _valid_envelope("tests", provider="python:ast")
    envelope["pack"] = ["not", "a", "dict"]
    with pytest.raises(ValueError, match="tests"):
        validate_type_envelope(envelope)


def test_ccc_10_reject_colon_in_fact_id() -> None:
    envelope = _valid_envelope(
        "specs",
        provider="spec_reader",
        facts=[
            {
                "fact_id": "specs:SPEC-01",
                "source_ref": "units/a/spec.md",
                "data": {"id": "SPEC-01"},
            }
        ],
    )
    with pytest.raises(ValueError) as exc_info:
        validate_type_envelope(envelope)
    msg = str(exc_info.value)
    assert "specs" in msg
    assert ":" in msg


def test_ccc_11_reject_duplicate_fact_id() -> None:
    envelope = _valid_envelope(
        "complexity",
        provider="python:ast",
        facts=[
            {"fact_id": "fn_main", "source_ref": "a.py:1", "data": {"cc": 3}},
            {"fact_id": "fn_main", "source_ref": "b.py:1", "data": {"cc": 4}},
        ],
    )
    with pytest.raises(ValueError) as exc_info:
        validate_type_envelope(envelope)
    msg = str(exc_info.value)
    assert "complexity" in msg
    assert "fn_main" in msg


def test_ccc_12_reject_non_dict_data() -> None:
    envelope = _valid_envelope(
        "build_config",
        provider="tomllib",
        facts=[
            {
                "fact_id": "dep_1",
                "source_ref": "pyproject.toml",
                "data": ["not", "a", "dict"],
            }
        ],
    )
    with pytest.raises(ValueError, match="build_config"):
        validate_type_envelope(envelope)


def test_reject_non_str_source_ref() -> None:
    envelope = _valid_envelope(
        "build_config",
        provider="tomllib",
        facts=[
            {
                "fact_id": "dep_1",
                "source_ref": 42,
                "data": {"dep": "pytest"},
            }
        ],
    )
    with pytest.raises(ValueError, match="build_config"):
        validate_type_envelope(envelope)


def test_ccc_13_pack_budget_exact_boundaries_pass() -> None:
    pack = {
        "top_dirs": ["d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "d8", "d9"],
        "nested": {"items": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]},
    }
    assert (
        validate_pack_budget(
            "files",
            pack,
            max_list_items=DEFAULT_MAX_LIST_ITEMS,
            max_pack_bytes=DEFAULT_MAX_PACK_BYTES,
        )
        is None
    )


def test_pack_budget_exact_4096_bytes_compact_utf8_passes() -> None:
    prefix = '{"blob":"'
    suffix = '"}'
    payload_len = DEFAULT_MAX_PACK_BYTES - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
    pack = {"blob": "a" * payload_len}
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(encoded) == 4096
    assert validate_pack_budget("files", pack) is None


def test_ccc_14_pack_budget_reject_nested_list_over_10_without_mutation() -> None:
    pack = {
        "hubs": [
            {
                "module": "core",
                "children": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            }
        ]
    }
    snapshot = copy.deepcopy(pack)
    with pytest.raises(ValueError, match="imports"):
        validate_pack_budget("imports", pack, max_list_items=10, max_pack_bytes=4096)
    assert pack == snapshot


def test_pack_budget_reject_tuple_over_10_without_mutation() -> None:
    pack = {"nested": {"tuple_items": tuple(range(11))}}
    snapshot = copy.deepcopy(pack)
    with pytest.raises(ValueError, match="symbols"):
        validate_pack_budget("symbols", pack, max_list_items=10, max_pack_bytes=4096)
    assert pack == snapshot


def test_ccc_15_pack_budget_reject_serialized_pack_over_4096_bytes_without_mutation() -> None:
    pack = {"blob": "a" * 4090}
    snapshot = copy.deepcopy(pack)
    with pytest.raises(ValueError, match="git_history"):
        validate_pack_budget("git_history", pack, max_list_items=10, max_pack_bytes=4096)
    assert pack == snapshot


def test_ccc_16_pack_budget_reject_multibyte_utf8_over_budget() -> None:
    pack = {"note": "中中中中中"}
    with pytest.raises(ValueError, match="specs"):
        validate_pack_budget("specs", pack, max_list_items=10, max_pack_bytes=20)


def test_ccc_17_pack_budget_reject_non_json_serializable_pack() -> None:
    pack = {"bad": object()}
    with pytest.raises(ValueError, match="ci_workflows"):
        validate_pack_budget("ci_workflows", pack)


@pytest.mark.parametrize(
    ("max_list_items", "max_pack_bytes"),
    [
        (0, 4096),
        (-5, 4096),
        (True, 4096),
        (10, 0),
        (10, -1),
        (10, False),
    ],
)
def test_ccc_18_pack_budget_reject_non_positive_or_bool_limits(
    max_list_items: object, max_pack_bytes: object
) -> None:
    with pytest.raises(ValueError, match="files"):
        validate_pack_budget(
            "files",
            {"count": 1},
            max_list_items=max_list_items,  # type: ignore[arg-type]
            max_pack_bytes=max_pack_bytes,  # type: ignore[arg-type]
        )


def test_ccc_19_assemble_catalog_ordered_and_0_fact_preserved() -> None:
    envelopes = [
        {
            "type": "specs",
            "status": "unavailable",
            "provider": "zhiyilink",
            "unchecked": [{"item": "specs", "reason": "zhiyilink_not_installed"}],
            "pack": {"spec_count": 0},
            "facts": [],
        },
        {
            "type": "files",
            "status": "ok",
            "provider": "os.walk",
            "unchecked": [],
            "pack": {"total_files": 1},
            "facts": [
                {
                    "fact_id": "f1",
                    "source_ref": "README.md",
                    "data": {"size": 42},
                }
            ],
        },
    ]
    catalog = assemble_catalog(
        envelopes,
        registered_types=["files", "specs"],
        repo_name="demo-repo",
        generated_at="2026-12-15T00:00:00Z",
    )
    assert set(catalog.keys()) == {
        "schema_version",
        "repo_name",
        "generated_at",
        "registered_types",
        "types",
    }
    assert catalog["schema_version"] == SCHEMA_VERSION == "3.0"
    assert isinstance(catalog["registered_types"], list)
    assert catalog["registered_types"] == ["files", "specs"]
    types_map = catalog["types"]
    assert isinstance(types_map, dict)
    assert list(types_map.keys()) == ["files", "specs"]
    assert types_map["specs"]["facts"] == []
    for forbidden in ("reconcile", "rule", "rules", "decisions", "capabilities", "blockers"):
        assert forbidden not in catalog


def test_ccc_20_assemble_catalog_aliasing_immutability() -> None:
    envelope = _valid_envelope(
        "files",
        unchecked=[{"item": "bin/app", "reason": "binary"}],
        pack={"nested": {"tags": ["a", "b"]}},
        facts=[{"fact_id": "f1", "source_ref": "a.py", "data": {"lines": [1, 2]}}],
    )
    envelopes = [envelope]
    catalog = assemble_catalog(
        envelopes,
        registered_types=("files",),
        repo_name="demo-repo",
        generated_at="2026-12-15T00:00:00Z",
    )
    assert isinstance(catalog["registered_types"], list)
    assert catalog["registered_types"] == ["files"]

    # Mutate caller input after assemble_catalog
    envelope["pack"]["nested"]["tags"].append("mutated_in_input")  # type: ignore[index]
    envelope["facts"][0]["data"]["lines"].append(999)  # type: ignore[index]
    envelope["unchecked"][0]["reason"] = "changed"  # type: ignore[index]

    stored = catalog["types"]["files"]  # type: ignore[index]
    assert stored["pack"]["nested"]["tags"] == ["a", "b"]
    assert stored["facts"][0]["data"]["lines"] == [1, 2]
    assert stored["unchecked"][0]["reason"] == "binary"

    # Mutate returned catalog and verify caller input is unaffected
    stored["pack"]["nested"]["tags"].append("mutated_in_catalog")
    stored["facts"][0]["data"]["lines"].append(777)
    assert "mutated_in_catalog" not in envelope["pack"]["nested"]["tags"]  # type: ignore[index]
    assert 777 not in envelope["facts"][0]["data"]["lines"]  # type: ignore[index]


def test_ccc_21_assemble_catalog_reject_duplicate_type() -> None:
    envelopes = [_valid_envelope("files"), _valid_envelope("files")]
    with pytest.raises(ValueError, match="files"):
        assemble_catalog(
            envelopes,
            registered_types=["files"],
            repo_name="demo-repo",
            generated_at="2026-12-15T00:00:00Z",
        )


def test_ccc_22_assemble_catalog_reject_unregistered_type() -> None:
    envelopes = [
        _valid_envelope("files"),
        _valid_envelope("rogue_type", provider="custom"),
    ]
    with pytest.raises(ValueError, match="rogue_type"):
        assemble_catalog(
            envelopes,
            registered_types=["files"],
            repo_name="demo-repo",
            generated_at="2026-12-15T00:00:00Z",
        )


def test_ccc_23_assemble_catalog_reject_missing_registered_type() -> None:
    envelopes = [_valid_envelope("files")]
    with pytest.raises(ValueError, match="symbols"):
        assemble_catalog(
            envelopes,
            registered_types=["files", "symbols"],
            repo_name="demo-repo",
            generated_at="2026-12-15T00:00:00Z",
        )


@pytest.mark.parametrize(
    ("registered_types", "repo_name", "generated_at"),
    [
        ([], "demo", "2026-12-15T00:00:00Z"),
        (["files", "files"], "demo", "2026-12-15T00:00:00Z"),
        (["files", ""], "demo", "2026-12-15T00:00:00Z"),
        ("files", "demo", "2026-12-15T00:00:00Z"),
        (["files"], "   ", "2026-12-15T00:00:00Z"),
        (["files"], "demo", ""),
    ],
)
def test_ccc_24_assemble_catalog_reject_invalid_metadata_and_registered_types(
    registered_types: object, repo_name: str, generated_at: str
) -> None:
    with pytest.raises(ValueError):
        assemble_catalog(
            [_valid_envelope("files")],
            registered_types=registered_types,  # type: ignore[arg-type]
            repo_name=repo_name,
            generated_at=generated_at,
        )


def test_assemble_catalog_rejects_oversized_pack() -> None:
    envelopes = [_valid_envelope("files", pack={"blob": "x" * 4096})]
    with pytest.raises(ValueError, match="files"):
        assemble_catalog(
            envelopes,
            registered_types=["files"],
            repo_name="demo-repo",
            generated_at="2026-12-15T00:00:00Z",
        )


@pytest.mark.parametrize("bad_envelopes", [{"files": _valid_envelope("files")}, "not_a_list", 123])
def test_assemble_catalog_rejects_non_list_or_tuple_envelopes(bad_envelopes: object) -> None:
    with pytest.raises(ValueError):
        assemble_catalog(
            bad_envelopes,  # type: ignore[arg-type]
            registered_types=["files"],
            repo_name="demo-repo",
            generated_at="2026-12-15T00:00:00Z",
        )
