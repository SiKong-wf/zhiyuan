import hashlib
import logging
import os
import re
from typing import List
import jieba
import numpy as np

from app.core.config import settings

logger = logging.getLogger(__name__)


class Embedder:
    """512-dim embedder using fastembed (BAAI/bge-small-zh-v1.5) with offline hashed fallback."""

    def __init__(self) -> None:
        self.dim = settings.embedding_dim
        self._model = None
        self._backend = "uninitialized"

    def _ensure_loaded(self) -> None:
        if self._backend != "uninitialized":
            return
        if settings.use_fastembed:
            try:
                os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
                from fastembed import TextEmbedding

                logger.info("Loading fastembed model %s ...", settings.embedding_model)
                self._model = TextEmbedding(model_name=settings.embedding_model)
                self._backend = "fastembed"
                logger.info("Loaded fastembed model %s successfully", settings.embedding_model)
                return
            except Exception as exc:
                logger.warning(
                    "fastembed load failed (%s); falling back to deterministic lexical-ngram 512d vector",
                    exc,
                )
        self._backend = "fallback"

    @property
    def backend_name(self) -> str:
        self._ensure_loaded()
        return self._backend

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        self._ensure_loaded()
        if self._backend == "fastembed" and self._model is not None:
            vectors = list(self._model.embed(texts))
            return [v.tolist() for v in vectors]
        return [self._fallback_embed(t) for t in texts]

    def embed_query(self, query: str) -> List[float]:
        return self.embed_texts([query])[0]

    def _fallback_embed(self, text: str) -> List[float]:
        vec = np.zeros(self.dim, dtype=np.float32)
        cleaned = text.lower()
        # Word tokens (jieba) + character bigrams for resilient Chinese semantic overlap
        tokens = [t.strip() for t in jieba.cut_for_search(cleaned) if t.strip()]
        chars = re.sub(r"\s+", "", cleaned)
        bigrams = [chars[i : i + 2] for i in range(max(0, len(chars) - 1))]
        for tok in tokens:
            h = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 16) & 1 else -1.0
            vec[idx] += 2.0 * sign
        for bg in bigrams:
            h = int(hashlib.sha1(bg.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 16) & 1 else -1.0
            vec[idx] += 0.6 * sign
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec.tolist()


embedder = Embedder()
