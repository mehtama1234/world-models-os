"""Persistent low-cardinality counters for worker routing outcomes."""

from collections import defaultdict
from threading import Lock

from . import db


ROUTE_OUTCOMES = ("success", "fallback", "failed", "no_candidate", "overloaded")
ATTEMPT_RESULTS = ("success", "error")


class WorkerRouteMetrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self._routes: dict[str, int] = defaultdict(int)
        self._attempts: dict[str, int] = defaultdict(int)

    def observe_route(self, outcome: str, attempt_results: list[str] | tuple[str, ...] = (), *, conn=None) -> None:
        if outcome not in ROUTE_OUTCOMES:
            raise ValueError("unknown worker route outcome")
        if any(result not in ATTEMPT_RESULTS for result in attempt_results):
            raise ValueError("unknown worker attempt result")
        increments = {f"route:{outcome}": 1}
        for result in attempt_results:
            key = f"attempt:{result}"
            increments[key] = increments.get(key, 0) + 1
        if conn is not None:
            db.increment_worker_route_counters(conn, increments)
            return
        try:
            with db.engine.begin() as active:
                db.increment_worker_route_counters(active, increments)
        except Exception:
            # Metrics must not turn an overloaded request into an application failure.
            self._observe_volatile(outcome, attempt_results)

    def _observe_volatile(self, outcome: str, attempt_results: list[str] | tuple[str, ...]) -> None:
        with self._lock:
            self._routes[outcome] += 1
            for result in attempt_results:
                self._attempts[result] += 1

    def render(self, engine=None) -> str:
        counters = {}
        storage_available = 0
        if engine is not None:
            try:
                with engine.connect() as conn:
                    counters = db.read_worker_route_counters(conn)
                storage_available = 1
            except Exception:
                counters = {}
        with self._lock:
            for outcome, value in self._routes.items():
                counters[f"route:{outcome}"] = counters.get(f"route:{outcome}", 0) + value
            for result, value in self._attempts.items():
                counters[f"attempt:{result}"] = counters.get(f"attempt:{result}", 0) + value
        lines = [
            "# HELP worldos_worker_routes_total Worker route outcomes by bounded outcome.",
            "# TYPE worldos_worker_routes_total counter",
        ]
        lines.extend(
            f'worldos_worker_routes_total{{outcome="{outcome}"}} {counters.get(f"route:{outcome}", 0)}'
            for outcome in ROUTE_OUTCOMES
        )
        lines.extend([
            "# HELP worldos_worker_route_attempts_total Worker invocation attempts by result.",
            "# TYPE worldos_worker_route_attempts_total counter",
        ])
        lines.extend(
            f'worldos_worker_route_attempts_total{{result="{result}"}} {counters.get(f"attempt:{result}", 0)}'
            for result in ATTEMPT_RESULTS
        )
        lines.extend([
            "# HELP worldos_worker_route_metrics_storage_available Whether durable worker-route counters were read from the application database.",
            "# TYPE worldos_worker_route_metrics_storage_available gauge",
            f"worldos_worker_route_metrics_storage_available {storage_available}",
        ])
        return "\n".join(lines) + "\n"


worker_route_metrics = WorkerRouteMetrics()
