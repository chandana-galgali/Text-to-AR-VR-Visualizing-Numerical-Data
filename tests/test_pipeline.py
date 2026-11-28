"""Unit and integration tests for the framework-independent pipeline.

Run from the repository root:  python -m pytest -q
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import PipelineError, TextToChartPipeline  # noqa: E402
from pipeline.extract import HybridExtractor, JSONExtractor, RuleExtractor, grounding_score  # noqa: E402
from pipeline.jsonutil import lenient_loads  # noqa: E402
from pipeline.knowledge_base import load_examples  # noqa: E402
from pipeline.numbers import parse_number  # noqa: E402
from pipeline.ollama_client import OllamaClient  # noqa: E402
from pipeline.profile import is_temporal_value, map_axes  # noqa: E402
from pipeline.spec import validate_spec  # noqa: E402
from pipeline.table import Table, normalize, parse_delimited_text  # noqa: E402


@pytest.fixture(scope="module")
def pipe():
    # Point at a port nothing listens on so the test never depends on a local Ollama.
    return TextToChartPipeline(use_llm=False, client=OllamaClient(host="http://127.0.0.1:9"))


# ------------------------------------------------------------------ numbers / json
@pytest.mark.parametrize("raw,expected", [
    ("1,23,841", 123841.0), ("Rs. 1,065.38", 1065.38), ("45%", 45.0), ("NR", None), ("-", None),
    (float("nan"), None), (12, 12.0), ("2019-20", None), ("abc", None), ("₹ 500", 500.0),
])
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


def test_lenient_json_repairs():
    value, repairs = lenient_loads('```json\n[{"a": 1,},\n  ...\n {"a": 2}]\n```')
    assert value == [{"a": 1}, {"a": 2}]
    assert repairs
    truncated = '[{"x": "A", "v": 1}, {"x": "B", "v": 2}, {"x": "C", "v'
    value, repairs = lenient_loads(truncated)
    assert [r["x"] for r in value] == ["A", "B"]
    with pytest.raises(ValueError):
        lenient_loads("no json here")


# ------------------------------------------------------------------ tables
def test_normalize_shapes():
    assert normalize([{"a": 1, "b": 2}, {"a": 3, "b": 4}]).rows == [[1, 2], [3, 4]]
    assert normalize({"Python": 35, "Java": 25}).columns == ["Category", "Value"]
    assert normalize({"Year": ["2020", "2021"], "Yield": [1, 2]}).rows == [["2020", 1], ["2021", 2]]
    t = normalize({"columns": ["x", "y"], "rows": [["a", 1]], "y_label": "Units"})
    assert t.meta["y_label"] == "Units"
    assert normalize([["x", "y"], ["a", 1]]).columns == ["x", "y"]


def test_parse_pasted_tables():
    md = "| Year | Sales |\n|---|---|\n| 2021 | 10 |\n| 2022 | 12 |"
    assert parse_delimited_text(md).rows == [["2021", "10"], ["2022", "12"]]
    assert parse_delimited_text("Year,Sales\n2021,10\n2022,12").columns == ["Year", "Sales"]
    assert parse_delimited_text("Just a sentence, with a comma.") is None


# ------------------------------------------------------------------ axis mapping
def test_temporal_values():
    for v in ("2019-20", "2011", 2011, "Apr-13", "January", "Q1 2024", "Monday", "2018-19 (till 14.12.2018)"):
        assert is_temporal_value(v), v
    for v in ("Kerala", "Python", 35, "1.5"):
        assert not is_temporal_value(v), v


def test_map_axes_drops_ids_totals_and_picks_time():
    t = Table(["Sl. No.", "Year", "Enrolment"], [["1", "2019-20", 10], ["2", "2020-21", 12], ["Total", "Total", 22]])
    m = map_axes(t, "Year-wise enrolment")
    assert m.x_field == "Year" and m.x_kind == "temporal"
    assert m.x_values == ["2019-20", "2020-21"]
    assert m.y_fields == ["Enrolment"]
    assert "Total" in " ".join(m.dropped_rows)


def test_map_axes_pivots_wide_year_tables():
    t = Table(["Country", "2011", "2012", "2013", "2014", "2015"],
              [["A", 1, 2, 3, 4, 5], ["B", 2, 3, 4, 5, 6], ["Total", 3, 5, 7, 9, 11]])
    m = map_axes(t, "")
    assert m.orientation == "pivoted" and m.x_values == ["2011", "2012", "2013", "2014", "2015"]
    assert [s.name for s in m.series] == ["A", "B"]


def test_map_axes_wise_cue_keeps_states_on_x():
    t = Table(["State", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25"],
              [["Kerala", 1, 2, 3, 4, 5], ["Goa", 1, 1, 1, 1, 1]])
    m = map_axes(t, "State-wise funds released")
    assert m.orientation == "long" and m.x_field == "State"


def test_map_axes_requires_numbers():
    with pytest.raises(ValueError):
        map_axes(Table(["a", "b"], [["x", "y"], ["z", "w"]]))


# ------------------------------------------------------------------ extraction
def test_rule_extractor_patterns():
    e = RuleExtractor().extract("35 students prefer Python, 25 prefer Java, 20 prefer C++, 10 prefer JavaScript.")
    assert [r[0] for r in e.table.rows] == ["Python", "Java", "C++", "JavaScript"]
    e = RuleExtractor().extract("The yield in 2010 was 42%, in 2011 it was 47% and in 2012 it was 45%.")
    assert e.table.rows == [["2010", 42.0], ["2011", 47.0], ["2012", 45.0]]
    e = RuleExtractor().extract("Enrolment: 73,391 in 2019-20, 90,520 in 2020-21 and 1,05,463 in 2021-22.")
    assert [r[1] for r in e.table.rows] == [73391.0, 90520.0, 105463.0]


def test_survey_population_is_not_a_data_point():
    e = RuleExtractor().extract("A survey of 60 customers: 25 prefer Amazon, 15 prefer Flipkart, 20 prefer Myntra.")
    assert 60.0 not in [r[1] for r in e.table.rows]


def test_grounding_flags_invented_numbers():
    t = Table(["x", "y"], [["a", 10], ["b", 999]])
    score, missing = grounding_score(t, "a was 10 and b was 20")
    assert score == 0.5 and missing == [999]


def test_json_passthrough_and_fallback_without_ollama():
    assert JSONExtractor().extract('[{"x": "a", "y": 1}, {"x": "b", "y": 2}]').method == "json"
    hy = HybridExtractor(use_llm=True, client=OllamaClient(host="http://127.0.0.1:9", timeout=1))
    e = hy.extract("Red: 14, Blue: 19, Green: 11")
    assert e.method == "rules" and any("LLM unavailable" in w for w in e.warnings)


class FakeClient(OllamaClient):
    """Stands in for Ollama so the LLM code path is exercised in tests."""

    def __init__(self, reply):
        super().__init__(host="http://fake")
        self.reply = reply

    def chat_json(self, messages, schema=None):
        return self.reply


def test_llm_extractor_path_with_fake_model():
    reply = json.dumps({"title": "Yield", "x_label": "Year", "y_label": "Yield (%)",
                        "columns": ["Year", "Yield"], "rows": [["2010", 42], ["2011", 47]]})
    e = HybridExtractor(client=FakeClient(reply)).extract("Yield was 42% in 2010 and 47% in 2011.")
    assert e.method == "llm" and e.grounding == 1.0 and e.table.meta["y_label"] == "Yield (%)"


def test_hallucinating_llm_falls_back_to_rules():
    reply = json.dumps({"columns": ["Year", "Yield"], "rows": [["2010", 50], ["2011", 60]]})
    e = HybridExtractor(client=FakeClient(reply)).extract("Yield was 42% in 2010 and 47% in 2011.")
    assert e.method == "rules" and e.table.rows == [["2010", 42.0], ["2011", 47.0]]


# ------------------------------------------------------------------ knowledge base / RAG
def test_knowledge_base_loads_all_ogd_rows():
    ex = load_examples()
    ogd = [e for e in ex if e.id.startswith("ogd-")]
    assert len(ogd) == 48
    assert {e.chart_type for e in ex} == {"bar", "line"}


@pytest.mark.parametrize("text,chart,kind", [
    ("Wheat yield was 42% in 2010, 47% in 2011, 45% in 2012 and 51% in 2013.", "line", "temporal"),
    ("Number of schools by state: Kerala 40, Goa 12, Punjab 33, Bihar 51.", "bar", "categorical"),
    ("A survey of 100 students: 50 prefer tea, 30 prefer coffee and 20 prefer juice.", "bar", "categorical"),
    ("Show this as a bar chart: 2019: 10, 2020: 12, 2021: 15, 2022: 11", "bar", "temporal"),
])
def test_end_to_end(pipe, text, chart, kind):
    spec = pipe.run(text)
    assert spec["chart_type"] == chart and spec["x"]["kind"] == kind
    assert validate_spec(spec) == []
    assert spec["recommendation"]["neighbors"], "retrieval must return examples"


def test_pie_requests_are_answered_with_bar_or_line(pipe):
    spec = pipe.run("Make a pie chart: Tea 50, Coffee 30, Juice 20.")
    assert spec["chart_type"] == "bar"
    assert any("not supported" in r for r in spec["recommendation"]["reasons"])
    assert validate_spec({**spec, "chart_type": "pie"})


def test_from_table_and_override(pipe):
    spec = pipe.from_table([{"City": "Pune", "Rain": 700}, {"City": "Goa", "Rain": 2900}], "", chart_override="line")
    assert spec["chart_type"] == "line"


def test_unusable_text_raises(pipe):
    with pytest.raises(PipelineError):
        pipe.run("hello there, no numbers at all")


def test_large_tables_are_truncated_for_rendering(pipe):
    rows = [{"State": f"S{i:02d}", "Value": i} for i in range(1, 51)]
    spec = pipe.from_table(rows, "")
    assert len(spec["x"]["values"]) == 30 and spec["truncated"]["points"] == 20


def test_hosted_llm_client(monkeypatch):
    from pipeline.ollama_client import OpenAICompatClient, make_llm_client
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "test")
    c = make_llm_client()
    assert isinstance(c, OpenAICompatClient) and c.host.startswith("https://api.groq.com")
    sent = {}

    def fake_post(path, payload):
        sent.update(path=path, payload=payload)
        return {"choices": [{"message": {"content": '{"columns": ["x", "y"], "rows": [["a", 1]]}'}}]}

    monkeypatch.setattr(c, "_post", fake_post)
    out = c.chat_json([{"role": "user", "content": "hi"}], {"type": "object"})
    assert json.loads(out)["columns"] == ["x", "y"]
    assert sent["path"] == "/chat/completions" and sent["payload"]["response_format"] == {"type": "json_object"}
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert type(make_llm_client()).__name__ == "OllamaClient"
