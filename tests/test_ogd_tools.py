"""Tests for the OGD API collection / labelling workflow, using recorded-shape
fake responses (no network, no API key needed)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


collect_mod = load_script("ogd_collect")
import_mod = load_script("ogd_import_labels")

# Shapes copied from real api.data.gov.in responses (Nov 2026).
FTSC_META = {"index_name": "54ed318e-83a7-4763-82dc-be5aaaa466da", "title": " Number of Functional Fast Track Special Courts (FTSCs) from 2020 to 2022",
             "desc": "Number of Functional FTSCs", "visualizable": "1", "sector": ["Judiciary"],
             "field": [{"id": "document_id", "name": "document_id"}, {"id": "s_no_", "name": "S No. "},
                       {"id": "state_ut", "name": "State/UT"},
                       {"id": "no_of_functional_ftscs_31_12_2020_", "name": "No. of functional  FTSCs (31.12.2020) "},
                       {"id": "no_of_functional_ftscs_31_12_2021_", "name": "No. of functional  FTSCs (31.12.2021) "}]}
FTSC_RES = {"total": 4, "field": [{"name": "S No. ", "type": "double"}, {"name": "State/UT", "type": "keyword"},
                                  {"name": "No. of functional  FTSCs (31.12.2020) ", "type": "double"},
                                  {"name": "No. of functional  FTSCs (31.12.2021) ", "type": "double"}],
            "records": [{"s_no_": i + 1, "state_ut": s, "no_of_functional_ftscs_31_12_2020_": a, "no_of_functional_ftscs_31_12_2021_": b}
                        for i, (s, a, b) in enumerate([("Andhra Pradesh ", 8, 10), ("Assam", 7, 15), ("Bihar", 45, 45), ("Goa", 1, 1)])]}
DISTRICT_META = {"index_name": "x-district", "title": "District-wise crime during 2014", "field": FTSC_META["field"]}
YEAR_META = {"index_name": "y-years", "title": "Year-wise milk production", "desc": "", "field": [
    {"id": "year", "name": "Year"}, {"id": "production_mt_", "name": "Production (MT)"}]}
YEAR_RES = {"total": 5, "field": [{"name": "Year", "type": "keyword"}, {"name": "Production (MT)", "type": "double"}],
            "records": [{"year": f"201{i}-1{i + 1}", "production_mt_": 100 + i} for i in range(5)]}


class FakeClient:
    def list_resources(self, sector, offset, limit=100):
        return {"total": 3, "records": [FTSC_META, DISTRICT_META, YEAR_META]}

    def resource(self, rid, limit=100):
        return {"54ed318e-83a7-4763-82dc-be5aaaa466da": FTSC_RES, "y-years": YEAR_RES}[rid]


def test_slug_matches_api_keys():
    assert collect_mod.slug("S No. ") == "s_no_"
    assert collect_mod.slug("No. of functional  FTSCs (31.12.2020) ") == "no_of_functional_ftscs_31_12_2020_"


def test_collect_filters_and_builds_tables():
    items = collect_mod.collect(FakeClient(), ["Judiciary"], per_sector=10, pages=1, seed=1)
    assert [i["resource_id"] for i in items] == ["54ed318e-83a7-4763-82dc-be5aaaa466da", "y-years"]  # district table skipped
    t = items[0]["table"]
    assert t["columns"][1] == "State/UT" and t["rows"][2][1] == "Bihar"


def test_full_label_import_round_trip(tmp_path, monkeypatch):
    from openpyxl import load_workbook
    items = collect_mod.collect(FakeClient(), ["Judiciary"], per_sector=10, pages=1, seed=1)
    sheet = tmp_path / "to_label.xlsx"
    collect_mod.write_sheet(items, sheet)
    wb = load_workbook(sheet)
    ws = wb["label"]
    # annotators agree on both rows
    ws["G2"], ws["H2"], ws["I2"], ws["J2"] = "bar", "State/UT", "bar", "state/ut"
    ws["G3"], ws["H3"], ws["I3"], ws["J3"] = "line", "Year", "line", "Year"
    wb.save(sheet)
    (tmp_path / "data" / "knowledge_base").mkdir(parents=True)
    (tmp_path / "data" / "eval").mkdir(parents=True)
    monkeypatch.setattr(import_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["x", "--sheet", str(sheet)])
    assert import_mod.main() == 0
    kb = json.loads((tmp_path / "data/knowledge_base/ogd_api_examples.json").read_text())
    test = json.loads((tmp_path / "data/eval/ogd_api_test.json").read_text())
    assert kb["stats"]["chart_cohen_kappa"] == 1.0
    allx = kb["examples"] + test["examples"]
    assert len(allx) == 2 and {e["gold_x"] for e in allx} == {"State/UT", "Year"}
    # the importer's output loads as knowledge-base examples
    from pipeline import knowledge_base as kbmod
    monkeypatch.setattr(kbmod, "API_FILE", tmp_path / "data/knowledge_base/ogd_api_examples.json")
    loaded = kbmod._load_file(kbmod.API_FILE)
    assert all(e.profile is not None for e in loaded)


def test_cohen_kappa_and_split_are_stable():
    assert import_mod.cohen_kappa(["bar", "line", "bar", "line"], ["bar", "line", "bar", "line"]) == 1.0
    assert abs(import_mod.cohen_kappa(["bar", "bar", "line", "line"], ["bar", "line", "bar", "line"])) < 1e-9
    ids = [f"r{i}" for i in range(1000)]
    share = sum(import_mod.is_test(i) for i in ids) / 1000
    assert 0.35 < share < 0.45 and import_mod.is_test("abc") == import_mod.is_test("abc")
