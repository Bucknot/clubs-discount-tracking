from __future__ import annotations

import gc
import logging
import threading
import time
from typing import Iterable

from clubs_discount_tracking.observability import get_metrics, get_process_rss_mb

logger = logging.getLogger(__name__)


class LazyLocalEmbedder:
    """
    100% local ONNX multilingual embedder (default: intfloat/multilingual-e5-small, 384-dim).
    - Loads lazily on first embed call (0 MB RAM until semantic search is actually used).
    - Auto-unloads after `idle_unload_seconds` of inactivity to keep shared VM RAM minimal.
    - Respects E5 prompt prefixes ('query: ' / 'passage: ') for maximum Hebrew+English accuracy.
    """

    def __init__(
        self,
        model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        threads: int = 2,
        idle_unload_seconds: int = 120,
        enabled: bool = True,
    ) -> None:
        self.model_name = model_name
        self.threads = threads
        self.idle_unload_seconds = idle_unload_seconds
        self.enabled = enabled
        self._model = None
        self._lock = threading.Lock()
        self._unload_timer: threading.Timer | None = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def _ensure_loaded(self):
        if not self.enabled:
            return None
        with self._lock:
            if self._unload_timer is not None:
                self._unload_timer.cancel()
                self._unload_timer = None
            if self._model is None:
                from fastembed import TextEmbedding

                t0 = time.perf_counter()
                rss_before = get_process_rss_mb()
                logger.info("Loading local ONNX embedder %s (threads=%d, rss=%.1fMB)", self.model_name, self.threads, rss_before)
                self._model = TextEmbedding(model_name=self.model_name, threads=self.threads)
                load_ms = (time.perf_counter() - t0) * 1000.0
                rss_after = get_process_rss_mb()
                get_metrics().inc("cdt_embedder_loads_total")
                get_metrics().observe_latency("embedder_load", load_ms)
                logger.info(
                    "Loaded ONNX embedder %s in %.1fms (rss %.1fMB -> %.1fMB)",
                    self.model_name,
                    load_ms,
                    rss_before,
                    rss_after,
                )
            self._schedule_unload_locked()
            return self._model

    def _schedule_unload_locked(self) -> None:
        if self.idle_unload_seconds <= 0:
            return
        self._unload_timer = threading.Timer(self.idle_unload_seconds, self.unload)
        self._unload_timer.daemon = True
        self._unload_timer.start()

    def unload(self) -> None:
        with self._lock:
            if self._unload_timer is not None:
                self._unload_timer.cancel()
                self._unload_timer = None
            if self._model is not None:
                rss_before = get_process_rss_mb()
                self._model = None
                gc.collect()
                rss_after = get_process_rss_mb()
                get_metrics().inc("cdt_embedder_unloads_total")
                logger.info("Unloaded idle ONNX embedder (rss %.1fMB -> %.1fMB)", rss_before, rss_after)

    def embed_query(self, query: str) -> list[float] | None:
        if not self.enabled or not query.strip():
            return None
        try:
            model = self._ensure_loaded()
            if model is None:
                return None
            t0 = time.perf_counter()
            text = f"query: {query.strip()}" if "e5" in self.model_name.lower() else query.strip()
            vec = next(model.embed([text]))
            get_metrics().observe_latency("embed_query", (time.perf_counter() - t0) * 1000.0)
            return [float(x) for x in vec]
        except Exception as exc:
            logger.warning("Local semantic query embedding unavailable: %s", exc)
            return None

    def embed_passages(self, passages: Iterable[str], batch_size: int = 32) -> list[list[float]]:
        items = list(passages)
        if not self.enabled or not items:
            return []
        model = self._ensure_loaded()
        if model is None:
            return []
        is_e5 = "e5" in self.model_name.lower()
        prefixed = [f"passage: {p.strip()}" if is_e5 else p.strip() for p in items]
        vectors: list[list[float]] = []
        for vec in model.embed(prefixed, batch_size=batch_size):
            vectors.append([float(x) for x in vec])
        return vectors
