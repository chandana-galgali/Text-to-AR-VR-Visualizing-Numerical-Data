"""LLM clients (stdlib only): local Ollama, or a hosted OpenAI-compatible API.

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
import re
import time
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


class OpenAICompatClient(OllamaClient):
    """Chat client for hosted, OpenAI-compatible APIs (Groq, OpenRouter, Together, ...).

    Used for deployments where Ollama cannot run. Configure with:
    ``LLM_PROVIDER=openai``, ``LLM_BASE_URL`` (e.g. https://api.groq.com/openai/v1),
    ``LLM_API_KEY`` and ``LLM_MODEL`` (e.g. openai/gpt-oss-20b).
    Embeddings are not used from these providers (retrieval stays on TF-IDF).
    """

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None,
                 model: Optional[str] = None, timeout: Optional[float] = None):
        super().__init__(host=base_url or os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
                         model=model or os.getenv("LLM_MODEL", "openai/gpt-oss-20b"), timeout=timeout)
        self.api_key = (api_key or os.getenv("LLM_API_KEY", "")).strip().strip('"').strip("'")
        self.embed_model = "none"
        self.last_error = ""

    def _headers(self) -> Dict[str, str]:
        # Groq (and others behind Cloudflare) reject Python's default "Python-urllib" User-Agent
        # with HTTP 403 / error 1010, so send an explicit one.
        return {"Content-Type": "application/json", "Accept": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "Mozilla/5.0 (compatible; text-to-ar-vr/1.0)"}

    @staticmethod
    def _retry_after(exc: urllib.error.HTTPError, body: str) -> float:
        """Seconds to wait after HTTP 429: the Retry-After header, or 'try again in 1.23s' / '2m3.5s' in the body."""
        try:
            return float(exc.headers.get("retry-after") or "")
        except (TypeError, ValueError):
            pass
        m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", body)
        if m:
            secs = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
            return secs + 60 * float(m.group(1) or 0)
        return 5.0

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """POST with retries on rate limits (HTTP 429).  Total waiting is capped by LLM_MAX_RETRY_WAIT seconds
        (default 20, so a web request never hangs for long; the evaluation script raises it)."""
        budget = float(os.getenv("LLM_MAX_RETRY_WAIT", "20"))
        waited = 0.0
        while True:
            req = urllib.request.Request(self.host + path, data=json.dumps(payload).encode("utf-8"),
                                         headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:600]
                if exc.code == 429:
                    wait = min(self._retry_after(exc, body) + 0.5, 60.0)
                    if waited + wait <= budget:
                        time.sleep(wait)
                        waited += wait
                        continue
                raise OllamaUnavailable(f"LLM API returned HTTP {exc.code}: {body[:300]}") from exc
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                raise OllamaUnavailable(f"cannot reach LLM API at {self.host}: {exc}") from exc

    def available(self) -> bool:
        """True when the API answers /models with this key; the reason for a failure is kept in last_error."""
        if not self.api_key:
            self.last_error = "LLM_API_KEY is not set"
            return False
        req = urllib.request.Request(self.host + "/models", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.last_error = "" if resp.status == 200 else f"HTTP {resp.status}"
                return resp.status == 200
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            hint = " (check LLM_API_KEY)" if exc.code in (401, 403) else ""
            self.last_error = f"HTTP {exc.code}{hint}: {body}"
        except Exception as exc:  # network, DNS, TLS, timeout
            self.last_error = f"{type(exc).__name__}: {exc}"
        return False

    def chat_json(self, messages: List[Dict[str, str]], schema: Optional[Dict[str, Any]] = None) -> str:
        msgs = list(messages)
        if schema is not None:  # json_object mode is widely supported; put the schema in the prompt
            msgs = [{"role": "system", "content": "Reply with JSON only, matching this JSON schema: "
                     + json.dumps(schema)}] + msgs
        data = self._post("/chat/completions", {"model": self.model, "messages": msgs, "temperature": 0,
                                                "response_format": {"type": "json_object"}})
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise OllamaUnavailable(f"unexpected LLM API response: {str(data)[:200]}") from exc

    def embed(self, texts: List[str]) -> List[List[float]]:
        raise OllamaUnavailable("embeddings are not used with hosted LLM providers")


def make_llm_client() -> OllamaClient:
    """``LLM_PROVIDER=ollama`` (default, local) or ``openai`` (hosted OpenAI-compatible API)."""
    if os.getenv("LLM_PROVIDER", "ollama").strip().lower() in ("openai", "groq", "openai-compatible"):
        return OpenAICompatClient()
    return OllamaClient()
