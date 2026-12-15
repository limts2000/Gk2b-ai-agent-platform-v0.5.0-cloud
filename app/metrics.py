"""Minimal Prometheus text-format metrics (no third-party dependency)."""
from __future__ import annotations

import threading

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_LOCK = threading.Lock()
_REQUESTS: dict[tuple, int] = {}
_DURATION: dict[str, list] = {}   # route -> [bucket counts..., +Inf, sum, count]
_EVENTS: dict[str, int] = {}
_GAUGES: dict[str, float] = {}


def observe_request(route: str, method: str, status: int, seconds: float) -> None:
    with _LOCK:
        key = (route, method, str(status))
        _REQUESTS[key] = _REQUESTS.get(key, 0) + 1
        row = _DURATION.setdefault(route, [0] * (len(BUCKETS) + 1) + [0.0, 0])
        for i, bound in enumerate(BUCKETS):
            if seconds <= bound:
                row[i] += 1
        row[len(BUCKETS)] += 1          # +Inf
        row[-2] += seconds
        row[-1] += 1


def count_event(name: str, amount: int = 1) -> None:
    with _LOCK:
        _EVENTS[name] = _EVENTS.get(name, 0) + amount


def set_gauge(name: str, value: float) -> None:
    with _LOCK:
        _GAUGES[name] = value


def reset() -> None:
    with _LOCK:
        _REQUESTS.clear(); _DURATION.clear(); _EVENTS.clear(); _GAUGES.clear()


def render() -> str:
    lines = [
        "# HELP gk2b_http_requests_total HTTP requests by route/method/status.",
        "# TYPE gk2b_http_requests_total counter",
    ]
    with _LOCK:
        for (route, method, status), n in sorted(_REQUESTS.items()):
            lines.append(
                f'gk2b_http_requests_total{{route="{route}",method="{method}",status="{status}"}} {n}')
        lines += ["# HELP gk2b_http_request_duration_seconds Request latency.",
                  "# TYPE gk2b_http_request_duration_seconds histogram"]
        for route, row in sorted(_DURATION.items()):
            for i, bound in enumerate(BUCKETS):
                lines.append(
                    f'gk2b_http_request_duration_seconds_bucket{{route="{route}",le="{bound}"}} {row[i]}')
            lines.append(
                f'gk2b_http_request_duration_seconds_bucket{{route="{route}",le="+Inf"}} {row[len(BUCKETS)]}')
            lines.append(f'gk2b_http_request_duration_seconds_sum{{route="{route}"}} {row[-2]:.6f}')
            lines.append(f'gk2b_http_request_duration_seconds_count{{route="{route}"}} {row[-1]}')
        lines += ["# HELP gk2b_events_total Application events (quota, llm, tiles...).",
                  "# TYPE gk2b_events_total counter"]
        for name, n in sorted(_EVENTS.items()):
            lines.append(f'gk2b_events_total{{event="{name}"}} {n}')
        for name, value in sorted(_GAUGES.items()):
            lines += [f"# TYPE gk2b_{name} gauge", f"gk2b_{name} {value}"]
    return "\n".join(lines) + "\n"
