"""Shared ChatOpenAI client with reliability and cost safeguards.

Agents keep using the module-level ``llm`` exactly as before (``bind_tools``,
``with_structured_output``, ``ainvoke``). Every request made through it:

* waits for a per-process concurrency slot (LLM_MAX_CONCURRENCY),
* is rejected (never truncated) when its estimated input exceeds
  LLM_MAX_INPUT_TOKENS,
* records request counts, latency, errors and token usage (globally, per
  trial and per LangGraph node).

Retries are performed only by the OpenAI SDK (``max_retries``): exponential
backoff from 0.5s up to 8s with 0-25% jitter, honouring the provider's
Retry-After headers, and only for connection errors, 408, 409, 429 and 5xx.
Authentication and invalid-request errors are not retried.
"""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

import openai
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from app.config.settings import settings
from app.core.context import trial_id_var
from app.core.errors import LLMTokenLimitError
from app.core.metrics import metrics

logger = logging.getLogger(__name__)

_CHARS_PER_TOKEN = 4
_PER_MESSAGE_OVERHEAD_TOKENS = 4

_semaphore_state: dict = {"loop": None, "semaphore": None}

# Set while a managed request holds a slot, so an internal _agenerate ->
# _astream delegation (streaming=True) does not acquire a second slot.
_inside_managed_call: ContextVar[bool] = ContextVar("inside_managed_call", default=False)


def _get_semaphore() -> asyncio.Semaphore:
    """One semaphore per event loop (tests may run several loops)."""
    loop = asyncio.get_running_loop()
    if _semaphore_state["loop"] is not loop:
        _semaphore_state["loop"] = loop
        _semaphore_state["semaphore"] = asyncio.Semaphore(
            max(1, settings.LLM_MAX_CONCURRENCY)
        )
    return _semaphore_state["semaphore"]


@asynccontextmanager
async def _llm_slot():
    if _inside_managed_call.get():
        yield False
        return
    async with _get_semaphore():
        token = _inside_managed_call.set(True)
        try:
            yield True
        finally:
            _inside_managed_call.reset(token)


def estimate_input_tokens(messages: list[BaseMessage], extra: Any = None) -> int:
    """Approximate token count (~4 characters per token).

    Deliberately simple and offline: it is a safety cap against runaway
    requests, not a billing figure. Actual usage is taken from the provider
    response.
    """
    characters = 0
    for message in messages:
        content = message.content
        characters += len(content if isinstance(content, str) else json.dumps(content, default=str))
        tool_calls = getattr(message, "tool_calls", None)
        if tool_calls:
            characters += len(json.dumps(tool_calls, default=str))
    if extra:
        characters += len(json.dumps(extra, default=str))
    return characters // _CHARS_PER_TOKEN + _PER_MESSAGE_OVERHEAD_TOKENS * len(messages)


def _node_name(run_manager) -> str | None:
    metadata = getattr(run_manager, "metadata", None) or {}
    return metadata.get("langgraph_node")


