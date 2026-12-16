"""End-to-end tests for Zhiyimap v3 Layer 3 CLI (`zhiyimap/cli.py`)."""

from __future__ import annotations

import json
from pathlib import Path

from zhiyimap.cli import REGISTERED_TYPES, main


def _make_sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "core.py").write_text(
        "import os\n\ndef compute(x):\n    if x > 0:\n        return os.getenv('APP_MODE')\n    return None\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_core.py").write_text(
        "from pkg.core import compute\n\ndef test_compute():\n    assert compute(0) is None\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "sample"\nversion = "0.1.0"\ndependencies = []\n',
        encoding="utf-8",
    )
    return repo


def test_cli_scan_packs_get_importers_and_verify(tmp_path: Path, capsys) -> None:
    repo = _make_sample_repo(tmp_path)
    catalog_path = tmp_path / "catalog.json"

    assert main(["scan", str(repo), "-o", str(catalog_path)]) == 0
    scan_out = json.loads(capsys.readouterr().out)
    assert scan_out["status"] == "ok"
    assert scan_out["types"] == len(REGISTERED_TYPES) == 11

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    assert catalog["schema_version"] == "3.0"
    assert tuple(catalog["types"].keys()) == REGISTERED_TYPES

    assert main(["packs", str(catalog_path)]) == 0
    packs_out = json.loads(capsys.readouterr().out)
    assert len(packs_out["packs"]) == 11

    assert main(["get", str(catalog_path), "symbols", "--query", "compute"]) == 0
    get_out = json.loads(capsys.readouterr().out)
    assert get_out["total_matched"] >= 1

    assert main(["search", str(catalog_path), "ci_workflows"]) == 0
    empty_out = json.loads(capsys.readouterr().out)
    assert empty_out["facts"] == []

    assert main(["importers", str(catalog_path), "os"]) == 0
    imp_out = json.loads(capsys.readouterr().out)
    assert imp_out["total_matched"] == 1

    first_file_id = catalog["types"]["files"]["facts"][0]["fact_id"]
    report = tmp_path / "report.md"
    report.write_text(f"Confirmed `[files:{first_file_id}]`.\n", encoding="utf-8")
    assert main(["verify-report", str(catalog_path), str(report), "--min-citations", "1"]) == 0
    ver_ok = json.loads(capsys.readouterr().out)
    assert ver_ok["ok"] is True

    bad_report = tmp_path / "bad.md"
    bad_report.write_text("Bogus `[files:deadbeef0000]`.\n", encoding="utf-8")
    assert main(["verify-report", str(catalog_path), str(bad_report)]) == 1
    ver_bad = json.loads(capsys.readouterr().out)
    assert ver_bad["ok"] is False


def test_cli_unknown_type_fails_closed(tmp_path: Path, capsys) -> None:
    repo = _make_sample_repo(tmp_path)
    catalog_path = tmp_path / "catalog.json"
    assert main(["scan", str(repo), "-o", str(catalog_path)]) == 0
    capsys.readouterr()

    assert main(["get", str(catalog_path), "symbolz"]) == 1
    err = capsys.readouterr().err
    assert "symbolz" in err


