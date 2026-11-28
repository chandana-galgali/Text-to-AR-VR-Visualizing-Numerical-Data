# 👓 Text to AR/VR: Generating AR/VR Visualizations from Textual Descriptions of Numerical Data

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Django](https://img.shields.io/badge/Django-5.2-green)
![WebXR](https://img.shields.io/badge/WebXR-VR%20%2B%20AR-purple)
![three.js](https://img.shields.io/badge/three.js-0.160-black)

Type some numbers in plain English, for example *"the wheat yield was 42% in 2010, 47% in 2011 …"*, and get an interactive 3D **bar or line chart** you can explore on a laptop, in **VR** (headset) or in **AR** (Android phone). Nothing to install: open a link and press **Enter VR** or **Enter AR**.

**Live demo:** https://text-to-ar-vr.onrender.com (free tier: the first visit after idle takes about a minute to wake)

| Home Page | 3D Bar chart | 3D Line chart |
|---|---|---|
| ![Home page](docs/screenshots/home.png) | ![3D bar chart](docs/screenshots/bar-chart.png) | ![3D line chart](docs/screenshots/line-chart.png) |

## How it works

1. **Text → table (LLM).** A language model turns your text into a table. It runs locally with Llama 3.2 through Ollama, or on the deployed site through a hosted OpenAI-compatible API (Groq `openai/gpt-oss-20b`). A **grounding check** compares every number it returns against your text, so invented values are rejected.
2. **Table → chart (RAG).** A retrieval-augmented recommender picks **bar or line** and maps the **X and Y axes**. It looks up similar tables in a knowledge base of 348 real tables from India's Open Government Data platform (data.gov.in), then combines that with the table's shape (years vs categories) and wording cues such as "trend" or "compare".
3. **Chart → space (WebXR).** The chart opens as a 3D scene on a laptop, in VR or in AR. You can edit values, switch bar/line, filter, zoom and inspect points from inside VR/AR, and edits are saved back to the server.

Pre-final-year (TY) project, K. J. Somaiya College of Engineering. Authors: Chandana Galgali, Prachi Gandhi, Mahek Thakkar, Harsh Singwi. Guide: Prof. Avani Sakhapara.

---

## Results at a glance

Three separate things are measured. Each answers one question.

| # | Question | Test data | Result |
|---|---|---|---|
| 1 | Given a *new* chart description in plain text, does the system rebuild the right table? | 20 fresh prompts, never used for tuning | **95%** exact table (LLM), 65% without the LLM |
| 2 | Given a table, does it pick the right chart (bar/line) and the right X axis? | 129 unseen government tables | **90.7%** chart type, **93.0%** X axis |
| 3 | Does that still hold on tables collected by hand by the team? | 48 team-labelled tables, leave-one-out | **89.6%** chart type, **93.8%** X axis |

**Key terms**

- **Held-out:** the test tables were kept out of the knowledge base, along with any near-duplicate (for example the same table for another state or year), so the system cannot "look up" the answer.
- **Leave-one-out:** each table is tested with itself removed from the knowledge base.
- **Exact table:** every label and every number matches the expected table.
- **Balanced accuracy:** the average of bar accuracy and line accuracy, so a bar-heavy dataset can't inflate the score.
- **Silver labels:** labels from a single annotator working from a written rule sheet, rather than agreement between several people. See the limitations below.

### 1. Text → table (20 fresh prompts)

| Configuration | Exact table match | Chart type correct |
|---|---|---|
| **LLM** (`openai/gpt-oss-20b` on Groq), used on the deployed site | **95%** (19/20) | **100%** (20/20) |
| Rule-based fallback (offline, no API key) | 65% (13/20) | 90% (18/20) |

**Safety net.** If a number from the LLM does not appear in your text, the system rejects that output and falls back to the rule-based extractor. This triggered once in the test; the fallback then got that table almost right (cell F1 0.91). Median response time is 1–4 s on the free Groq tier.

### 2. Chart and axis choice on 129 unseen government tables

| Metric | Score |
|---|---|
| Chart type correct | **90.7%** (117/129, 95% CI 84–95%) |
| Bar tables correct / line tables correct | 91.0% / 90.3% |
| Balanced accuracy | **90.7%** |
| X axis correct | **93.0%** (120/129, 95% CI 87–96%) |
| Y axis valid (no ID, total or text columns) | **100%** (129/129) |
| Chart + X + Y all correct | **89.9%** (116/129, 95% CI 84–94%) |

The 13 failures are listed in `evaluation/results/`. Most are ambiguous wide tables (years as column headers: should X be the years or the row items?) and five-year-plan periods such as "First (1951-56)" that are not recognised as time ranges.

### 3. Chart and axis choice on the 48 team-labelled tables

| Metric | Score |
|---|---|
| Chart type correct | **89.6%** (43/48) |
| X axis correct | **93.8%** (45/48) |
| Y axis valid | **100%** (48/48) |
| All three correct | **85.4%** (41/48) |

These 48 labels were made by the project team and are the independent check on the system. The chart-selection rules were designed while looking at this sheet, so treat it as a development score and row 2 as the fairer estimate.

> **Confidence intervals:** with 48 and 129 test tables, a 95% interval is about ±10 and ±5 points. Differences smaller than that are noise.

### Chart selection and axis mapping do not use the LLM

Tests 2 and 3 run the same code and the same knowledge base offline and online, so they give identical results either way. Only test 1 depends on the model.

### Names in the evaluation output

`evaluation/evaluate.py` prints its own labels. They map to the tests above:

| Printed in the report | Test |
|---|---|
| `Text prompts — held-out set 2 (fresh, never tuned on)` | 1 |
| `OGD API held-out (129)` | 2 |
| `OGD chart type / OGD X axis / OGD pass` (48 tables) | 3 |
| `Text prompts — dev set`, `held-out set 1` | Extra text checks. The rules were tuned on these, so they are not used as headline numbers. |
| `without class balancing`, `structure only`, `retrieval only`, `skewed KB` | Ablations on test 2 (what each part contributes, and whether a bar-heavy database biases the answer) |

---

## Verify the results yourself

```bash
python -m pytest -q                              # 45 tests, no API or Ollama needed
python evaluation/evaluate.py                    # tests 2 and 3, no API key needed
python evaluation/evaluate.py --llm              # adds test 1 with the LLM (Groq key required)
python evaluation/inspect_cases.py               # 10 random held-out tables: input, label, prediction, reason
python evaluation/inspect_cases.py --errors      # only the failures
```

For `--llm`, set the model first. Windows PowerShell:

```powershell
$env:LLM_PROVIDER="openai"; $env:LLM_BASE_URL="https://api.groq.com/openai/v1"
$env:LLM_MODEL="openai/gpt-oss-20b"; $env:LLM_API_KEY="<your key>"
```

macOS/Linux: `export LLM_PROVIDER=openai LLM_BASE_URL=https://api.groq.com/openai/v1 LLM_MODEL=openai/gpt-oss-20b LLM_API_KEY=<your key>`

Each run writes a Markdown report and a JSON metrics file to `evaluation/results/`. The report prints how many prompts actually used the LLM, so you can tell a real LLM run from a fallback run. The train/test split is deterministic (a hash of the table family) and cannot be cherry-picked.

---

## Architecture

```mermaid
flowchart LR
    T["Text description"] --> X{"Extraction"}
    X -->|"LLM: Ollama or hosted API<br/>JSON output"| G["Grounding check<br/>(numbers must appear in text)"]
    X -->|"offline fallback"| R["Rule-based extractor"]
    G --> TB["Table"]
    R --> TB
    TB --> A["Axis mapping<br/>IDs, totals, wide→long pivot,<br/>'-wise' cues"]
    A --> P["Table profile"]
    P --> RET["Retriever<br/>TF-IDF or nomic-embed-text<br/>+ structural similarity"]
    KB[("Knowledge base<br/>348 OGD tables<br/>with bar/line labels")] --> RET
    RET --> REC["Recommender<br/>retrieval vote + conventions + text cues<br/>(or LLM with retrieved examples)"]
    P --> REC
    REC --> S["Chart spec (JSON)"]
    S --> W["WebXR viewer<br/>desktop · VR · AR · camera AR"]
```

The viewer reads one chart spec (`pipeline/spec.py`), and edits made in VR/AR are saved back to Django.

## Using it in VR and AR

| Device | 3D view | VR | AR |
|---|---|---|---|
| Laptop (Chrome, Edge) | ✅ | with the *Immersive Web Emulator* extension | webcam overlay (no tracking) |
| Android phone with ARCore | ✅ | ❌ | ✅ real AR, tap to place |
| Meta Quest (built-in browser) | ✅ | ✅ | ✅ on Quest 3 |
| iPhone (Safari) | ✅ | ❌ | ❌ |

WebXR needs `https://` or `localhost`.

### No headset? Try VR and AR on your laptop
 
You can explore the full VR and AR experience in Chrome with the free **Immersive Web Emulator** extension (search for it in the Chrome Web Store). It simulates a Meta Quest headset, controllers and a room, so nothing else is needed.
 
1. Install the **Immersive Web Emulator** extension in Chrome (or Edge).
2. Open the app (`http://localhost:8000` or the deployed link), type a description and press **Generate**.
3. Open DevTools (`F12`) and go to the **WebXR** tab. Choose a device, for example *Meta Quest 3*.
4. Press **Enter VR** or **Enter AR** on the page. Hard-refresh (`Ctrl+Shift+R`) first if the buttons look out of date.
5. In the WebXR tab, click the right controller, move it with the arrows until its beam points at a bar, then press **Trig** to select. **Grip** grabs the chart, and **W/A/S/D** act as the thumbstick.
The coloured arrows and key panels you see belong to the emulator, not to the app. On a real headset you only see the chart, the floating panel and your own controllers.

- **VR:** point at a bar or point to see its value; pull the trigger to select. The floating panel edits values, switches bar/line, filters, zooms and saves. Grip grabs the chart; the thumbstick resizes and rotates.
- **AR:** the chart appears about 1 m in front of you. When a cyan ring appears on a surface, tap to place the chart there. **Bring here** calls it back.
- **Laptop webcam:** click the camera image to place the chart, drag to turn, scroll to resize.
- **ARCore phone during development:** run `adb reverse tcp:8000 tcp:8000`, then open `http://localhost:8000` on the phone.

## Running locally

```bash
python -m venv .venv && .venv\Scripts\activate     # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
ollama pull llama3.2                               # optional LLM (https://ollama.com); falls back to rules without it
python scripts/vendor_threejs.py                   # local copy of three.js, so the viewer works offline
cd webapp && python manage.py migrate && python manage.py runserver
```

Open <http://localhost:8000>. Settings (model, offline mode, RAG mode) are read from `.env`; see `.env.example`.

## Deployment

`render.yaml` deploys the Django app on Render. Ollama can't run on small hosts, so the deployment uses a hosted OpenAI-compatible LLM API: set `LLM_PROVIDER=openai`, `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`. The default is Groq's `openai/gpt-oss-20b` (free tier). Groq retired `llama-3.1-8b-instant` in August 2026; if a model is retired, pick a current one at console.groq.com/docs/models and change `LLM_MODEL`. Without a key, the site falls back to the rule-based extractor.

Check `/api/health/` after deploying: it should show `"reachable": true` and the knowledge-base size.

On the free plan the site sleeps after 15 idle minutes (the first visit then takes about a minute) and saved charts are wiped on restart.

For other hosts: install `requirements-deploy.txt`, run `collectstatic` and `migrate`, and start `gunicorn visualizer.wsgi` from `webapp/` with `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` set.

## Dataset

The knowledge base has **348 labelled tables**: 48 collected by hand by the team plus 300 collected through the OGD API across 14 sectors. The 129 held-out test tables in test 2 come from the same API collection and are excluded from the knowledge base together with their near-duplicates.

- `data/raw/ogd_dataset.xlsx`: the team's 49 hand-collected rows (26 bar, 23 line): description, table (JSON), chart type, axis labels. Row 22 has no table. Six rows had damaged JSON (cells truncated at Excel's 32,767-character limit, `...` placeholders, trailing commas); `scripts/build_knowledge_base.py` repairs them and records what it changed. Labels are kept exactly as the team chose them, even where debatable.
- `scripts/ogd_collect.py`: downloads small, chartable tables from the OGD API (free API key in `.env` as `OGD_API_KEY`). `--time-series` adds year-, month- and quarter-wise tables so line charts are well represented. Runs resume where they stopped. 476 tables were collected; 434 were usable as one chart.
- `scripts/ogd_apply_annotations.py` (single annotator) or `scripts/ogd_import_labels.py` (two annotators, reports Cohen's kappa and keeps only agreed rows): build the knowledge base and test split from `data/labeling/annotations.json`. Labels never come from the system's own output.

The knowledge base is balanced between the two chart types (about 166 bar to 137 line in the API portion), and each neighbour's vote is divided by how common its chart type is, so the majority class cannot drown out line charts. A test with only 1 line example in 4 kept line accuracy at 90.3%, because the table's shape counts most.

## Limitations

- **Labels for test 2 are single-annotator ("silver").** They were written from a rule sheet fixed in advance, without running the system, but the rules resemble the system's own logic. So test 2 shows that the system reads real government tables correctly; it is not an independent judgement of taste. Test 3, labelled by the team, is the independent check.
- **Test 1 is small** (20 prompts). Treat 95% as a promising result, not a benchmark.
- The rule-based extractor handles one data series in common patterns. Multi-series prose ("product A sold 100, 120 …; product B 80, 95 …") needs the LLM.
- Chart-selection rules and weights were designed while looking at the team's 48-table sheet, so test 3 is a development score.
- Only bar and line charts are supported. A request such as "pie chart" gets an explanation and the better of bar/line.
- AR on a laptop webcam has no tracking. Real AR needs an ARCore phone or a headset with passthrough.
- Automated tests cover the Python pipeline and the viewer's layout maths. The 3D rendering has to be checked by eye in a browser.

## Project structure

```
pipeline/            framework-independent core (pure Python, no heavy deps)
  extract.py         text -> table: LLM (JSON schema + grounding check) with rule-based fallback
  profile.py         axis mapping: IDs, total rows, wide->long pivot, "-wise" cues
  knowledge_base.py  OGD examples + table profiles
  retrieval.py       TF-IDF / Ollama embeddings + structural similarity
  recommender.py     RAG bar/line decision (hybrid or LLM-with-retrieved-examples)
  spec.py            chart spec contract shared by all renderers
webapp/              Django app (UI, REST API, WebXR viewer)
  core/static/viewer/  three.js + WebXR viewer (desktop / VR / AR / camera AR)
data/
  raw/               original spreadsheets (OGD dataset, live-demo prompts)
  annotations/       hand-made gold X axis per team-collected row
  knowledge_base/    ogd_examples.json (48 team tables), ogd_api_examples.json (300 API tables)
  eval/              prompt sets with gold tables + ogd_api_test.json (129 held-out tables)
  labeling/          candidates.json (all 476 collected tables) + annotations.json (labels, guideline)
evaluation/          evaluate.py, inspect_cases.py, results/ (reports and JSON metrics)
tests/               pytest (pipeline, OGD tools) + node:test (chart layout maths)
scripts/             build_knowledge_base.py, ogd_collect.py, ogd_apply_annotations.py,
                     ogd_import_labels.py, vendor_threejs.py
docs/screenshots/    images used in this README
academic/            college submissions: topic-approval PPT, literature survey + papers,
                     AR development notes and screenshots, VR screencast (original prototype)
render.yaml          one-click deployment on Render
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/analyze/` | `{"text": "...", "chart_type": "auto\|bar\|line"}` → spec, saved |
| GET / PUT | `/api/visualizations/<id>/` | read / save an edited spec (from the viewer, VR or AR) |
| GET | `/api/visualizations/latest/` | newest spec |
| GET | `/api/export/latest/`, `/api/export/<id>/` | flat, null-free JSON for other clients |
| GET | `/api/health/` | LLM status, retrieval mode, knowledge-base size |

## Tests

```bash
python -m pytest -q                              # pipeline + OGD tools (45 tests, no Ollama needed)
node --test tests/js/chart-model.test.mjs        # chart layout maths
cd webapp && python manage.py test               # Django views and API
```

## Tech stack

Python · Django · LLMs (Llama 3.2 via Ollama locally, Groq `gpt-oss-20b` hosted, nomic-embed-text) · Retrieval-Augmented Generation · three.js · WebXR (immersive-vr, immersive-ar, hit-test, DOM overlay) · Open Government Data Platform India API