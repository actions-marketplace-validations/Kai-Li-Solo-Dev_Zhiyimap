from __future__ import annotations

import copy
import pytest

from zhiyimap.core.catalog_query_core import find_importers, list_packs, query_facts


def _envelope(
    type_id: str,
    facts: list[dict[str, object]] | None = None,
    *,
    status: str = "ok",
    provider: str = "os.walk",
    unchecked: list[object] | None = None,
    pack: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "type": type_id,
        "status": status,
        "provider": provider,
        "unchecked": [] if unchecked is None else unchecked,
        "pack": {} if pack is None else pack,
        "facts": [] if facts is None else facts,
    }


# --- SPEC-CQC-01: list_packs ---


def test_cqc01_list_packs_registered_order_includes_zero_fact_type() -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": ["files", "specs", "symbols"],
        "types": {
            "files": _envelope(
                "files",
                [{"fact_id": "f1", "source_ref": "src/a.py", "data": {"ext": ".py"}}],
                provider="os.walk",
                pack={"file_count": 1},
            ),
            "specs": _envelope(
                "specs",
                [],
                status="unavailable",
                provider="zhiyilink",
                unchecked=[{"item": "specs", "reason": "zhiyilink not installed"}],
                pack={"spec_count": 0},
            ),
            "symbols": _envelope(
                "symbols",
                [
                    {"fact_id": "s1", "source_ref": "src/a.py", "data": {"name": "alpha"}},
                    {"fact_id": "s2", "source_ref": "src/a.py", "data": {"name": "beta"}},
                ],
                provider="python.ast",
                pack={"symbol_count": 2},
            ),
        },
    }
    res = list_packs(catalog)
    assert res == {
        "schema_version": "3.0",
        "type_count": 3,
        "packs": [
            {
                "type": "files",
                "status": "ok",
                "provider": "os.walk",
                "unchecked": [],
                "pack": {"file_count": 1},
                "fact_count": 1,
            },
            {
                "type": "specs",
                "status": "unavailable",
                "provider": "zhiyilink",
                "unchecked": [{"item": "specs", "reason": "zhiyilink not installed"}],
                "pack": {"spec_count": 0},
                "fact_count": 0,
            },
            {
                "type": "symbols",
                "status": "ok",
                "provider": "python.ast",
                "unchecked": [],
                "pack": {"symbol_count": 2},
                "fact_count": 2,
            },
        ],
    }


def test_cqc01_list_packs_absent_registered_types_uses_sorted_keys() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "symbols": _envelope("symbols", [], provider="python.ast", pack={"symbol_count": 0}),
            "files": _envelope("files", [], provider="os.walk", pack={"file_count": 0}),
        },
    }
    res = list_packs(catalog)
    assert res["schema_version"] == "3.0"
    assert res["type_count"] == 2
    assert [p["type"] for p in res["packs"]] == ["files", "symbols"]


def test_cqc01_list_packs_rejects_registered_types_mismatch() -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": ["files", "missing_type"],
        "types": {"files": _envelope("files")},
    }
    with pytest.raises(ValueError):
        list_packs(catalog)


def test_cqc01_list_packs_rejects_duplicate_registered_types() -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": ["files", "files"],
        "types": {"files": _envelope("files")},
    }
    with pytest.raises(ValueError):
        list_packs(catalog)


def test_cqc01_list_packs_rejects_wrong_schema_version() -> None:
    with pytest.raises(ValueError):
        list_packs({"schema_version": "2.2", "types": {}})


@pytest.mark.parametrize("bad_reg", ["files", 123, None, {"files": True}, [""], ["   "], [123]])
def test_cqc01_list_packs_rejects_non_list_and_blank_registered_types(bad_reg: object) -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": bad_reg,
        "types": {"files": _envelope("files")},
    }
    with pytest.raises(ValueError):
        list_packs(catalog)


# --- SPEC-CQC-02: query_facts ---


def test_cqc02_query_facts_dedupes_types_and_sorts_by_fact_id() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "symbols": _envelope(
                "symbols",
                [
                    {"fact_id": "s_z", "source_ref": "src/a.py", "data": {"name": "zeta"}},
                    {"fact_id": "s_a", "source_ref": "src/a.py", "data": {"name": "alpha"}},
                ],
                provider="python.ast",
            ),
            "files": _envelope(
                "files",
                [
                    {"fact_id": "f_b", "source_ref": "src/b.py", "data": {}},
                    {"fact_id": "f_a", "source_ref": "src/a.py", "data": {}},
                ],
                provider="os.walk",
            ),
        },
    }
    res = query_facts(catalog, ["symbols", "files", "symbols"], limit=3)
    assert res["types"] == ["symbols", "files"]
    assert res["path_prefix"] is None
    assert res["query"] is None
    assert res["total_matched"] == 4
    assert res["returned"] == 3
    assert res["truncated"] is True
    assert [(f["type"], f["fact_id"]) for f in res["facts"]] == [
        ("symbols", "s_a"),
        ("symbols", "s_z"),
        ("files", "f_a"),
    ]


