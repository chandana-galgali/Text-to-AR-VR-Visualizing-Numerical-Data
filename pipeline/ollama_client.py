"""Minimal Ollama HTTP client (stdlib only).

Uses the REST API directly so the project does not depend on a particular
``ollama`` Python package version.  Configure with environment variables:

``OLLAMA_HOST``        default ``http://localhost:11434``
``OLLAMA_MODEL``       chat model, default ``llama3.2``
``OLLAMA_EMBED_MODEL`` embedding model, default ``nomic-embed-text``
``OLLAMA_TIMEOUT``     seconds, default 120
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional


class OllamaUnavailable(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, host: Optional[str] = None, model: Optional[str] = None,
                 embed_model: Optional[str] = None, timeout: Optional[float] = None):
        self.host = (host or os.getenv("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        if not self.host.startswith("http"):
            self.host = "http://" + self.host
        self.model = model or os.getenv("OLLAMA_MODEL", "llama3.2")
        self.embed_model = embed_model or os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
        self.timeout = float(timeout or os.getenv("OLLAMA_TIMEOUT", "120"))

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        req = urllib.request.Request(self.host + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise OllamaUnavailable(f"Ollama returned HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise OllamaUnavailable(f"cannot reach Ollama at {self.host}: {exc}") from exc

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=3) as resp:
                return resp.status == 200
        except Exception:
            return False

    def chat_json(self, messages: List[Dict[str, str]], schema: Optional[Dict[str, Any]] = None) -> str:
        """Run a chat completion constrained to JSON (``format`` = schema when given)."""
        payload = {"model": self.model, "messages": messages, "stream": False,
                   "format": schema or "json", "options": {"temperature": 0, "seed": 7}}
        data = self._post("/api/chat", payload)
        return data.get("message", {}).get("content", "")

    def embed(self, texts: List[str]) -> List[List[float]]:
        data = self._post("/api/embed", {"model": self.embed_model, "input": texts})
        if "embeddings" not in data:
            raise OllamaUnavailable(f"unexpected embed response: {str(data)[:200]}")
        return data["embeddings"]
