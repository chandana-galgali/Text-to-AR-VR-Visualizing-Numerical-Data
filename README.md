# 👓 Text to AR/VR: Generating AR/VR Visualizations from Textual Descriptions of Numerical Data

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Django](https://img.shields.io/badge/Django-5.2-green)
![WebXR](https://img.shields.io/badge/WebXR-VR%20%2B%20AR-purple)
![three.js](https://img.shields.io/badge/three.js-0.160-black)

Describe some numbers in plain English, for example *"the wheat yield was 42% in 2010, 47% in 2011 …"*. The system then:

1. **LLM (text → table).** A local LLM (Llama 3.2 via Ollama) turns the text into a table. Every number it returns is checked against your text, so invented values get caught.
2. **RAG (table → chart).** A retrieval-augmented recommender picks a **bar or line chart** and maps the **X and Y axes**. It retrieves similar charts from a knowledge base of 48 tables from India's Open Government Data platform (data.gov.in).
3. **AR / VR (chart → space).** The chart opens as an interactive 3D scene you can explore **on a laptop, in VR (WebXR headset or emulator) or in AR (Android phone, or a webcam overlay on a laptop)**. You can edit values, filter, zoom and inspect points from inside VR/AR.

Pre-final-year (TY) project, K. J. Somaiya College of Engineering. Authors: Chandana Galgali, Prachi Gandhi, Mahek Thakkar, Harsh Singwi. Guide: Prof. Avani Sakhapara.

---

## Architecture

```mermaid
flowchart LR
    T["Text description"] --> X{"Extraction"}
    X -->|"Ollama llama3.2<br/>JSON-schema output"| G["Grounding check<br/>(numbers must appear in text)"]
    X -->|"offline fallback"| R["Rule-based extractor"]
    G --> TB["Table"]
    R --> TB
    TB --> A["Axis mapping<br/>IDs, totals, wide→long pivot,<br/>'-wise' cues"]
    A --> P["Table profile"]
    P --> RET["Retriever<br/>TF-IDF or nomic-embed-text<br/>+ structural similarity"]
    KB[("Knowledge base<br/>48 OGD tables<br/>with bar/line labels")] --> RET
    RET --> REC["Recommender<br/>retrieval vote + conventions + text cues<br/>(or LLM with retrieved examples)"]
    P --> REC
    REC --> S["Chart spec (JSON)"]
    S --> W["WebXR viewer<br/>desktop · VR · AR · camera AR"]
    S --> U["Unity client<br/>AR Foundation · XR Toolkit"]
```

All renderers read the same chart spec (`pipeline/spec.py`). Edits made in VR/AR are saved back to Django, and the Unity client picks them up.

---

## Results

`python evaluation/evaluate.py` reproduces every number below. Full per-case reports are in `evaluation/results/`.
These numbers come from the **offline configuration** (rule-based extraction, TF-IDF retrieval), which runs without Ollama.

### A. Chart selection & axis mapping on 48 OGD tables (leave-one-out)

Each table is scored with itself removed from the knowledge base. A case **passes** only if the chart type matches the team's label **and** the X axis matches the hand annotation (`data/annotations/ogd_axis_gold.json`) **and** the Y fields are numeric measures.

| Input | Chart type | X axis | Pass (type + X + Y) |
|---|---|---|---|
| table + description | **87.5%** (42/48) | **93.8%** (45/48) | **85.4%** (41/48) |
| table only | 83.3% (40/48) | 89.6% (43/48) | 81.2% (39/48) |

| Chart-type baselines (table + description) | Accuracy |
|---|---|
| Majority class (always "bar") | 52.1% |
| Original method: 1-NN over the embedded JSON (TF-IDF stand-in for nomic-embed-text) | 81.2% |
| Retrieval vote only | 87.5% |
| Structural conventions only | 87.5% |

95% confidence intervals are roughly ±10 points at n = 48. The failed cases are listed in the report. Most are rows where the label is debatable or the source row is inconsistent, e.g. year-wise data drawn as bars, or a table that does not match its description.

### B. Free-text prompts → chart

| Set | Exact table | Chart type |
|---|---|---|
| Dev: 25 prompts incl. the 5 original live-demo prompts | 96% | 100% |
| Held-out 1 (20). First run 70%, then the gaps it found were fixed, so it now counts as dev | 100% | 95% |
| **Held-out 2 (20, fresh, never tuned on)** | **65%** | **90%** |

The rule-based extractor is a **fallback**. Run the LLM configuration on your machine to get the main extraction numbers:

```bash
ollama pull llama3.2 && ollama pull nomic-embed-text
python evaluation/evaluate.py --llm                                   # LLM extraction
python evaluation/evaluate.py --llm --rag-mode llm --embeddings ollama  # fully LLM-based RAG
```

> **About the earlier "88.89%" figure.** The original repository had no evaluation script or test set behind it, so it cannot be reproduced. Quote the numbers above instead. They are reproducible and come with confidence intervals.

---

## Running locally

```bash
python -m venv .venv && .venv\Scripts\activate     # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
ollama pull llama3.2                               # LLM, from https://ollama.com (optional: falls back to rules)
python scripts/vendor_threejs.py                   # local copy of three.js -> works fully offline
cd webapp && python manage.py migrate && python manage.py runserver
```

Open <http://localhost:8000>. Settings (model, offline mode, RAG mode) are read from `.env`; see `.env.example`.

**AR / VR access:** WebXR needs `https://` or `localhost`.
- **Laptop:** the *Immersive Web Emulator* Chrome extension provides emulated VR and AR. 📷 *Camera AR* overlays the chart on the webcam feed, without tracking.
- **ARCore Android phone:** use `adb reverse tcp:8000 tcp:8000`, then open `http://localhost:8000` on the phone.
- **Quest browser:** open the deployed HTTPS URL.

**In VR/AR:** point at a bar or point to see its value, and pull the trigger to select it. The floating panel edits values, switches bar/line, filters, zooms and saves. Squeeze grabs the chart; the thumbstick zooms and rotates. In AR the chart appears in front of you, and tapping a detected surface moves it there.

## Deployment

`render.yaml` deploys the Django app on Render. The hosted version has no Ollama, so it uses the rule-based extractor unless `OLLAMA_HOST` points to a reachable Ollama server. For other hosts: install `requirements-deploy.txt`, run `collectstatic` and `migrate`, and start `gunicorn visualizer.wsgi` from `webapp/` with `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` set.

## Growing the dataset (OGD API)

1. `scripts/ogd_collect.py` downloads small, chartable tables from the OGD Platform API across ~20 sectors. It needs a free API key in `.env` as `OGD_API_KEY`.
2. It writes `data/labeling/to_label.xlsx`. Two annotators label each table independently: bar/line and the X-axis column.
3. `scripts/ogd_import_labels.py` reports inter-annotator agreement (Cohen's kappa) and keeps only the rows both annotators agree on. It splits them deterministically: 60% go to the knowledge base, 40% to a held-out test set. `evaluation/evaluate.py` then reports benchmark **D** on that test set.

Labels always come from people, never from the system, so the test set can't be biased towards the system's own rules.

## Project structure

```
pipeline/            framework-independent core (pure Python, no heavy deps)
  extract.py         text -> table: Ollama (JSON schema + grounding) with rule-based fallback
  profile.py         axis mapping: IDs, total rows, wide->long pivot, "-wise" cues
  knowledge_base.py  OGD examples + table profiles
  retrieval.py       TF-IDF / Ollama embeddings + structural similarity
  recommender.py     RAG bar/line decision (hybrid or LLM-with-retrieved-examples)
  spec.py            chart spec contract shared by all renderers
webapp/              Django app (UI, REST API, WebXR viewer)
  core/static/viewer/  three.js + WebXR viewer (desktop / VR / AR / camera AR)
data/
  raw/               original spreadsheets (OGD dataset, live-demo prompts)
  annotations/       hand-made gold X axis per OGD row
  knowledge_base/    knowledge base built by scripts/build_knowledge_base.py
  eval/              dev and held-out prompt sets with gold tables
evaluation/          evaluate.py + results/ (reports and JSON metrics)
tests/               pytest (pipeline, OGD tools) + node:test (chart layout maths)
scripts/             build_knowledge_base.py, ogd_collect.py, ogd_import_labels.py, vendor_threejs.py
unity/               Unity client: AR Foundation tap-to-place, XR Interaction Toolkit hover/select/edit
academic/            college submissions: topic-approval PPT, literature survey + papers,
                     AR development notes and screenshots, VR screencast
render.yaml          one-click deployment on Render
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/analyze/` | `{"text": "...", "chart_type": "auto\|bar\|line"}` → spec, saved |
| GET / PUT | `/api/visualizations/<id>/` | read / save an edited spec (from the viewer or VR) |
| GET | `/api/visualizations/latest/` | newest spec |
| GET | `/api/unity/latest/`, `/api/unity/<id>/` | flat, null-free JSON for Unity's `JsonUtility` |
| GET | `/api/health/` | Ollama status, retrieval mode, knowledge-base size |

## Tests

```bash
python -m pytest -q                              # pipeline + OGD tools (37 tests, no Ollama needed)
node --test tests/js/chart-model.test.mjs        # chart layout maths
cd webapp && python manage.py test               # Django views and API
```

## Knowledge base & dataset notes

- `data/raw/ogd_dataset.xlsx` has 49 rows hand-collected from data.gov.in: description, table (JSON), chart type (26 bar, 23 line), axis labels and scale. Row 22 has no table. Six rows had damaged JSON (cells truncated at Excel's 32,767-character limit, `...` placeholders, trailing commas); `scripts/build_knowledge_base.py` repairs these and records what it changed.
- Labels are kept exactly as the team chose them, even where debatable. Disagreements count as errors.
- The system supports **bar and line charts only**. If someone asks for another type (e.g. "pie chart"), it explains that and shows the better of bar/line.

## Limitations

- The rule-based extractor handles one data series written in common patterns. Multi-series prose ("product A sold 100, 120 …; product B 80, 95 …") needs the LLM.
- The axis rules and recommender weights were designed while looking at the OGD sheet, so benchmark A is a development score. Held-out set 2 is the fairest estimate for new text.
- AR on a laptop webcam has no tracking. Real AR needs an ARCore phone (or a headset with passthrough).
- The automated tests cover the Python pipeline and the viewer's layout maths. The 3D rendering and the Unity client have to be checked by hand (in a browser / inside Unity).

## Tech stack

Python · Django · Ollama (Llama 3.2, nomic-embed-text) · Retrieval-Augmented Generation · three.js · WebXR (immersive-vr, immersive-ar, hit-test, DOM overlay) · Unity (AR Foundation, XR Interaction Toolkit) · Open Government Data Platform India API