def test_cqc02_query_facts_posix_segment_boundary_no_prefix_bleed() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "files": _envelope(
                "files",
                [
                    {"fact_id": "f1", "source_ref": "./src\\a.py", "data": {}},
                    {"fact_id": "f2", "source_ref": "src2/a.py", "data": {}},
                    {"fact_id": "f3", "source_ref": "src", "data": {}},
                ],
            )
        },
    }
    res = query_facts(catalog, ["files"], path_prefix="./src/")
    assert res["types"] == ["files"]
    assert res["path_prefix"] == "src"
    assert res["total_matched"] == 2
    assert res["returned"] == 2
    assert res["truncated"] is False
    assert [f["fact_id"] for f in res["facts"]] == ["f1", "f3"]


@pytest.mark.parametrize("bad_prefix", ["./", "/", ".", "./.", "\\", "", "   ", 123])
def test_cqc02_query_facts_rejects_empty_and_whitespace_path_prefix(bad_prefix: object) -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    with pytest.raises(ValueError):
        query_facts(catalog, ["files"], path_prefix=bad_prefix)  # type: ignore[arg-type]


def test_cqc02_query_facts_case_insensitive_query_across_id_ref_and_data() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "symbols": _envelope(
                "symbols",
                [
                    {"fact_id": "SYM_TOKEN_1", "source_ref": "a.py", "data": {}},
                    {"fact_id": "s2", "source_ref": "auth/TokenHandler.py", "data": {}},
                    {"fact_id": "s3", "source_ref": "b.py", "data": {"sig": "verify_Token(x)"}},
                    {"fact_id": "s4", "source_ref": "c.py", "data": {"sig": "noop()"}},
                ],
                provider="python.ast",
            )
        },
    }
    res = query_facts(catalog, ["symbols"], query="token")
    assert res["types"] == ["symbols"]
    assert res["query"] == "token"
    assert res["total_matched"] == 3
    assert res["returned"] == 3
    assert res["truncated"] is False
    assert [f["fact_id"] for f in res["facts"]] == ["SYM_TOKEN_1", "s2", "s3"]


@pytest.mark.parametrize("bad_limit", [True, False, 0, -5, "10"])
def test_cqc02_query_facts_rejects_bool_and_non_positive_limit(bad_limit: object) -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    with pytest.raises(ValueError):
        query_facts(catalog, ["files"], limit=bad_limit)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_types", ["files", [], (), [""], ["   "], [123], None])
def test_cqc02_query_facts_rejects_bare_str_empty_or_invalid_types(bad_types: object) -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    with pytest.raises(ValueError):
        query_facts(catalog, bad_types)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_query", ["", "   ", 123])
def test_cqc02_query_facts_rejects_blank_or_non_string_query(bad_query: object) -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    with pytest.raises(ValueError):
        query_facts(catalog, ["files"], query=bad_query)  # type: ignore[arg-type]


# --- SPEC-CQC-03: empty type & typo close-match errors ---


def test_cqc03_query_facts_empty_registered_type_succeeds_cleanly() -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": ["specs"],
        "types": {
            "specs": _envelope("specs", [], provider="specs_reader", pack={"spec_count": 0})
        },
    }
    res = query_facts(catalog, ["specs"])
    assert res == {
        "types": ["specs"],
        "path_prefix": None,
        "query": None,
        "total_matched": 0,
        "returned": 0,
        "truncated": False,
        "facts": [],
    }


def test_cqc03_query_facts_typo_type_raises_close_matches_and_packs_hint() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "files": _envelope("files"),
            "symbols": _envelope("symbols", provider="python.ast"),
            "imports": _envelope("imports", provider="python.ast"),
        },
    }
    with pytest.raises(ValueError) as exc_info:
        query_facts(catalog, ["symbls"])
    msg = str(exc_info.value)
    assert msg.startswith("unknown type key: 'symbls'")
    assert "symbols" in msg
    assert "'zhiyimap packs'" in msg


def test_cqc03_query_facts_unknown_type_no_close_match_still_includes_packs_hint() -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    with pytest.raises(ValueError) as exc_info:
        query_facts(catalog, ["zzzzz"])
    msg = str(exc_info.value)
    assert msg.startswith("unknown type key: 'zzzzz'")
    assert "'zhiyimap packs'" in msg


# --- SPEC-CQC-04: find_importers ---


def test_cqc04_find_importers_matches_target_and_imports_list_sorted_with_limit() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "imports": _envelope(
                "imports",
                [
                    {"fact_id": "imp_c", "source_ref": "c.py", "data": {"imports": ["os", "pkg.core"]}},
                    {"fact_id": "imp_a", "source_ref": "a.py", "data": {"target": "pkg.core"}},
                    {"fact_id": "imp_b", "source_ref": "b.py", "data": {"imports": ["pkg.core", "sys"]}},
                    {"fact_id": "imp_d", "source_ref": "d.py", "data": {"target": "pkg.other"}},
                ],
                provider="python.ast",
            )
        },
    }
    res = find_importers(catalog, "pkg.core", limit=2)
    assert res == {
        "target": "pkg.core",
        "total_matched": 3,
        "returned": 2,
        "truncated": True,
        "importers": [
            {"type": "imports", "fact_id": "imp_a", "source_ref": "a.py", "data": {"target": "pkg.core"}},
            {
                "type": "imports",
                "fact_id": "imp_b",
                "source_ref": "b.py",
                "data": {"imports": ["pkg.core", "sys"]},
            },
        ],
    }