class ManagedChatOpenAI(ChatOpenAI):
    """ChatOpenAI with concurrency limiting, token guard and usage metrics."""

    def _check_input_size(self, messages, kwargs, node):
        estimated = estimate_input_tokens(messages, kwargs.get("tools"))
        if estimated > settings.LLM_MAX_INPUT_TOKENS:
            metrics.inc("llm_requests_rejected", reason="token_limit")
            logger.error(
                "LLM request rejected: estimated %s input tokens exceeds limit %s (node=%s)",
                estimated, settings.LLM_MAX_INPUT_TOKENS, node,
            )
            raise LLMTokenLimitError(
                "The request is too large for the configured AI model limits."
            )
        return estimated

    def _record_failure(self, exc: BaseException, node, started):
        metrics.inc("llm_errors", type=_error_type(exc))
        metrics.observe("llm_request_duration", time.perf_counter() - started)
        # Log the error type and status only: provider messages can echo
        # parts of the request.
        status = getattr(exc, "status_code", None)
        logger.warning(
            "LLM request failed: %s%s (node=%s)",
            _error_type(exc), f" status={status}" if status else "", node,
        )

    def _record_usage(self, input_tokens, output_tokens, node, started):
        metrics.observe("llm_request_duration", time.perf_counter() - started)
        metrics.record_llm_usage(trial_id_var.get(), input_tokens, output_tokens, node)
        logger.debug(
            "LLM usage: input=%s output=%s (node=%s)", input_tokens, output_tokens, node,
        )

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        node = _node_name(run_manager)

        async with _llm_slot() as outermost:
            if not outermost:
                return await super()._agenerate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )

            self._check_input_size(messages, kwargs, node)
            metrics.inc("llm_requests")
            started = time.perf_counter()
            try:
                result = await super()._agenerate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )
            except Exception as exc:
                self._record_failure(exc, node, started)
                raise

        input_tokens, output_tokens = _usage_from_result(result)
        self._record_usage(input_tokens, output_tokens, node, started)
        return result

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        node = _node_name(run_manager)

        async with _llm_slot() as outermost:
            if not outermost:
                async for chunk in super()._astream(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                ):
                    yield chunk
                return

            self._check_input_size(messages, kwargs, node)
            metrics.inc("llm_requests")
            started = time.perf_counter()
            input_tokens = output_tokens = 0
            try:
                async for chunk in super()._astream(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                ):
                    usage = getattr(chunk.message, "usage_metadata", None)
                    if usage:
                        input_tokens += usage.get("input_tokens", 0)
                        output_tokens += usage.get("output_tokens", 0)
                    yield chunk
            except Exception as exc:
                self._record_failure(exc, node, started)
                raise

        self._record_usage(input_tokens, output_tokens, node, started)


def _error_type(exc: BaseException) -> str:
    """Stable error name: LangChain re-raises some provider errors as
    wrapper subclasses (e.g. OpenAIAPIError), so report the OpenAI class."""
    for cls in type(exc).__mro__:
        if cls.__module__.startswith("openai"):
            return cls.__name__
    return type(exc).__name__


def _usage_from_result(result) -> tuple[int, int]:
    for generation in result.generations:
        usage = getattr(generation.message, "usage_metadata", None)
        if usage:
            return usage.get("input_tokens", 0), usage.get("output_tokens", 0)

    token_usage = (result.llm_output or {}).get("token_usage") or {}
    return token_usage.get("prompt_tokens", 0), token_usage.get("completion_tokens", 0)


# -- HTTP-level observability (does not change SDK retry behaviour) -----------
async def _on_llm_http_request(request) -> None:
    metrics.inc("llm_http_attempts")


async def _on_llm_http_response(response) -> None:
    status = response.status_code
    if status == 429 or status >= 500 or status in (408, 409):
        metrics.inc("llm_http_transient_responses", status=status)
        logger.warning(
            "AI provider returned HTTP %s (retry-after=%s); the SDK retries "
            "while attempts remain (max_retries=%s)",
            status,
            response.headers.get("retry-after-ms") or response.headers.get("retry-after") or "-",
            settings.OPENAI_MAX_RETRIES,
        )


def build_http_async_client(**kwargs):
    """OpenAI's default async HTTP client plus attempt-counting hooks."""
    return openai.DefaultAsyncHttpxClient(
        event_hooks={
            "request": [_on_llm_http_request],
            "response": [_on_llm_http_response],
        },
        **kwargs,
    )


def build_llm(**overrides) -> ManagedChatOpenAI:
    options = {
        "model": settings.OPENAI_MODEL,
        "api_key": settings.OPENAI_API_KEY,
        "temperature": 0.2,
        "max_retries": settings.OPENAI_MAX_RETRIES,
        "timeout": settings.OPENAI_TIMEOUT_SECONDS,
    }
    if settings.OPENAI_MAX_COMPLETION_TOKENS:
        options["max_tokens"] = settings.OPENAI_MAX_COMPLETION_TOKENS
    if "http_async_client" not in overrides:
        options["http_async_client"] = build_http_async_client()
    options.update(overrides)
    return ManagedChatOpenAI(**options)


llm = build_llm()
