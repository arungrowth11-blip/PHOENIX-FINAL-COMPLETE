from __future__ import annotations

import threading
import time
from collections import Counter


class RequestMetrics:
    """Dependency-free metrics with bounded cardinality and constant memory."""
    def __init__(self):
        self._lock = threading.Lock()
        self._counts: Counter[tuple[str, str]] = Counter()
        self._duration_sum: Counter[tuple[str, str]] = Counter()
        self._duration_count: Counter[tuple[str, str]] = Counter()
        self._in_flight = 0
        self._uptime_started = time.time()

    def begin(self) -> float:
        with self._lock:
            self._in_flight += 1
        return time.perf_counter()

    def finish(self, method: str, route_template: str, status_code: int, started: float) -> None:
        # Use framework route templates only; never label by raw URL, symbol, email, or user ID.
        route = (route_template or "unmatched")[:100]
        key = (method.upper()[:8], f"{status_code // 100}xx:{route}")
        duration = max(0.0, time.perf_counter() - started)
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._counts[key] += 1
            self._duration_sum[key] += duration
            self._duration_count[key] += 1

    def prometheus_text(self) -> str:
        with self._lock:
            counts = dict(self._counts)
            duration_sum = dict(self._duration_sum)
            duration_count = dict(self._duration_count)
            inflight = self._in_flight
            uptime = max(0.0, time.time() - self._uptime_started)
        lines = [
            "# HELP nexus_process_uptime_seconds Process uptime.",
            "# TYPE nexus_process_uptime_seconds gauge",
            f"nexus_process_uptime_seconds {uptime:.3f}",
            "# HELP nexus_http_in_flight_requests Current in-flight HTTP requests.",
            "# TYPE nexus_http_in_flight_requests gauge",
            f"nexus_http_in_flight_requests {inflight}",
            "# HELP nexus_http_requests_total Completed HTTP requests.",
            "# TYPE nexus_http_requests_total counter",
        ]
        for (method, route), value in sorted(counts.items()):
            safe_route = route.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'nexus_http_requests_total{{method="{method}",route="{safe_route}"}} {value}')
        lines.extend([
            "# HELP nexus_http_request_duration_seconds_sum Total request duration.",
            "# TYPE nexus_http_request_duration_seconds_sum counter",
        ])
        for (method, route), value in sorted(duration_sum.items()):
            safe_route = route.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'nexus_http_request_duration_seconds_sum{{method="{method}",route="{safe_route}"}} {value:.6f}')
        lines.extend([
            "# HELP nexus_http_request_duration_seconds_count Number of observations.",
            "# TYPE nexus_http_request_duration_seconds_count counter",
        ])
        for (method, route), value in sorted(duration_count.items()):
            safe_route = route.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'nexus_http_request_duration_seconds_count{{method="{method}",route="{safe_route}"}} {value}')
        return "\n".join(lines) + "\n"


metrics = RequestMetrics()
