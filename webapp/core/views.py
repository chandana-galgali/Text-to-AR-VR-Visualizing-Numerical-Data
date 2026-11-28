"""HTTP layer: a thin wrapper around the framework-independent pipeline.

Pages
  GET  /                      text input page
  GET  /viz/<id>/             AR / VR / desktop viewer for a saved chart
JSON API (usable by any client: the WebXR viewer, scripts, native apps)
  POST /api/analyze/          {"text": "...", "chart_type": "auto|bar|line"} -> {"id", "url", "spec"}
  GET  /api/visualizations/<id>/   -> spec
  PUT  /api/visualizations/<id>/   edited spec (title, chart_type, x, series) -> spec
  GET  /api/visualizations/latest/ -> newest spec (handy for headsets)
  GET  /api/export/latest/    most recently created/edited chart as flat, null-free JSON
  GET  /api/export/<id>/      same for one chart
  GET  /api/health/           pipeline + LLM status
"""
from __future__ import annotations

import json
import logging
import threading

from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods

from pipeline import PipelineError, TextToChartPipeline
from pipeline.ollama_client import make_llm_client
from pipeline.spec import validate_spec

from .models import Visualization

log = logging.getLogger(__name__)
MAX_TEXT = 20_000
_pipeline = None
_lock = threading.Lock()

EXAMPLES = [  # (short label shown on the chip, full text put in the box)
    ("Wheat yield by year", "The wheat yield of our farm in 2010 was 42%, in 2011 it was 47%, in 2012 it was 45%, in 2013 it was 51% and in 2014 it was 55%."),
    ("Favourite languages survey", "I conducted a survey among 100 students to find out their favorite programming language. 35 students prefer Python, 25 prefer Java, 20 prefer C++, 10 prefer JavaScript and 10 prefer Go."),
    ("Schools by state", "State-wise number of functional Eklavya Model Residential Schools: Chhattisgarh 74, Madhya Pradesh 36, Gujarat 34, Odisha 32, Rajasthan 30, Andhra Pradesh 28, Telangana 23."),
    ("EMRS enrolment 2019-24", "Student enrolment in EMRSs was 73,391 in 2019-20, 90,520 in 2020-21, 1,05,463 in 2021-22, 1,13,275 in 2022-23 and 1,23,841 in 2023-24."),
    ("NTA fee income", "Fee income of the National Testing Agency (Rs crore): 101.51 in 2018-19, 488.08 in 2019-20, 494.46 in 2020-21, 490.35 in 2021-22, 873.2 in 2022-23 and 1065.38 in 2023-24."),
]


def get_pipeline() -> TextToChartPipeline:
    global _pipeline
    with _lock:
        if _pipeline is None:
            _pipeline = TextToChartPipeline()
        return _pipeline


