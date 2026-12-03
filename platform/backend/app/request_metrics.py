"""Low-cardinality, process-local Prometheus metrics for HTTP operations."""

from collections import defaultdict
from threading import Lock


LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
KNOWN_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class RequestMetrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self._counts: dict[tuple[str, str, int], int] = defaultdict(int)
        self._duration_sum: dict[tuple[str, str, int], float] = defaultdict(float)
        self._duration_buckets: dict[tuple[str, str, int, float], int] = defaultdict(int)

    def observe(self, method: str, route: str, status: int, duration_seconds: float) -> None:
        normalized_method = method.upper() if method.upper() in KNOWN_METHODS else "OTHER"
        key = (normalized_method, route, status)
        with self._lock:
            self._counts[key] += 1
            self._duration_sum[key] += duration_seconds
            for boundary in LATENCY_BUCKETS:
                if duration_seconds <= boundary:
                    self._duration_buckets[(*key, boundary)] += 1

    def render(self) -> str:
        lines = [
            "# HELP worldos_http_requests_total Completed HTTP requests.",
            "# TYPE worldos_http_requests_total counter",
        ]
        with self._lock:
            keys = sorted(self._counts)
            counts = dict(self._counts)
            duration_sums = dict(self._duration_sum)
            duration_buckets = dict(self._duration_buckets)

        for method, route, status in keys:
            labels = (
                f'method="{_escape_label(method)}",'
                f'route="{_escape_label(route)}",status="{status}"'
            )
            lines.append(f"worldos_http_requests_total{{{labels}}} {counts[(method, route, status)]}")

        lines.extend(
            [
                "# HELP worldos_http_request_duration_seconds HTTP request duration in seconds.",
                "# TYPE worldos_http_request_duration_seconds histogram",
            ]
        )
        for method, route, status in keys:
            key = (method, route, status)
            labels = (
                f'method="{_escape_label(method)}",'
                f'route="{_escape_label(route)}",status="{status}"'
            )
            for boundary in LATENCY_BUCKETS:
                count = duration_buckets.get((*key, boundary), 0)
                lines.append(
                    f'worldos_http_request_duration_seconds_bucket{{{labels},le="{boundary:g}"}} {count}'
                )
            lines.append(
                f'worldos_http_request_duration_seconds_bucket{{{labels},le="+Inf"}} '
                f'{counts[key]}'
            )
            lines.append(
                f"worldos_http_request_duration_seconds_sum{{{labels}}} "
                f"{duration_sums[key]:.9f}"
            )
            lines.append(
                f"worldos_http_request_duration_seconds_count{{{labels}}} {counts[key]}"
            )
        return "\n".join(lines) + "\n"


request_metrics = RequestMetrics()
