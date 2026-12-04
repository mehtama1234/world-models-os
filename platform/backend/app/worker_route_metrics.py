"""Low-cardinality process-local metrics for worker routing outcomes."""

from collections import defaultdict
from threading import Lock


ROUTE_OUTCOMES = ("success", "fallback", "failed", "no_candidate", "overloaded")
ATTEMPT_RESULTS = ("success", "error")


class WorkerRouteMetrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self._routes: dict[str, int] = defaultdict(int)
        self._attempts: dict[str, int] = defaultdict(int)

    def observe_route(self, outcome: str, attempt_results: list[str] | tuple[str, ...] = ()) -> None:
        if outcome not in ROUTE_OUTCOMES:
            raise ValueError("unknown worker route outcome")
        if any(result not in ATTEMPT_RESULTS for result in attempt_results):
            raise ValueError("unknown worker attempt result")
        with self._lock:
            self._routes[outcome] += 1
            for result in attempt_results:
                self._attempts[result] += 1

    def render(self) -> str:
        with self._lock:
            routes = dict(self._routes)
            attempts = dict(self._attempts)
        lines = [
            "# HELP worldos_worker_routes_total Worker route outcomes by bounded outcome.",
            "# TYPE worldos_worker_routes_total counter",
        ]
        lines.extend(
            f'worldos_worker_routes_total{{outcome="{outcome}"}} {routes.get(outcome, 0)}'
            for outcome in ROUTE_OUTCOMES
        )
        lines.extend([
            "# HELP worldos_worker_route_attempts_total Worker invocation attempts by result.",
            "# TYPE worldos_worker_route_attempts_total counter",
        ])
        lines.extend(
            f'worldos_worker_route_attempts_total{{result="{result}"}} {attempts.get(result, 0)}'
            for result in ATTEMPT_RESULTS
        )
        return "\n".join(lines) + "\n"


worker_route_metrics = WorkerRouteMetrics()