def _json_body(request: HttpRequest) -> dict:
    if request.content_type == "application/json":
        try:
            body = json.loads(request.body or b"{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc
        if not isinstance(body, dict):
            raise ValueError("JSON body must be an object")
        return body
    return request.POST.dict()


def _error(msg: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": msg}, status=status)


# --------------------------------------------------------------------------- pages
@ensure_csrf_cookie
def index(request):
    recent = Visualization.objects.all()[:8]
    return render(request, "core/index.html", {"examples": EXAMPLES, "recent": recent})


@ensure_csrf_cookie
def viewer(request, pk: int):
    viz = get_object_or_404(Visualization, pk=pk)
    return render(request, "core/viewer.html", {
        "viz": viz, "spec": viz.spec,
        "save_url": reverse("api_visualization", args=[viz.pk]),
    })


# --------------------------------------------------------------------------- API
@csrf_exempt  # JSON-only (see below), so cross-site form posts are impossible
@require_http_methods(["POST"])
def api_analyze(request):
    if request.content_type != "application/json":
        return _error('send {"text": "..."} as application/json', 415)
    try:
        body = _json_body(request)
    except ValueError as exc:
        return _error(str(exc))
    text = str(body.get("text", "")).strip()
    if not text:
        return _error("Please enter a description of your numbers.")
    if len(text) > MAX_TEXT:
        return _error(f"Text is too long (max {MAX_TEXT} characters).")
    override = str(body.get("chart_type", "auto")).lower()
    override = override if override in ("bar", "line") else None
    try:
        spec = get_pipeline().run(text, chart_override=override)
    except PipelineError as exc:
        return _error(str(exc), 422)
    except Exception as exc:  # noqa: BLE001 - never leak a stack trace to the page
        log.exception("pipeline failed")
        return _error(f"Unexpected error: {exc}", 500)
    viz = Visualization.objects.create(
        input_text=text, spec=spec, chart_type=spec["chart_type"],
        recommended_chart_type=spec["recommendation"].get("chart_type", spec["chart_type"]),
        extraction_method=spec["extraction"].get("method", ""))
    return JsonResponse({"id": viz.pk, "url": reverse("viewer", args=[viz.pk]), "spec": spec}, status=201)


@csrf_exempt  # JSON-only: browsers cannot send application/json cross-site without a CORS preflight
@require_http_methods(["GET", "PUT", "PATCH"])
def api_visualization(request, pk: int):
    viz = get_object_or_404(Visualization, pk=pk)
    if request.method == "GET":
        return JsonResponse({"id": viz.pk, **viz.spec})
    if request.content_type != "application/json":
        return _error("send the edited chart as application/json", 415)
    try:
        body = _json_body(request)
    except ValueError as exc:
        return _error(str(exc))
    spec = dict(viz.spec)
    if "title" in body:
        spec["title"] = str(body["title"])[:200]
    if "chart_type" in body:
        spec["chart_type"] = str(body["chart_type"]).lower()
    if "x" in body and isinstance(body["x"], dict) and isinstance(body["x"].get("values"), list):
        spec["x"] = {**spec.get("x", {}), "values": [str(v) for v in body["x"]["values"]]}
    if "series" in body:
        series = body["series"]
        if not isinstance(series, list):
            return _error("series must be a list")
        clean = []
        for s in series:
            if not isinstance(s, dict) or not isinstance(s.get("values"), list):
                return _error("each series needs a name and a list of values")
            vals = []
            for v in s["values"]:
                if v is None:
                    vals.append(None)
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(float(v))
                else:
                    return _error(f"series values must be numbers or null, got {v!r}")
            clean.append({"name": str(s.get("name", "Series"))[:120], "values": vals})
        spec["series"] = clean
        spec["y"] = {**spec.get("y", {}), "fields": [s["name"] for s in clean]}
    problems = validate_spec(spec)
    if problems:
        return _error("; ".join(problems))
    spec["edited"] = True
    viz.spec = spec
    viz.chart_type = spec["chart_type"]
    viz.save()
    return JsonResponse({"id": viz.pk, **spec})


@require_GET
def api_latest(request):
    viz = Visualization.objects.first()
    if viz is None:
        return _error("no visualizations yet", 404)
    return JsonResponse({"id": viz.pk, **viz.spec})


def _flat_payload(viz: Visualization) -> dict:
    """Flat, null-free shape for simple JSON parsers (game engines, spreadsheets): no nested dicts, no nulls."""
    spec = viz.spec
    return {
        "id": viz.pk, "title": spec.get("title", ""), "chart_type": spec.get("chart_type", "bar"),
        "x_label": spec.get("x", {}).get("label", ""), "y_label": spec.get("y", {}).get("label", ""),
        "labels": [str(v) for v in spec.get("x", {}).get("values", [])],
        "series": [{"name": s["name"], "values": [0.0 if v is None else float(v) for v in s["values"]],
                    "missing": [v is None for v in s["values"]]} for s in spec.get("series", [])],
        "updated": viz.updated_at.isoformat(),
    }


@require_GET
def api_export(request, pk: int):
    return JsonResponse(_flat_payload(get_object_or_404(Visualization, pk=pk)))


@require_GET
def api_export_latest(request):
    viz = Visualization.objects.order_by("-updated_at").first()
    if viz is None:
        return _error("no visualizations yet", 404)
    return JsonResponse(_flat_payload(viz))


@require_GET
def api_health(request):
    pipe = get_pipeline()
    client = pipe.client
    up = client.available()
    provider = "ollama" if type(client).__name__ == "OllamaClient" else "openai-compatible"
    return JsonResponse({
        "ok": True, "llm": {"host": client.host, "reachable": up, "model": client.model, "provider": provider,
                               "error": "" if up else getattr(client, "last_error", "")},
        "extraction": "llm with rule fallback" if (pipe.use_llm and up) else "rules (offline)",
        "rag_mode": pipe.rag_mode, "retrieval": pipe.recommender.retriever.encoder,
        "knowledge_base_examples": len(pipe.recommender.examples),
    })
