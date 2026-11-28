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


class FlakyClient(FakeClient):
    """'All' always times out; other sectors work."""

    def list_resources(self, sector, offset, limit=100):
        if sector == "All":
            raise RuntimeError("OGD API failed for /lists: The read operation timed out")
        return super().list_resources(sector, offset, limit)


def test_failing_sector_is_skipped_and_runs_resume():
    items = collect_mod.collect(FlakyClient(), ["All", "Judiciary"], per_sector=10, pages=1, seed=1)
    assert len(items) == 2 and all(i["sector"] == "Judiciary" for i in items)
    saved = []
    again = collect_mod.collect(FakeClient(), ["Judiciary"], per_sector=2, pages=1, seed=1, existing=items,
                                on_progress=saved.append)
    assert len(again) == 2 and not saved  # quota already met -> nothing re-downloaded


def test_client_sends_browser_user_agent():
    assert "Mozilla" in collect_mod.HEADERS["User-Agent"]


def test_columns_without_names_do_not_crash():
    res = {"total": 3, "field": [{"name": None, "id": "state", "type": "keyword"}, {"name": "Value", "type": "double"}],
           "records": [{"state": s, "value": v} for s, v in [("Goa", 1), ("Bihar", 2), ("Assam", 3)]]}
    t = collect_mod.to_table(res)
    assert t is not None and t["columns"] == ["state", "Value"]
    assert collect_mod.slug(None) == ""


def test_time_series_detection():
    years = {"columns": ["Year", "Production"], "rows": [[f"201{i}-1{i + 1}", 10 + i] for i in range(5)]}
    states = {"columns": ["State", "2015-16", "2016-17", "2017-18", "2018-19"],
              "rows": [[s, 1, 2, 3, 4] for s in ("Goa", "Bihar", "Assam", "Kerala")]}
    wide_one_row = {"columns": ["Item", "2015", "2016", "2017", "2018"], "rows": [["All India", 1, 2, 3, 4],
                                                                               ["Exports", 2, 3, 4, 5]]}
    assert collect_mod.is_time_series(years)
    assert not collect_mod.is_time_series(states)          # one row per state -> X is the state
    assert collect_mod.is_time_series(wide_one_row)        # periods in the headers, few rows
    assert collect_mod.TS_TITLE.search("Year-wise Production of Wool from 2010 to 2015")
    assert collect_mod.TS_EXCLUDE.search("State/UT-wise Crime against Women from 2014 to 2016")


def test_time_series_pool_has_its_own_quota():
    existing = collect_mod.collect(FakeClient(), ["Judiciary"], per_sector=1, pages=1, seed=1)
    assert len(existing) == 1 and existing[0]["pool"] == "general"
    items = collect_mod.collect(FakeClient(), ["Judiciary"], per_sector=1, pages=1, seed=1,
                                existing=existing, time_series=True)
    added = [i for i in items if i.get("pool") == "time-series"]
    assert [i["resource_id"] for i in added] == ["y-years"]  # the state-wise FTSC table is not a time series


def test_near_duplicate_tables_share_a_split():
    items = [{"id": "a", "title": "Range-wise Performance of Public Facilities for C-Section deliveries of Assam 2019"},
             {"id": "b", "title": "Range-wise Performance of Public Facilities for C-Section deliveries of Tamil Nadu 2020"},
             {"id": "c", "title": "State-wise Number of Teachers in Universities"}]
    fam = import_mod.families(items)
    assert fam["a"] == fam["b"] != fam["c"]


def test_class_balanced_retrieval_vote():
    from pipeline.recommender import class_weights, retrieval_scores
    from types import SimpleNamespace as NS
    exs = [NS(chart_type="bar")] * 30 + [NS(chart_type="line")] * 10
    w = class_weights(exs)
    assert abs(w["bar"] * 30 - w["line"] * 10) < 1e-9   # each class gets the same total vote
    nb = [NS(example=NS(chart_type="bar"), similarity=0.5)] * 3 + [NS(example=NS(chart_type="line"), similarity=0.5)] * 2
    assert retrieval_scores(nb)["bar"] > 0.5            # raw vote: majority class wins
    assert retrieval_scores(nb, w)["line"] > 0.5        # balanced: 2 line neighbours outweigh 3 bar ones
