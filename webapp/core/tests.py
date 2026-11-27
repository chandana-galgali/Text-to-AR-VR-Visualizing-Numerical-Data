"""Django tests for the web layer.  Run:  cd webapp && python manage.py test

The pipeline runs with the offline rule-based extractor here so the tests do
not need Ollama.
"""
import json

from django.test import TestCase
from django.urls import reverse

from pipeline import TextToChartPipeline
from pipeline.ollama_client import OllamaClient

from . import views
from .models import Visualization

TEXT = "The wheat yield in 2010 was 42%, in 2011 it was 47%, in 2012 it was 45% and in 2013 it was 51%."


class ApiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        views._pipeline = TextToChartPipeline(use_llm=False, client=OllamaClient(host="http://127.0.0.1:9"))

    def post(self, payload):
        return self.client.post(reverse("api_analyze"), data=json.dumps(payload), content_type="application/json")

    def test_index_and_health(self):
        self.assertEqual(self.client.get(reverse("index")).status_code, 200)
        h = self.client.get(reverse("api_health")).json()
        self.assertTrue(h["ok"])
        self.assertGreaterEqual(h["knowledge_base_examples"], 48)

    def test_analyze_creates_visualization_and_viewer_renders(self):
        res = self.post({"text": TEXT})
        self.assertEqual(res.status_code, 201, res.content)
        data = res.json()
        self.assertEqual(data["spec"]["chart_type"], "line")
        self.assertEqual(data["spec"]["x"]["values"], ["2010", "2011", "2012", "2013"])
        viz = Visualization.objects.get(pk=data["id"])
        page = self.client.get(data["url"])
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="spec-data"')
        self.assertContains(page, "viewer/app.js")
        self.assertEqual(self.client.get(reverse("api_latest")).json()["id"], viz.pk)

    def test_override_and_errors(self):
        self.assertEqual(self.post({"text": TEXT, "chart_type": "bar"}).json()["spec"]["chart_type"], "bar")
        self.assertEqual(self.post({"text": ""}).status_code, 400)
        self.assertEqual(self.post({"text": "no numbers here"}).status_code, 422)
        form = self.client.post(reverse("api_analyze"), {"text": TEXT})
        self.assertEqual(form.status_code, 415)

    def test_update_from_viewer(self):
        pk = self.post({"text": TEXT}).json()["id"]
        url = reverse("api_visualization", args=[pk])
        spec = self.client.get(url).json()
        spec["series"][0]["values"][0] = 99
        res = self.client.put(url, data=json.dumps({"chart_type": "bar", "series": spec["series"], "title": "Edited"}),
                              content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        saved = Visualization.objects.get(pk=pk)
        self.assertEqual(saved.chart_type, "bar")
        self.assertEqual(saved.spec["series"][0]["values"][0], 99)
        self.assertEqual(saved.spec["title"], "Edited")
        bad = self.client.put(url, data=json.dumps({"series": [{"name": "a", "values": ["x"]}]}),
                              content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        short = self.client.put(url, data=json.dumps({"series": [{"name": "a", "values": [1]}]}),
                                content_type="application/json")
        self.assertEqual(short.status_code, 400)
        self.assertEqual(self.client.get(reverse("api_visualization", args=[9999])).status_code, 404)

    def test_unity_payload_has_no_nulls(self):
        pk = self.post({"text": TEXT}).json()["id"]
        url = reverse("api_visualization", args=[pk])
        spec = self.client.get(url).json()
        spec["series"][0]["values"][1] = None
        self.client.put(url, data=json.dumps({"series": spec["series"]}), content_type="application/json")
        u = self.client.get(reverse("api_unity_latest")).json()
        self.assertEqual(u["id"], pk)
        self.assertEqual(u["series"][0]["values"][1], 0.0)
        self.assertTrue(u["series"][0]["missing"][1])
        self.assertEqual(len(u["labels"]), 4)
