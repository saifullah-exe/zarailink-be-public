"""Hybrid retrieval: BM25 on normalised tokens, plus (optional) multilingual
dense embeddings, fused with reciprocal rank fusion (RRF).

BM25 alone already handles Urdu, Shahmukhi and Roman Urdu because queries
are expanded with canonical crop / topic words (text.expand_query). Set
EMBED_MODEL (e.g. intfloat/multilingual-e5-small, ~120 MB) to add semantic
matching for paraphrases; vectors are cached in .cache/.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .knowledge import Passage
from .text import crops_in, expand_query, tokens

log = logging.getLogger("zarai_brain.retriever")

RRF_K = 60


@dataclass
class Hit:
    passage: Passage
    score: float
    bm25_rank: int | None = None
    dense_rank: int | None = None


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = docs
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(1, len(docs))
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        # prefix index: query 'irrigat' style stems and Urdu inflections
        self.vocab = sorted(self.idf)

    def _expand(self, q: str) -> list[str]:
        """The term plus words that extend it (heatwave -> heatwaves,
        پانی -> پانیوں), so inflections still match."""
        if len(q) < 3:
            return [q]
        longer = [t for t in self.vocab if t != q and t.startswith(q) and len(t) <= len(q) + 4][:4]
        return ([q] if q in self.idf else []) + longer or [q]

    def scores(self, query: list[str]) -> list[float]:
        terms = [t for q in query for t in self._expand(q)]
        out = [0.0] * len(self.docs)
        for t in set(terms):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                f = tf.get(t)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
                out[i] += idf * f * (self.k1 + 1) / denom
        return out


class Dense:
    """multilingual-e5 style encoder; disabled if the library is missing."""

    def __init__(self, model_name: str, cache_dir: Path):
        from sentence_transformers import SentenceTransformer  # optional dependency

        self.model = SentenceTransformer(model_name)
        self.cache_dir = cache_dir
        self.name = model_name
        self.matrix = None

    def index(self, texts: list[str]) -> None:
        import numpy as np

        key = hashlib.sha1(("\n\x00".join(texts) + self.name).encode("utf-8")).hexdigest()[:16]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"emb_{key}.npy"
        if path.is_file():
            self.matrix = np.load(path)
            return
        self.matrix = self.model.encode([f"passage: {t}" for t in texts], normalize_embeddings=True,
                                        batch_size=32, show_progress_bar=False)
        np.save(path, self.matrix)

    def scores(self, query: str) -> list[float]:
        q = self.model.encode([f"query: {query}"], normalize_embeddings=True)[0]
        return (self.matrix @ q).tolist()


class Retriever:
    def __init__(self, passages: list[Passage], embed_model: str = "", cache_dir: Path | None = None):
        self.passages = passages
        self.last_top_bm25 = 0.0
        self.bm25 = BM25([tokens(f"{p.title} {p.title} {p.text}") for p in passages])
        self.dense: Dense | None = None
        if embed_model:
            try:
                self.dense = Dense(embed_model, cache_dir or Path(".cache"))
                self.dense.index([f"{p.title}. {p.text}" for p in passages])
                log.info("dense retrieval on (%s)", embed_model)
            except Exception as e:  # missing library, no download, out of memory
                log.warning("dense retrieval off: %s", e)
                self.dense = None

    @property
    def mode(self) -> str:
        return "hybrid" if self.dense else "bm25"

    def search(self, question: str, k: int = 6, focus_crops: list[str] | None = None,
               topics: list[str] | None = None) -> list[Hit]:
        if not self.passages:
            self.last_top_bm25 = 0.0
            return []
        asked = crops_in(question)
        crops = list(dict.fromkeys(asked or (focus_crops or [])))
        q = expand_query(question, extra_crops=crops)
        bm = self.bm25.scores(tokens(q))
        self.last_top_bm25 = max(bm, default=0.0)  # how well the best passage matches at all (pipeline gate)
        bm_order = [i for i in sorted(range(len(bm)), key=lambda i: -bm[i]) if bm[i] > 0]
        fused: dict[int, float] = {}
        ranks_b = {i: r for r, i in enumerate(bm_order)}
        for r, i in enumerate(bm_order[:50]):
            fused[i] = fused.get(i, 0) + 1 / (RRF_K + r + 1)
        ranks_d: dict[int, int] = {}
        if self.dense:
            ds = self.dense.scores(q)
            d_order = sorted(range(len(ds)), key=lambda i: -ds[i])[:50]
            ranks_d = {i: r for r, i in enumerate(d_order)}
            for r, i in enumerate(d_order):
                fused[i] = fused.get(i, 0) + 1 / (RRF_K + r + 1)

        # Crop-aware re-weighting: passages about another crop than the one
        # being asked about are pushed down, general passages stay.
        want_topics = set(topics or [])
        for i in list(fused):
            p = self.passages[i]
            pc = p.crops
            if crops and pc:
                fused[i] *= 1.35 if any(c in crops for c in pc) else 0.35
            if want_topics and p.topic in want_topics:
                fused[i] *= 1.35
        order = sorted(fused, key=lambda i: -fused[i])[:k]
        return [Hit(self.passages[i], fused[i], ranks_b.get(i), ranks_d.get(i)) for i in order]
