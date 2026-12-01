from __future__ import annotations

import json
import logging
import os
import resource
import sys
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from clubs_discount_tracking.models import utc_now_iso


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class _RingBufferHandler(logging.Handler):
    """Keeps the last N warning/error records in memory for `/v1/diagnostics` & `get_diagnostics`."""

    def __init__(self, maxlen: int = 50) -> None:
        super().__init__(level=logging.WARNING)
        self._buf: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "ts": utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            entry["fields"] = extra_fields
        with self._lock:
            self._buf.append(entry)

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._buf)[-limit:]


_ring_handler = _RingBufferHandler(maxlen=100)


def setup_logging(
    *,
    log_dir: Path,
    level: str = "INFO",
    json_format: bool = False,
    stderr_enabled: bool = True,
) -> Path:
    """
    Configure rotating file logging + stderr logging (NEVER stdout so stdio MCP stays clean).
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "clubs-discount-tracking.log"

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    # Clear existing handlers except our ring buffer
    for h in list(root.handlers):
        if h is not _ring_handler:
            root.removeHandler(h)

    formatter: logging.Formatter
    if json_format:
        formatter = _JsonFormatter()
    else:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if stderr_enabled:
        err_handler = logging.StreamHandler(sys.stderr)
        err_handler.setFormatter(formatter)
        root.addHandler(err_handler)

    if _ring_handler not in root.handlers:
        root.addHandler(_ring_handler)

    # Quiet noisy third-party loggers unless DEBUG
    if level.upper() != "DEBUG":
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    return log_file


def get_recent_error_logs(limit: int = 20) -> list[dict[str, Any]]:
    return _ring_handler.recent(limit=limit)


def get_process_rss_mb() -> float:
    """Current/peak RSS in MB (Linux: /proc/self/status VmRSS if available, else ru_maxrss)."""
    proc_status = Path("/proc/self/status")
    if proc_status.exists():
        try:
            for line in proc_status.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 2)
        except Exception:
            pass
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS returns bytes; Linux returns KiB
    if sys.platform == "darwin":
        return round(usage / (1024 * 1024), 2)
    return round(usage / 1024.0, 2)


class MetricsRegistry:
    """
    Lightweight, zero-dependency thread-safe metrics collector emitting
    Prometheus exposition text (`/metrics`) and JSON snapshots (`/v1/diagnostics`).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.monotonic()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._latencies_ms: dict[str, deque[float]] = {}
        self._zero_result_queries: deque[dict[str, Any]] = deque(maxlen=30)

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = (name, tuple(sorted((k, str(v)) for k, v in labels.items())))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def observe_latency(self, bucket: str, duration_ms: float) -> None:
        with self._lock:
            q = self._latencies_ms.setdefault(bucket, deque(maxlen=500))
            q.append(round(duration_ms, 2))

    def record_zero_result(self, kind: str, query: str) -> None:
        with self._lock:
            self._zero_result_queries.append(
                {"ts": utc_now_iso(), "kind": kind, "query": query[:120]}
            )

    def latency_stats(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        with self._lock:
            for bucket, vals in self._latencies_ms.items():
                if not vals:
                    continue
                s = sorted(vals)
                n = len(s)
                out[bucket] = {
                    "count": n,
                    "p50_ms": s[int(n * 0.50)],
                    "p95_ms": s[min(n - 1, int(n * 0.95))],
                    "max_ms": s[-1],
                }
        return out

    def recent_zero_results(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._zero_result_queries)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counters_out = [
                {"name": name, "labels": dict(lbls), "value": val}
                for (name, lbls), val in sorted(self._counters.items())
            ]
        return {
            "uptime_seconds": round(time.monotonic() - self.started_at, 1),
            "process_rss_mb": get_process_rss_mb(),
            "pid": os.getpid(),
            "counters": counters_out,
            "latencies": self.latency_stats(),
            "recent_zero_result_queries": self.recent_zero_results(),
        }

    def render_prometheus(self, extra_gauges: dict[str, float] | None = None) -> str:
        lines: list[str] = [
            "# HELP cdt_process_rss_megabytes Process resident memory in MB",
            "# TYPE cdt_process_rss_megabytes gauge",
            f"cdt_process_rss_megabytes {get_process_rss_mb()}",
            "# HELP cdt_uptime_seconds Process uptime in seconds",
            "# TYPE cdt_uptime_seconds gauge",
            f"cdt_uptime_seconds {round(time.monotonic() - self.started_at, 1)}",
        ]
        for gname, gval in (extra_gauges or {}).items():
            lines.append(f"# TYPE {gname} gauge")
            lines.append(f"{gname} {gval}")

        with self._lock:
            for (name, lbls), val in sorted(self._counters.items()):
                if lbls:
                    lbl_str = ",".join(f'{k}="{v}"' for k, v in lbls)
                    lines.append(f"{name}{{{lbl_str}}} {val}")
                else:
                    lines.append(f"{name} {val}")

        for bucket, st in self.latency_stats().items():
            lines.append(f'cdt_latency_ms{{op="{bucket}",quantile="0.5"}} {st["p50_ms"]}')
            lines.append(f'cdt_latency_ms{{op="{bucket}",quantile="0.95"}} {st["p95_ms"]}')
            lines.append(f'cdt_latency_ms{{op="{bucket}",quantile="max"}} {st["max_ms"]}')

        return "\n".join(lines) + "\n"


_global_metrics = MetricsRegistry()


def get_metrics() -> MetricsRegistry:
    return _global_metrics
