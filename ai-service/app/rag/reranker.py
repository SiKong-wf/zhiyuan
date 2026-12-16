import logging
import math
import os
import time
from typing import List, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


class Reranker:
    """Lightweight Cross-Encoder reranker using fastembed (BAAI/bge-reranker-v2-m3-int8) with graceful fallback."""

    def __init__(self) -> None:
        self._model = None
        self._backend = "uninitialized"

    def _ensure_loaded(self) -> None:
        if self._backend != "uninitialized":
            return
        if not settings.use_reranker:
            self._backend = "disabled"
            return
        try:
            os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            logger.info("Loading fastembed reranker %s ...", settings.reranker_model)
            self._model = TextCrossEncoder(model_name=settings.reranker_model)
            self._backend = "fastembed"
            logger.info("Loaded fastembed reranker %s successfully", settings.reranker_model)
        except Exception as exc:
            logger.warning(
                "fastembed reranker load failed (%s); falling back to RRF + Boost without cross-encoder",
                exc,
            )
            self._backend = "unavailable"

    @property
    def backend_name(self) -> str:
        self._ensure_loaded()
        return self._backend

    def rerank(self, query: str, documents: List[str]) -> Tuple[Optional[List[float]], int]:
        """Return (sigmoid_scores_in_0_1, elapsed_ms), or (None, elapsed_ms) on fallback."""
        if not documents:
            return [], 0
        self._ensure_loaded()
        if self._backend != "fastembed" or self._model is None:
            return None, 0

        t0 = time.perf_counter()
        try:
            raw_logits = list(self._model.rerank(query, documents))
            scores = [_sigmoid(float(v)) for v in raw_logits]
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return scores, elapsed_ms
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            logger.warning("Cross-encoder rerank failed (%s); falling back to RRF + Boost", exc)
            return None, elapsed_ms


reranker = Reranker()