def test_cli_full_scan_merges_auto_compile_commands_and_extra_intake(tmp_path: Path, capsys) -> None:
    repo = _make_sample_repo(tmp_path)
    (repo / "build").mkdir()
    (repo / "build" / "compile_commands.json").write_text(
        json.dumps([
            {
                "directory": "/build",
                "file": "ggml/src/ggml-cuda/mmq.cu",
                "command": "nvcc -arch=sm_89 -c ggml/src/ggml-cuda/mmq.cu",
            }
        ]),
        encoding="utf-8",
    )
    single_tag = tmp_path / "single_ctag.jsonl"
    single_tag.write_text(
        json.dumps({"_type": "tag", "name": "mul_mat_q", "path": "ggml/src/ggml-cuda/mmq.cu", "kind": "function", "line": 42}) + "\n",
        encoding="utf-8",
    )
    unified_cat = tmp_path / "unified_catalog.json"
    assert main(["scan", str(repo), "--intake", str(single_tag), "-o", str(unified_cat)]) == 0
    capsys.readouterr()

    cat = json.loads(unified_cat.read_text(encoding="utf-8"))
    file_fid = cat["types"]["files"]["facts"][0]["fact_id"]
    bc_fids = [f["fact_id"] for f in cat["types"]["build_config"]["facts"] if f["source_ref"] == "ggml/src/ggml-cuda/mmq.cu"]
    sym_fids = [f["fact_id"] for f in cat["types"]["symbols"]["facts"] if f["data"].get("name") == "mul_mat_q"]
    assert len(bc_fids) == 1
    assert len(sym_fids) == 1

    rep = tmp_path / "cross_source_brief.md"
    rep.write_text(
        f"File `[files:{file_fid}]`, build `[build_config:{bc_fids[0]}]`, kernel `[symbols:{sym_fids[0]}]`.\n",
        encoding="utf-8",
    )
    assert main(["verify-report", str(unified_cat), str(rep), "--min-citations", "3"]) == 0
    ver = json.loads(capsys.readouterr().out)
    assert ver["ok"] is True


def test_cli_optional_partial_scan_only(tmp_path: Path, capsys) -> None:
    repo = _make_sample_repo(tmp_path)
    cat_path = tmp_path / "partial.json"
    assert main(["scan", str(repo), "--only", "files", "tests", "-o", str(cat_path)]) == 0
    capsys.readouterr()

    cat = json.loads(cat_path.read_text(encoding="utf-8"))
    assert len(cat["types"]["files"]["facts"]) > 0
    assert len(cat["types"]["tests"]["facts"]) > 0
    assert cat["types"]["symbols"]["provider"] == "skipped"
    assert cat["types"]["symbols"]["status"] == "unavailable"
    assert cat["types"]["symbols"]["facts"] == []

    assert main(["scan", str(repo), "--only", "not_a_type", "-o", str(cat_path)]) == 1
    assert "not_a_type" in capsys.readouterr().err


def test_cli_ingest_single_line_ctags_and_compile_commands(tmp_path: Path, capsys) -> None:
    single_tag = tmp_path / "one_tag.jsonl"
    single_tag.write_text(
        json.dumps({"_type": "tag", "name": "llama_decode", "path": "src/llama.cpp", "kind": "function", "line": 120}) + "\n",
        encoding="utf-8",
    )
    out_cat = tmp_path / "ingested.json"
    assert main(["ingest", str(single_tag), "-o", str(out_cat), "--repo-name", "llama.cpp"]) == 0
    capsys.readouterr()
    assert main(["get", str(out_cat), "symbols", "--query", "llama_decode"]) == 0
    assert json.loads(capsys.readouterr().out)["total_matched"] == 1


def test_cli_scan_intake_dedups_python_clears_unchecked_and_derives_cpp_tests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "mixed_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def py_fn():\n    return 1\n", encoding="utf-8")
    (repo / "parser_test.cpp").write_text("void test_parse() {}\n", encoding="utf-8")
    ctags = tmp_path / "tags.json"
    ctags.write_text(
        json.dumps({"_type": "tag", "name": "py_fn", "path": "app.py", "kind": "function", "line": 1})
        + "\n"
        + json.dumps({"_type": "tag", "name": "test_parse", "path": "parser_test.cpp", "kind": "function", "line": 1})
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "catalog.json"
    assert main(["scan", str(repo), "--intake", str(ctags), "-o", str(out)]) == 0
    capsys.readouterr()
    cat = json.loads(out.read_text(encoding="utf-8"))
    sym_env = cat["types"]["symbols"]
    py_syms = [f for f in sym_env["facts"] if f["source_ref"] == "app.py"]
    cpp_syms = [f for f in sym_env["facts"] if f["source_ref"] == "parser_test.cpp"]
    assert len(py_syms) == 1
    assert len(cpp_syms) == 1
    assert all(u["item"] != "parser_test.cpp" for u in sym_env["unchecked"])
    test_names = [f["data"].get("name") for f in cat["types"]["tests"]["facts"]]
    assert "test_parse" in test_names
