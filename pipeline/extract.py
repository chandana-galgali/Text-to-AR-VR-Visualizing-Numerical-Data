"""Stage 1: free text -> structured table.

Three extractors share one interface (``extract(text) -> Extraction``):

* ``JSONExtractor``  - the user pasted JSON / CSV / a Markdown table.
* ``LLMExtractor``   - a local LLM through Ollama (default ``llama3.2``),
  constrained to a JSON schema, then *grounded*: every number in the
  returned table must occur in the input text, otherwise it is flagged as a
  possible hallucination.
* ``RuleExtractor``  - deterministic regex patterns for the common ways people
  write numbers in prose ("Python: 35", "35 students prefer Python",
  "42% in 2010").  Works offline and is the fallback when Ollama is not
  running.  It only handles single-series descriptions.

``HybridExtractor`` (the default) tries them in that order and keeps the
best-grounded result.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .jsonutil import lenient_loads
from .numbers import parse_number
from .ollama_client import OllamaClient, OllamaUnavailable
from .profile import is_temporal_value
from .table import Table, TableError, normalize, parse_delimited_text


@dataclass
class Extraction:
    table: Table
    method: str  # json | llm | rules
    grounding: float  # share of numeric cells found in the source text
    warnings: List[str] = field(default_factory=list)
    raw: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"method": self.method, "grounding": round(self.grounding, 3), "warnings": self.warnings,
                "table": self.table.to_dict()}


class ExtractionError(ValueError):
    pass


# ---------------------------------------------------------------- grounding
_NUM_IN_TEXT = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?")


def numbers_in_text(text: str) -> List[float]:
    out = []
    for m in _NUM_IN_TEXT.finditer(text or ""):
        v = parse_number(m.group(0))
        if v is not None:
            out.append(v)
    return out


def grounding_score(table: Table, text: str) -> Tuple[float, List[Any]]:
    """Fraction of numeric cells whose value appears in ``text``."""
    pool = numbers_in_text(text)
    cells, missing = 0, []
    for r in table.rows:
        for v in r:
            x = parse_number(v)
            if x is None or (isinstance(v, str) and is_temporal_value(v)):
                continue
            cells += 1
            if not any(abs(x - p) <= 1e-6 * max(1.0, abs(p)) for p in pool):
                missing.append(v)
    return (1.0 if cells == 0 else (cells - len(missing)) / cells), missing


# ---------------------------------------------------------------- JSON / CSV
class JSONExtractor:
    name = "json"

    def extract(self, text: str) -> Optional[Extraction]:
        s = (text or "").strip()
        if s[:1] in "[{":
            try:
                value, repairs = lenient_loads(s)
                table = normalize(value)
                return Extraction(table, "json", 1.0, [f"JSON input: {r}" for r in repairs])
            except (ValueError, TableError):
                return None
        t = parse_delimited_text(s)
        if t is not None and len(t.rows) >= 1:
            return Extraction(t, "json", 1.0, ["parsed pasted table"])
        return None


# ---------------------------------------------------------------- LLM
TABLE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "x_label": {"type": "string"},
        "y_label": {"type": "string"},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": ["string", "number", "null"]}}},
    },
    "required": ["columns", "rows"],
}

SYSTEM_PROMPT = """You convert a textual description of numerical data into ONE table.
Rules:
- Output only JSON with keys: title, x_label, y_label, columns, rows.
- The first column is the label/category/time period. Every other column is a numeric measure.
- One row per label. Keep labels exactly as written (e.g. "2019-20", "Maharashtra", "January").
- Copy numbers exactly as stated; never compute, round, convert units or invent values.
- Write numbers as plain JSON numbers without commas, currency symbols or % signs.
- Put the unit (%, Rs crore, tonnes, ...) in y_label, not in the cells.
- Do not add total, average or summary rows unless the text lists them as data points.
- Ignore sentences that are instructions (e.g. "convert this into a table")."""

FEW_SHOT_USER = "Sales of our shop: in 2021 we sold 1,200 units of tea and 800 of coffee; in 2022, 1,350 tea and 950 coffee."
FEW_SHOT_ASSISTANT = json.dumps({
    "title": "Units sold per year", "x_label": "Year", "y_label": "Units sold",
    "columns": ["Year", "Tea", "Coffee"], "rows": [["2021", 1200, 800], ["2022", 1350, 950]]})


class LLMExtractor:
    name = "llm"

    def __init__(self, client: Optional[OllamaClient] = None):
        self.client = client or OllamaClient()

    def extract(self, text: str) -> Extraction:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": FEW_SHOT_USER},
            {"role": "assistant", "content": FEW_SHOT_ASSISTANT},
            {"role": "user", "content": text},
        ]
        raw = self.client.chat_json(messages, TABLE_SCHEMA)
        try:
            value, repairs = lenient_loads(raw)
            table = normalize(value)
        except (ValueError, TableError) as exc:
            raise ExtractionError(f"LLM did not return a usable table ({exc}); raw output: {raw[:300]}") from exc
        if isinstance(value, dict):
            for k in ("x_label", "y_label"):
                if value.get(k):
                    table.meta[k] = str(value[k])
            table.title = str(value.get("title") or "")
        score, missing = grounding_score(table, text)
        warnings = [f"LLM output: {r}" for r in repairs]
        if missing:
            warnings.append(f"{len(missing)} value(s) not found in the text (possible hallucination): "
                            + ", ".join(map(str, missing[:5])))
        return Extraction(table, "llm", score, warnings, raw)


# ---------------------------------------------------------------- rules
_NUM = r"[-+]?\d+(?:,\d{2,3})*(?:\.\d+)?"
_MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)"
_PERIOD = (rf"(?:q[1-4]\s*fy\s*'?\s*(?:19|20)?\d{{2}}|(?:q[1-4]|fy)\s*'?\s*(?:19|20)?\d{{2}}|(?:19|20)\d{{2}}\s*[-–/]\s*\d{{2,4}}|(?:19|20)\d{{2}}(?:\s*q[1-4])?"
           rf"|{_MONTHS}(?:[\s\-']+(?:19|20)?\d{{2}})?|{_DAYS})")
_UNIT_WORDS = (r"(?:%|percent|per cent|units?|tonnes?|tons?|kg|kilograms?|mm|cm|km|kwh|crores?|lakhs?|"
               r"thousands?|millions?|billions?|rupees|rs\.?|visitors|students|people|customers|votes?|"
               r"medals?|schools?|cases|patients|users|respondents|employees|marks|points)")
_POPULATION = re.compile(rf"\b(?:survey(?:ed)?(?:\s+of|\s+among)?|asked|among|out of|of|total(?:ling)?|sample of|budget of)"
                         rf"\s+(?:rs\.?\s*|₹\s*)?({_NUM})\s+(?:\w+\s+)?(?:students|people|customers|respondents|individuals|"
                         rf"users|participants|employees|farmers|persons|households|months|years)?", re.IGNORECASE)
_STOP_LABEL = re.compile(r"^(?:and|the|a|an|of|in|by|at|for|to|with|were|was|is|are|it|they|then|also|respectively)\s+",
                         re.IGNORECASE)
_VERBS = (r"(?:are|is|were|support(?:s|ed)?|want(?:s|ed)?|need(?:s|ed)?|prefer(?:red|s)?|use[sd]?|chose|choose|like[sd]?|picked|selected|voted\s+for|practi[cs]e[sd]?|"
          r"follow(?:ed|s)?|reduce[sd]?|own(?:ed|s)?|travel(?:led|s)?\s+by|drive[s]?|walk(?:ed)?|opted\s+for|said)")

_P_COLON = re.compile(rf"(?P<label>[A-Za-z][A-Za-z0-9&/+().' -]{{0,40}}?|{_PERIOD})\s*(?::|=|–|—|\s-\s)\s*"
                      rf"(?:rs\.?\s*|₹\s*|\$\s*)?(?P<num>{_NUM})", re.IGNORECASE)
_P_VERB = re.compile(rf"(?P<num>{_NUM})\s*(?:%|percent)?\s*(?:[a-z]+\s+){{0,2}}?{_VERBS}\s+(?:the\s+|a\s+|their\s+)?"
                     rf"(?P<label>[A-Za-z][A-Za-z0-9+#&/ .'-]{{0,40}}?)(?=\s*(?:,|;|\.(?:\s|$)|\band\b|$))", re.IGNORECASE)
_P_VERB_SHORT = re.compile(rf"(?P<num>{_NUM})\s+(?:(?!by\b|for\b)[a-z]+\s+)?(?:by|for)\s+(?:the\s+|a\s+)?(?P<label>[A-Za-z][A-Za-z ]{{0,25}}?)(?=\s*(?:,|;|\.|\band\b|$))",
                           re.IGNORECASE)
_P_LABEL_NUM = re.compile(rf"(?P<label>[A-Za-z][A-Za-z0-9&/+().' -]{{0,40}}?)\s+(?:had|has|have|with|at|recorded|reported|"
                          rf"scored|got|is|was|of)?\s*(?:rs\.?\s*|₹\s*|\$\s*)?(?P<num>{_NUM})(?!\d|\.\d)\s*(?:{_UNIT_WORDS})?",
                          re.IGNORECASE)
_P_NUM_IN_PERIOD = re.compile(rf"(?P<num>{_NUM})\s*(?:(?:°\s*[cf]|{_UNIT_WORDS}|(?!and\b|then\b|in\b|on\b)[a-z]+)"
                              rf"(?:\s+(?!and\b|then\b|in\b|on\b)\w+)?)?\s+(?:in|on|during|for|by)\s+(?P<label>{_PERIOD})\b",
                              re.IGNORECASE)
_P_PERIOD_THEN_NUM = re.compile(rf"\b(?:in|during|for)?\s*(?P<label>{_PERIOD})\b[^.;]{{0,40}}?\b(?:was|were|is|at|of|had|reached|"
                                rf"recorded|stood at|saw)\s+(?:rs\.?\s*|₹\s*)?(?P<num>{_NUM})", re.IGNORECASE)


_BOUNDARY = {"were", "was", "are", "is", "in", "of", "by", "for", "with", "from", "to", "on", "the", "and", "as",
             "follows", "had", "has", "have", "scored", "recorded", "got", "be", "each", "per", "like"}


def _clean_label(label: str, trim_context: bool = False) -> str:
    label = label.strip(" .,:;-–—'\"")
    if trim_context and not re.fullmatch(_PERIOD, label, re.I):
        words = label.split()
        cut = max((i for i, w in enumerate(words) if w.lower().strip(",:") in _BOUNDARY), default=-1)
        if 0 <= cut < len(words) - 1:
            label = " ".join(words[cut + 1:])
        if " - " in label:
            label = label.rsplit(" - ", 1)[1]
    prev = None
    while prev != label:
        prev = label
        label = _STOP_LABEL.sub("", label).strip()
    label = re.sub(r"^(?:\w+\s+)*?(?:as follows|follows|were|was|are|is|results?|responses?)\s*:?\s*", "", label,
                   flags=re.IGNORECASE) if re.search(r"\b(?:as follows|results?|responses?|were|was)\b", label, re.I) else label
    return label.strip(" .,:;-–—")


class RuleExtractor:
    name = "rules"

    def extract(self, text: str) -> Extraction:
        text = text or ""
        body = self._strip_instructions(text)
        excluded = {m.start(1) for m in _POPULATION.finditer(body)}
        candidates = []
        for family, patterns in (
            ("temporal", [_P_COLON, _P_LABEL_NUM]),
            ("temporal", [_P_PERIOD_THEN_NUM]),
            ("temporal", [_P_NUM_IN_PERIOD]),
            ("verb", [_P_VERB, _P_VERB_SHORT]),
            ("colon", [_P_COLON]),
            ("label-number", [_P_LABEL_NUM]),
        ):
            pairs = self._collect(body, patterns, excluded, temporal_only=(family == "temporal"))
            if len(pairs) >= 2:
                candidates.append((family, pairs))
        if not candidates:
            raise ExtractionError("could not find at least two label/number pairs in the text")
        # prefer the family that explains the most numbers; ties -> earlier family
        family, pairs = max(candidates, key=lambda c: len(c[1]))
        x_label = "Period" if all(is_temporal_value(lbl) or re.fullmatch(_PERIOD, lbl, re.I) for lbl, _ in pairs) \
            else "Category"
        y_label = self._guess_y_label(body)
        table = Table([x_label, y_label], [[lbl, val] for lbl, val in pairs], meta={"x_label": x_label, "y_label": y_label})
        table.title = self._guess_title(body)
        score, _missing = grounding_score(table, text)
        return Extraction(table, "rules", score, [f"rule-based extraction ({family} pattern)"])

    @staticmethod
    def _strip_instructions(text: str) -> str:
        sentences = re.split(r"(?<=[.!?])\s+", text.strip())
        keep = [s for s in sentences if not re.search(
            r"\b(convert|give me|show (?:me )?(?:this|the following)|plot|visuali[sz]e|draw|make a|create a)\b", s, re.I)
            or re.search(r"\d", re.sub(r"\b(json|3d|2d)\b", "", s, flags=re.I)) and re.search(r":", s)]
        return " ".join(keep) if keep else text

    def _collect(self, body: str, patterns, excluded, temporal_only: bool) -> List[Tuple[str, float]]:
        found: Dict[int, Tuple[str, float]] = {}
        for pat in patterns:
            for m in self._scan(pat, body):
                start = m.start("num")
                if start in excluded or start in found:
                    continue
                label = _clean_label(m.group("label"), trim_context=pat in (_P_LABEL_NUM, _P_COLON))
                num_txt = m.group("num")
                if not label or not re.search(r"[A-Za-z0-9]", label):
                    continue
                is_period = bool(re.fullmatch(_PERIOD, label, re.I))
                if temporal_only and not is_period:
                    continue
                if not temporal_only and is_period and re.fullmatch(r"(19|20)\d{2}", label) is None and pat is _P_LABEL_NUM:
                    continue
                if re.fullmatch(r"(19|20)\d{2}", num_txt.replace(",", "")) and not temporal_only:
                    continue  # a year is a label, not a value
                if re.fullmatch(r"(19|20)\d{2}", num_txt.replace(",", "")) and temporal_only:
                    continue
                if re.search(r"\d", label) and not is_period:
                    continue
                if len(label.split()) > 6:
                    continue
                val = parse_number(num_txt)
                if val is None:
                    continue
                found[start] = (label, val)
        pairs = [found[k] for k in sorted(found)]
        # one value per label (first mention wins)
        seen, out = set(), []
        for lbl, val in pairs:
            key = lbl.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append((lbl, val))
        return out

    @staticmethod
    def _guess_title(text: str) -> str:
        head = re.split(r"[:.]|\b(?:as follows|were|was)\b", text, maxsplit=1)[0].strip()
        head = re.sub(r"^(?:i|we)\s+\w+\s+", "", head, flags=re.I)  # "I conducted a survey ..." -> "a survey ..."
        head = re.sub(r"\s+", " ", head)
        m = re.search(r",\s*\d|\s+(?:in|during|for|from)\s+(?:19|20)\d{2}\b", head)  # "..., 90 travel by metro" -> stop before the data
        if m and m.start() >= 12:
            head = head[: m.start()]
        head = head.strip(" ,;-")
        if not head or re.search(r"\d{2,}", head) and len(head) < 8:
            return ""
        return (head[:1].upper() + head[1:])[:80]

    @staticmethod
    def _scan(pat, body):
        """Like ``finditer`` but restarts inside a match whose number is a year,
        so "recognised: 2018: 8,600" still yields ("2018", 8600)."""
        pos = 0
        while pos <= len(body):
            m = pat.search(body, pos)
            if not m:
                return
            yield m
            num_start = m.start("num")
            if re.fullmatch(r"(19|20)\d{2}", m.group("num")) and num_start > m.start():
                pos = num_start
            else:
                pos = max(m.end(), m.start() + 1)

    @staticmethod
    def _guess_y_label(text: str) -> str:
        m = re.search(r"\((?:in\s+)?([^()]{1,30})\)", text)
        unit = m.group(1).strip() if m and not re.search(r"\d{3,}", m.group(1)) else ""
        if not unit and "%" in text:
            unit = "%"
        return f"Value ({unit})" if unit else "Value"


# ---------------------------------------------------------------- hybrid
class HybridExtractor:
    """JSON/CSV passthrough, then LLM (if reachable), then rules."""

    def __init__(self, use_llm: bool = True, client: Optional[OllamaClient] = None):
        self.use_llm = use_llm
        self.llm = LLMExtractor(client) if use_llm else None
        self.rules = RuleExtractor()

    def extract(self, text: str) -> Extraction:
        if not (text or "").strip():
            raise ExtractionError("empty input")
        direct = JSONExtractor().extract(text)
        if direct is not None:
            return direct
        errors: List[str] = []
        llm_result: Optional[Extraction] = None
        if self.llm is not None:
            try:
                llm_result = self.llm.extract(text)
            except (OllamaUnavailable, ExtractionError) as exc:
                errors.append(str(exc))
        rule_result: Optional[Extraction] = None
        if llm_result is None or llm_result.grounding < 0.75:
            try:
                rule_result = self.rules.extract(text)
            except ExtractionError as exc:
                errors.append(str(exc))
        if llm_result and (rule_result is None or llm_result.grounding >= rule_result.grounding):
            return llm_result
        if rule_result:
            if llm_result:
                rule_result.warnings.append(
                    f"LLM table was poorly grounded ({llm_result.grounding:.0%}); used rule-based extraction")
            elif self.llm is not None:
                rule_result.warnings.append("LLM unavailable; used rule-based extraction (" + errors[0][:120] + ")")
            return rule_result
        raise ExtractionError("; ".join(errors) or "no table found")
