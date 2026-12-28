"""13.2 / 13.3 – LLM retries, rate limiting, concurrency and token usage.

These tests drive the real OpenAI SDK retry logic through a mocked HTTP
transport; no request leaves the machine.
"""
import asyncio

import httpx2
import openai
import pytest
from langchain_core.messages import HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI

from app.core.context import trial_id_var
from app.core.errors import LLMTokenLimitError, classify_exception
from app.core.metrics import metrics
from app.llm import openai_client
from app.llm.openai_client import build_http_async_client, build_llm, estimate_input_tokens


COMPLETION = {
    "id": "c1", "object": "chat.completion", "created": 0, "model": "gpt-4.1-mini",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                 "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
}


def _llm_with_responses(responses, max_retries=2):
    """LLM whose HTTP layer returns the given responses in order."""
    calls = []

    def handler(request):
        calls.append(request)
        status, headers, body = responses[min(len(calls) - 1, len(responses) - 1)]
        return httpx2.Response(status, headers=headers, json=body)

    client = build_http_async_client(transport=httpx2.MockTransport(handler))
    llm = build_llm(api_key="sk-test-not-real", max_retries=max_retries,
                    timeout=5, http_async_client=client)
    return llm, calls


RATE_LIMITED = (429, {"retry-after-ms": "20"},
                {"error": {"message": "Rate limit reached", "type": "rate_limit_error"}})
SERVER_ERROR = (500, {"retry-after-ms": "20"}, {"error": {"message": "boom", "type": "server_error"}})
OK = (200, {}, COMPLETION)


@pytest.mark.asyncio(loop_scope="session")
async def test_rate_limit_is_retried_then_succeeds_and_usage_recorded():
    metrics.reset()
    llm, calls = _llm_with_responses([RATE_LIMITED, OK])

    token = trial_id_var.set(4242)
    try:
        result = await llm.ainvoke([HumanMessage(content="hello")])
    finally:
        trial_id_var.reset(token)

    assert result.content == "ok"
    assert len(calls) == 2  # one retry, honouring retry-after-ms

    snapshot = metrics.snapshot()
    assert snapshot["llm"]["requests"] == 1
    assert snapshot["llm"]["http_attempts"] == 2
    assert snapshot["llm"]["retries"] == 1
    assert snapshot["llm"]["input_tokens"] == 120
    assert snapshot["llm"]["output_tokens"] == 30
    assert metrics.trial_usage(4242)["input_tokens"] == 120
    assert metrics.counter("llm_http_transient_responses", status=429) == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_retries_are_bounded_and_failure_is_classified():
    metrics.reset()
    llm, calls = _llm_with_responses([SERVER_ERROR], max_retries=2)

    with pytest.raises(openai.InternalServerError) as raised:
        await llm.ainvoke([HumanMessage(content="hello")])

    assert len(calls) == 3  # 1 attempt + 2 retries, then stop
    assert metrics.counter("llm_errors", type="InternalServerError") == 1
    assert classify_exception(raised.value).code == "llm_provider_error"


@pytest.mark.asyncio(loop_scope="session")
async def test_rate_limit_exhaustion_maps_to_503_with_retry_after():
    llm, calls = _llm_with_responses([RATE_LIMITED], max_retries=1)

    with pytest.raises(openai.RateLimitError) as raised:
        await llm.ainvoke([HumanMessage(content="hello")])

    assert len(calls) == 2
    info = classify_exception(raised.value)
    assert info.status_code == 503
    assert info.code == "llm_rate_limited"
    assert "Retry-After" in info.headers


@pytest.mark.parametrize("status,expected_code", [
    (401, "llm_provider_configuration_error"),
    (400, "llm_request_rejected"),
])
@pytest.mark.asyncio(loop_scope="session")
async def test_permanent_errors_are_not_retried(status, expected_code):
    llm, calls = _llm_with_responses(
        [(status, {}, {"error": {"message": "nope", "type": "invalid_request_error"}})],
        max_retries=3,
    )

    with pytest.raises(openai.APIStatusError) as raised:
        await llm.ainvoke([HumanMessage(content="hello")])

    assert len(calls) == 1
    assert classify_exception(raised.value).code == expected_code


@pytest.mark.asyncio(loop_scope="session")
async def test_context_length_error_is_classified_as_token_limit():
    llm, calls = _llm_with_responses([(400, {}, {"error": {
        "message": "maximum context length exceeded", "type": "invalid_request_error",
        "code": "context_length_exceeded"}})])

    with pytest.raises(openai.BadRequestError) as raised:
        await llm.ainvoke([HumanMessage(content="hello")])

    assert len(calls) == 1
    info = classify_exception(raised.value)
    assert (info.status_code, info.code) == (422, "llm_token_limit_exceeded")


@pytest.mark.asyncio(loop_scope="session")
async def test_oversized_request_is_rejected_before_calling_provider(monkeypatch):
    metrics.reset()
    monkeypatch.setattr(openai_client.settings, "LLM_MAX_INPUT_TOKENS", 100)
    llm, calls = _llm_with_responses([OK])

    with pytest.raises(LLMTokenLimitError):
        await llm.ainvoke([HumanMessage(content="x" * 2000)])

    assert calls == []  # never sent, never truncated
    assert metrics.counter("llm_requests_rejected", reason="token_limit") == 1


def test_token_estimate_counts_content_and_tool_calls():
    small = estimate_input_tokens([HumanMessage(content="a" * 400)])
    assert small == 100 + 4
    with_tools = estimate_input_tokens([HumanMessage(content="a" * 400)], extra=[{"x": "y" * 400}])
    assert with_tools > small


@pytest.mark.asyncio(loop_scope="session")
async def test_concurrency_is_limited_per_process(monkeypatch):
    monkeypatch.setattr(openai_client.settings, "LLM_MAX_CONCURRENCY", 2)
    monkeypatch.setattr(openai_client, "_semaphore_state", {"loop": None, "semaphore": None})

    state = {"active": 0, "peak": 0}

    async def fake_agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        await asyncio.sleep(0.05)
        state["active"] -= 1
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    monkeypatch.setattr(ChatOpenAI, "_agenerate", fake_agenerate)
    llm = build_llm(api_key="sk-test-not-real")

    await asyncio.gather(*(llm.ainvoke([HumanMessage(content="hi")]) for _ in range(6)))

    assert state["peak"] == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_shared_llm_keeps_previous_defaults():
    llm = openai_client.llm
    assert llm.max_retries == 2
    assert llm.request_timeout == 30.0
    assert llm.temperature == 0.2
    assert isinstance(llm, ChatOpenAI)  # agents' bind_tools / structured output unchanged