def test_cqc04_find_importers_absent_imports_type_returns_empty_payload() -> None:
    catalog = {"schema_version": "3.0", "types": {"files": _envelope("files")}}
    res = find_importers(catalog, "pkg.core")
    assert res == {
        "target": "pkg.core",
        "total_matched": 0,
        "returned": 0,
        "truncated": False,
        "importers": [],
    }


def test_cqc04_find_importers_present_empty_imports_returns_empty_payload() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {"imports": _envelope("imports", [], provider="python.ast")},
    }
    res = find_importers(catalog, "pkg.core")
    assert res == {
        "target": "pkg.core",
        "total_matched": 0,
        "returned": 0,
        "truncated": False,
        "importers": [],
    }


def test_cqc04_find_importers_malformed_imports_envelope_fails_closed() -> None:
    catalog = {"schema_version": "3.0", "types": {"imports": None}}
    with pytest.raises(ValueError):
        find_importers(catalog, "pkg.core")


def test_cqc04_find_importers_non_list_imports_safe_no_substring_or_typeerror() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "imports": _envelope(
                "imports",
                [
                    {"fact_id": "imp_str", "source_ref": "s.py", "data": {"imports": "os.path"}},
                    {"fact_id": "imp_int", "source_ref": "i.py", "data": {"imports": 42}},
                    {"fact_id": "imp_dict", "source_ref": "d.py", "data": {"imports": {"os": True}}},
                    {"fact_id": "imp_none", "source_ref": "n.py", "data": {"imports": None}},
                    {"fact_id": "imp_ok", "source_ref": "ok.py", "data": {"imports": ["os"]}},
                ],
                provider="python.ast",
            )
        },
    }
    res = find_importers(catalog, "os")
    assert res == {
        "target": "os",
        "total_matched": 1,
        "returned": 1,
        "truncated": False,
        "importers": [
            {"type": "imports", "fact_id": "imp_ok", "source_ref": "ok.py", "data": {"imports": ["os"]}}
        ],
    }


@pytest.mark.parametrize("bad_target", ["", "   ", 123, None])
def test_cqc04_find_importers_rejects_blank_and_non_string_target(bad_target: object) -> None:
    catalog = {"schema_version": "3.0", "types": {}}
    with pytest.raises(ValueError):
        find_importers(catalog, bad_target)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_limit", [True, False, 0, -1])
def test_cqc04_find_importers_rejects_bool_and_non_positive_limit(bad_limit: object) -> None:
    catalog = {"schema_version": "3.0", "types": {}}
    with pytest.raises(ValueError):
        find_importers(catalog, "os", limit=bad_limit)  # type: ignore[arg-type]


# --- Immutability ---


def test_input_catalog_is_not_mutated_by_queries_or_caller_edits() -> None:
    catalog = {
        "schema_version": "3.0",
        "registered_types": ["files", "imports"],
        "types": {
            "files": _envelope(
                "files",
                [{"fact_id": "f1", "source_ref": "src/a.py", "data": {"nested": [1, 2]}}],
                unchecked=[{"item": "x"}],
                pack={"counts": {"py": 1}},
            ),
            "imports": _envelope(
                "imports",
                [{"fact_id": "i1", "source_ref": "src/a.py", "data": {"imports": ["pkg.core"]}}],
                provider="python.ast",
            ),
        },
    }
    snapshot = copy.deepcopy(catalog)

    packs_res = list_packs(catalog)
    packs_res["packs"][0]["pack"]["counts"]["py"] = 999
    packs_res["packs"][0]["unchecked"].append({"item": "mutated"})

    facts_res = query_facts(catalog, ["files"])
    facts_res["facts"][0]["data"]["nested"].append(3)

    imp_res = find_importers(catalog, "pkg.core")
    imp_res["importers"][0]["data"]["imports"].append("mutated")

    assert catalog == snapshot


def test_cqc04_find_importers_matches_relative_and_prefixed_targets() -> None:
    catalog = {
        "schema_version": "3.0",
        "types": {
            "imports": _envelope(
                "imports",
                facts=[
                    {"fact_id": "aaa000000001", "source_ref": "a.py", "data": {"target": "serve.server_parts.engines"}},
                    {"fact_id": "aaa000000002", "source_ref": "b.py", "data": {"target": ".engines"}},
                    {"fact_id": "aaa000000003", "source_ref": "c.py", "data": {"target": "my_engines"}},
                ],
                provider="python.ast",
            )
        },
    }
    res = find_importers(catalog, "engines")
    assert [row["source_ref"] for row in res["importers"]] == ["a.py", "b.py"]
    res2 = find_importers(catalog, "server_parts.engines")
    assert [row["source_ref"] for row in res2["importers"]] == ["a.py"]
