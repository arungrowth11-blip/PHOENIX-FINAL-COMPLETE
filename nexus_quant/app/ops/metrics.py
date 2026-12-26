from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict


class RequestMetrics:
    """Small dependency-free process metrics collector with bounded label cardinality."""
    def __init__(self):
        self._lock = threading.Lock()
        self._counts: Counter[tuple[str, str]] = Counter()
        self._duration: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._in_flight = 0
        self._uptime_started = time.time()

    def begin(self):
        with self._lock:
            self._in_flight += 1
        return time.perf_counter()

    def finish(self, method: str, route_template: str, status_code: int, started: float):
        # Route labels are templates, never raw URLs/symbols/user IDs.
        route = route_template[:100] or "unmatched"
        key = (method.upper()[:8], f"{status_code // 100}xx:{route}")
        duration = max(0.0, time.perf_counter() - started)
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._counts[key] += 1
            self._duration[key].append(duration)

    def prometheus_text(self) -> str:
        with self._lock:
            counts = dict(self._counts)
            durations = {key: list(values) for key, values in self._duration.items()}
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
        lines.extend(["# HELP nexus_http_request_duration_seconds_sum Total request duration.",
                      "# TYPE nexus_http_request_duration_seconds_sum counter"])
        for (method, route), values in sorted(durations.items()):
            safe_route = route.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'nexus_http_request_duration_seconds_sum{{method="{method}",route="{safe_route}"}} {sum(values):.6f}')
        return "\n".join(lines) + "\n"


metrics = RequestMetrics()
