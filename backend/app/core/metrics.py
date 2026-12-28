"""In-process metrics.

Values are kept in memory for the current process only: they reset on
restart and are not aggregated across several workers. They are exposed
through the key-protected /api/metrics endpoint and summarised in logs.
"""
import threading
from collections import OrderedDict, defaultdict

from app.config.settings import settings

_MAX_TRACKED_TRIALS = 500


def _key(name: str, labels: dict) -> str:
    if not labels:
        return name
    rendered = ",".join(f"{k}={labels[k]}" for k in sorted(labels))
    return f"{name}{{{rendered}}}"


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._counters = defaultdict(int)
            self._timings = {}
            self._trial_usage = OrderedDict()
            self._active_executions = {}

    # -- counters and timings -------------------------------------------
    def inc(self, name: str, amount: int = 1, **labels) -> None:
        with self._lock:
            self._counters[_key(name, labels)] += amount

    def counter(self, name: str, **labels) -> int:
        with self._lock:
            return self._counters.get(_key(name, labels), 0)

    def observe(self, name: str, seconds: float, **labels) -> None:
        key = _key(name, labels)
        with self._lock:
            timing = self._timings.setdefault(
                key, {"count": 0, "total_seconds": 0.0, "max_seconds": 0.0}
            )
            timing["count"] += 1
            timing["total_seconds"] += seconds
            timing["max_seconds"] = max(timing["max_seconds"], seconds)

    # -- LLM token usage -------------------------------------------------
    def record_llm_usage(
        self,
        trial_id: int | None,
        input_tokens: int,
        output_tokens: int,
        node: str | None = None,
    ) -> None:
        self.inc("llm_input_tokens", input_tokens)
        self.inc("llm_output_tokens", output_tokens)
        if node:
            self.inc("llm_input_tokens_by_node", input_tokens, node=node)
            self.inc("llm_output_tokens_by_node", output_tokens, node=node)

        if trial_id is None:
            return

        with self._lock:
            usage = self._trial_usage.pop(trial_id, None) or {
                "requests": 0, "input_tokens": 0, "output_tokens": 0
            }
            usage["requests"] += 1
            usage["input_tokens"] += input_tokens
            usage["output_tokens"] += output_tokens
            self._trial_usage[trial_id] = usage
            while len(self._trial_usage) > _MAX_TRACKED_TRIALS:
                self._trial_usage.popitem(last=False)

    def trial_usage(self, trial_id: int) -> dict:
        with self._lock:
            usage = dict(self._trial_usage.get(trial_id) or {
                "requests": 0, "input_tokens": 0, "output_tokens": 0
            })
        usage["estimated_cost_usd"] = estimate_cost(
            usage["input_tokens"], usage["output_tokens"]
        )
        return usage

    # -- active executions -----------------------------------------------
    def execution_started(self, trial_id: int, kind: str) -> None:
        with self._lock:
            self._active_executions[trial_id] = kind

    def execution_finished(self, trial_id: int) -> None:
        with self._lock:
            self._active_executions.pop(trial_id, None)

    def active_executions(self) -> dict:
        with self._lock:
            return dict(self._active_executions)

    # -- export ------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            counters = dict(self._counters)
            timings = {
                key: {
                    **value,
                    "avg_seconds": (
                        value["total_seconds"] / value["count"]
                        if value["count"] else 0.0
                    ),
                }
                for key, value in self._timings.items()
            }
            trial_usage = {str(k): dict(v) for k, v in self._trial_usage.items()}
            active = dict(self._active_executions)

        requests = counters.get("llm_requests", 0)
        attempts = counters.get("llm_http_attempts", 0)

        return {
            "counters": counters,
            "timings": timings,
            "llm": {
                "requests": requests,
                "http_attempts": attempts,
                # Each request makes one attempt; anything beyond is a retry
                # performed by the OpenAI SDK.
                "retries": max(attempts - requests, 0),
                "input_tokens": counters.get("llm_input_tokens", 0),
                "output_tokens": counters.get("llm_output_tokens", 0),
                "estimated_cost_usd": estimate_cost(
                    counters.get("llm_input_tokens", 0),
                    counters.get("llm_output_tokens", 0),
                ),
                "pricing_configured": _pricing_configured(),
            },
            "trial_llm_usage": trial_usage,
            "active_executions": active,
            "scope": "per-process, in-memory, reset on restart",
        }


def _pricing_configured() -> bool:
    return (
        settings.OPENAI_INPUT_COST_PER_1M_TOKENS is not None
        and settings.OPENAI_OUTPUT_COST_PER_1M_TOKENS is not None
    )


def estimate_cost(input_tokens: int, output_tokens: int) -> float | None:
    """Cost from configured pricing only; None when pricing is not set."""
    if not _pricing_configured():
        return None
    return round(
        input_tokens / 1_000_000 * settings.OPENAI_INPUT_COST_PER_1M_TOKENS
        + output_tokens / 1_000_000 * settings.OPENAI_OUTPUT_COST_PER_1M_TOKENS,
        6,
    )


metrics = Metrics()
