"""Retrieval over the knowledge base.

Two text encoders are available:

* ``tfidf``  - a small TF-IDF implementation (no dependencies, deterministic,
  works offline).  This is what the reported metrics use.
* ``ollama`` - dense embeddings from ``nomic-embed-text`` via Ollama, cached
  on disk.  Selected with ``RAG_EMBEDDINGS=ollama`` (or ``auto``, which uses
  Ollama when reachable).

Similarity = 0.6 * text cosine + 0.4 * structural similarity, where the
structural part compares the profiles (time vs category on X, number of
series and points).  The structural term is what lets a
query about "rice yield 2010-2014" retrieve OGD year-wise tables even when the
topics share no words.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .knowledge_base import DATA_DIR, Example, Profile
from .ollama_client import OllamaClient, OllamaUnavailable

_TOKEN = re.compile(r"__[a-z_]+|[a-z]+")
_STOP = set("""a an the of in on to for and or by with from as at is are was were be been this that these those
it its which who whom chart graph shows show shown information about details detail during total number value values
data table year's""".split())


def tokenize(text: str) -> List[str]:
    toks = []
    for t in _TOKEN.findall((text or "").lower()):
        if t in _STOP or (len(t) < 3 and not t.startswith("__")):
            continue
        if not t.startswith("__"):
            for suf in ("ing", "ies", "es", "s"):
                if t.endswith(suf) and len(t) > len(suf) + 3:
                    t = t[: -len(suf)]
                    break
        toks.append(t)
    return toks


class TfidfIndex:
    def __init__(self, docs: Sequence[str]):
        self.docs_tokens = [tokenize(d) for d in docs]
        n = len(docs)
        df = Counter(t for toks in self.docs_tokens for t in set(toks))
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}
        self.vectors = [self._vec(toks) for toks in self.docs_tokens]

    def _vec(self, toks: List[str]) -> Dict[str, float]:
        tf = Counter(toks)
        v = {t: (1 + math.log(c)) * self.idf.get(t, math.log(len(self.docs_tokens) + 1) + 1.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def similarities(self, query: str) -> List[float]:
        q = self._vec(tokenize(query))
        return [sum(w * d.get(t, 0.0) for t, w in q.items()) for d in self.vectors]


def _cos(a: Sequence[float], b: Sequence[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return num / den if den else 0.0


def structural_similarity(a: Profile, b: Profile) -> float:
    va, vb = a.vector(), b.vector()
    weights = [3.0, 1.0, 1.0, 1.0]
    diff = sum(w * abs(x - y) for w, x, y in zip(weights, va, vb)) / sum(weights)
    return 1.0 - diff


@dataclass
class Neighbor:
    example: Example
    similarity: float
    text_similarity: float
    structural_similarity: float

    def to_dict(self):
        e = self.example
        return {"id": e.id, "chart_type": e.chart_type, "similarity": round(self.similarity, 3),
                "text_similarity": round(self.text_similarity, 3),
                "structural_similarity": round(self.structural_similarity, 3),
                "summary": e.summary(), "x_axis_label": e.x_axis_label, "source": e.source}


class Retriever:
    def __init__(self, examples: Sequence[Example], encoder: Optional[str] = None,
                 client: Optional[OllamaClient] = None, text_weight: float = 0.6):
        self.examples = list(examples)
        self.text_weight = text_weight
        requested = (encoder or os.getenv("RAG_EMBEDDINGS", "tfidf")).lower()
        self.client = client
        self.encoder = "tfidf"
        self._dense: Optional[List[List[float]]] = None
        if requested in ("ollama", "auto"):
            self.client = client or OllamaClient()
            try:
                self._dense = self._load_dense([e.doc_text() for e in self.examples])
                self.encoder = "ollama"
            except OllamaUnavailable:
                if requested == "ollama":
                    raise
        if self._dense is None:
            self.tfidf = TfidfIndex([e.doc_text() for e in self.examples])

    # dense embeddings are cached so the KB is embedded once
    def _load_dense(self, docs: List[str]) -> List[List[float]]:
        cache_path = DATA_DIR / f"embeddings_{self.client.embed_model.replace(':', '_')}.json"
        cache: Dict[str, List[float]] = {}
        if cache_path.exists():
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        keys = [hashlib.sha1(d.encode("utf-8")).hexdigest() for d in docs]
        todo = [d for d, k in zip(docs, keys) if k not in cache]
        if todo:
            for k, v in zip([k for k in keys if k not in cache], self.client.embed(todo)):
                cache[k] = v
            cache_path.write_text(json.dumps(cache), encoding="utf-8")
        return [cache[k] for k in keys]

    def search(self, query_text: str, profile: Profile, k: int = 5,
               exclude_ids: Sequence[str] = ()) -> List[Neighbor]:
        query = f"{query_text} {' '.join(profile.tokens())}"
        if self._dense is not None:
            qv = self.client.embed([query])[0]
            text_sims = [_cos(qv, d) for d in self._dense]
        else:
            text_sims = self.tfidf.similarities(query)
        out = []
        for ex, ts in zip(self.examples, text_sims):
            if ex.id in exclude_ids:
                continue
            ss = structural_similarity(profile, ex.profile)
            sim = self.text_weight * ts + (1 - self.text_weight) * ss
            out.append(Neighbor(ex, sim, ts, ss))
        out.sort(key=lambda n: n.similarity, reverse=True)
        return out[:k]
