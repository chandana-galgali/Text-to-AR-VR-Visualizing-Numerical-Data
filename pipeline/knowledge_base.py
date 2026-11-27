"""The retrieval knowledge base: OGD tables with their human-chosen chart.

Each example stores the original description, the table, the chart type the
team chose (bar or line), the axis labels and a structural *profile* (is X
time? how many series / points? was the table pivoted?) that is recomputed
with the same code used at inference time.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from .cues import read_cues
from .profile import AxisMapping, AxisMappingError, map_axes
from .table import Table

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "knowledge_base"
OGD_FILE = DATA_DIR / "ogd_examples.json"              # the original 48 hand-collected OGD tables
API_FILE = DATA_DIR / "ogd_api_examples.json"          # labelled tables from the OGD API (train split only)


@dataclass
class Profile:
    x_kind: str
    n_points: int
    n_series: int
    orientation: str
    trend_cues: int
    compare_cues: int
    explicit_chart: Optional[str]

    def vector(self) -> List[float]:
        return [
            1.0 if self.x_kind == "temporal" else 0.0,
            1.0 if self.orientation == "pivoted" else 0.0,
            min(self.n_series, 5) / 5.0,
            math.log(max(self.n_points, 1)) / math.log(60),
        ]

    def tokens(self) -> List[str]:
        size = "few" if self.n_points <= 6 else ("some" if self.n_points <= 15 else "many")
        series = "single" if self.n_series == 1 else ("multi" if self.n_series <= 4 else "lots")
        return [f"__x_{self.x_kind}", f"__points_{size}", f"__series_{series}", f"__orient_{self.orientation}"]

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


def build_profile(mapping: AxisMapping, text: str = "") -> Profile:
    cues = read_cues(text)
    return Profile(
        x_kind=mapping.x_kind,
        n_points=mapping.n_points,
        n_series=mapping.n_series,
        orientation=mapping.orientation,
        trend_cues=cues.trend,
        compare_cues=cues.compare,
        explicit_chart=cues.explicit_chart,
    )


@dataclass
class Example:
    id: str
    description: str
    chart_type: str
    table: Table
    x_axis_label: str = ""
    y_axis_label: str = ""
    source: str = ""
    gold_x: Optional[str] = None
    mapping: Optional[AxisMapping] = None
    profile: Optional[Profile] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def doc_text(self) -> str:
        cols = " ".join(self.table.columns)
        toks = " ".join(self.profile.tokens()) if self.profile else ""
        return f"{self.description} {cols} {self.x_axis_label} {self.y_axis_label} {toks}"

    def summary(self, max_len: int = 160) -> str:
        d = self.description.strip().replace("\n", " ")
        return d if len(d) <= max_len else d[: max_len - 1] + "…"


def _load_file(path: Path) -> List[Example]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for e in data.get("examples", []):
        table = Table(e["table"]["columns"], e["table"]["rows"], e["table"].get("title", ""))
        ex = Example(id=e["id"], description=e.get("description", ""), chart_type=e["chart_type"].lower(),
                     table=table, x_axis_label=e.get("x_axis_label", ""), y_axis_label=e.get("y_axis_label", ""),
                     source=e.get("source", ""), gold_x=e.get("gold_x"),
                     extra={k: v for k, v in e.items() if k in ("row", "annotation_note", "json_repairs", "scale")})
        try:
            ex.mapping = map_axes(table, ex.description)
            ex.profile = build_profile(ex.mapping, ex.description)
        except AxisMappingError as exc:
            ex.extra["mapping_error"] = str(exc)
        out.append(ex)
    return out


@lru_cache(maxsize=2)
def load_examples() -> tuple:
    """All retrieval examples: the original OGD sheet plus labelled API tables (train split)."""
    examples = _load_file(OGD_FILE) + _load_file(API_FILE)
    return tuple(e for e in examples if e.profile is not None)
