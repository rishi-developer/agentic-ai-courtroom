"""Module 14.1 – live courtroom dialogue streaming.

Covers the incremental JSON field extractor, the in-memory relay, the
multi-mode graph stream in trial_execution_service, a real LangGraph run with
a token-streaming fake chat model, and delivery through the SSE route.
No real LLM calls; all databases are temporary (conftest.isolated_db).
"""
import asyncio
import json
import random
import uuid

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from typing_extensions import TypedDict

from app.models import TrialEvent
from app.services import live_dialogue
from app.services import trial_execution_service as execution
from app.services.live_dialogue import (
    DialogueRelay,
    JsonFieldStreamer,
    dialogue_relay,
    utf16_length,
)
from app.services.trial_event_service import publish_trial_event

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _collect(streamer, text, chunk_sizes):
    result: dict[str, str] = {}
    position = 0
    for size in chunk_sizes:
        for name, piece in streamer.feed(text[position:position + size]):
            result[name] = result.get(name, "") + piece
        position += size
    for name, piece in streamer.feed(text[position:]):
        result[name] = result.get(name, "") + piece
    return result


# -- extractor ----------------------------------------------------------------
async def test_extractor_matches_json_for_any_chunking():
    document = {
        "agent": "prosecutor",
        "action": "opening_argument",
        "argument": 'Your Honor, the "CCTV" footage\nshows \\ the accused – café ✓ 😀 at 6\tPM.',
        "supporting_evidence": ["E001", "argument"],
        "challenged_argument": "not this one",
        "reasoning": "Because {braces} and [brackets] in text are fine.",
        "requires_response": True,
    }
    for ensure_ascii in (True, False):
        text = json.dumps(document, ensure_ascii=ensure_ascii)
        rng = random.Random(7)
        for _ in range(40):
            sizes = [rng.randint(1, 6) for _ in range(len(text) // 2)]
            got = _collect(JsonFieldStreamer(["argument", "reasoning"]), text, sizes)
            assert got == {"argument": document["argument"], "reasoning": document["reasoning"]}


async def test_extractor_joins_repeated_keys_and_ignores_array_strings():
    document = {"findings": [
        {"finding": "First finding.", "evidence_ids": ["finding"], "status": "supported"},
        {"finding": "Second finding.", "evidence_ids": [], "status": "uncertain"},
    ], "contradictions": ["finding"]}
    got = _collect(JsonFieldStreamer(["finding"]), json.dumps(document), [3] * 200)
    assert got == {"finding": "First finding.\n\nSecond finding."}


async def test_extractor_ignores_non_target_and_partial_input():
    streamer = JsonFieldStreamer(["response"])
    assert streamer.feed('{"witness_id": 1, "question": "Where were') == []
    assert streamer.feed(' you?", "response": "At the') == [("response", "At the")]
    assert streamer.feed(' office') == [("response", " office")]


# -- relay --------------------------------------------------------------------
def _drain(subscriber):
    items = []
    while not subscriber.queue.empty():
        items.append(subscriber.queue.get_nowait())
    return items


def _rebuild(items):
    """What a client reconstructs from snapshot + offset deltas."""
    text: dict[str, str] = {}
    for item in items:
        data = item["data"]
        if item["event"] == "agent_message_snapshot":
            text = dict(data["fields"])
        elif item["event"] == "agent_message_delta":
            current = text.get(data["field"], "")
            if data["offset"] == utf16_length(current):
                text[data["field"]] = current + data["text"]
    return text


async def test_relay_speaking_deltas_snapshot_and_finish():
    relay = DialogueRelay()
    early = relay.subscribe(1)
    relay.begin(1, "task-1", "prosecutor_opening", {"speaker": "prosecutor", "round": 1})
    first = _drain(early)
    assert first == [{"event": "agent_speaking", "data": {
        "stream_id": "task-1", "node": "prosecutor_opening", "speaker": "prosecutor", "round": 1}}]

    # Tool-calling rounds and free text are not speech.
    relay.feed(1, "prosecutor_opening", "tool-round", "")
    relay.feed(1, "prosecutor_opening", "free-text", "Let me look up the evidence.")
    relay.feed(1, "prosecutor_opening", "free-text", '{"argument": "no"}')
    # Tokens from another node are ignored.
    relay.feed(1, "defense_opening", "other", '{"argument": "wrong speaker"}')
    assert _drain(early) == []

    text = json.dumps({"agent": "prosecutor", "argument": "The evidence 😀 shows intent.", "reasoning": "r"})
    half = len(text) // 2
    relay.feed(1, "prosecutor_opening", "final", text[:half])
    late = relay.subscribe(1)          # joins mid-sentence
    relay.feed(1, "prosecutor_opening", "final", text[half:])

    assert _rebuild(_drain(early)) == {"argument": "The evidence 😀 shows intent."}
    late_items = _drain(late)
    assert late_items[0]["event"] == "agent_message_snapshot"
    assert late_items[0]["data"]["speaker"] == "prosecutor"
    assert _rebuild(late_items) == {"argument": "The evidence 😀 shows intent."}

    assert relay.active(1, "prosecutor_opening").stream_id == "task-1"
    relay.finish(1, "other-stream")
    assert relay.active(1, "prosecutor_opening") is not None
    relay.finish(1, "task-1")
    assert relay.active(1, "prosecutor_opening") is None
    assert relay.subscribe(1).queue.empty()   # nothing active: no snapshot


async def test_relay_ignores_non_speaking_nodes_and_unsubscribes():
    relay = DialogueRelay()
    subscriber = relay.subscribe(5)
    relay.begin(5, "t", "select_witness", {"speaker": "x"})
    assert subscriber.queue.empty()
    relay.unsubscribe(5, subscriber)
    assert relay.subscriber_count(5) == 0


async def test_relay_overflow_sends_snapshot(monkeypatch):
    monkeypatch.setattr(live_dialogue, "QUEUE_SIZE", 3)
    relay = DialogueRelay()
    subscriber = relay.subscribe(2)
    relay.begin(2, "t", "witness_response", {"speaker": "witness"})
    relay.feed(2, "witness_response", "m", '{"response": "')
    for word in ["one ", "two ", "three ", "four ", "five"]:
        relay.feed(2, "witness_response", "m", word)
    assert _rebuild(_drain(subscriber)) == {"response": "one two three four five"}


async def test_relay_restarts_text_for_a_second_structured_response():
    relay = DialogueRelay()
    subscriber = relay.subscribe(3)
    relay.begin(3, "t", "judge_evaluation", {"speaker": "judge"})
    relay.feed(3, "judge_evaluation", "a", '{"reasoning": "First att')
    relay.feed(3, "judge_evaluation", "b", '{"reasoning": "Second')
    relay.feed(3, "judge_evaluation", "b", ' attempt"}')
    assert _rebuild(_drain(subscriber)) == {"reasoning": "Second attempt"}


async def test_relay_ignores_final_repeat_of_the_complete_response():
    """LangChain re-emits the whole structured response as one final chunk
    (with another id, or the same one): it must not duplicate the text."""
    relay = DialogueRelay()
    subscriber = relay.subscribe(4)
    relay.begin(4, "t", "defense_argument", {"speaker": "defense"})
    full = json.dumps({"agent": "defense", "argument": "Reasonable doubt remains.", "reasoning": "r"})
    for i in range(0, len(full), 5):
        relay.feed(4, "defense_argument", "stream-id", full[i:i + 5])
    streamed = _drain(subscriber)
    relay.feed(4, "defense_argument", "final-id", full)     # repeat, new id
    relay.feed(4, "defense_argument", "stream-id", full)    # repeat, same id
    assert _drain(subscriber) == []
    assert _rebuild(streamed) == {"argument": "Reasonable doubt remains."}
    assert relay.active(4, "defense_argument").text == {"argument": "Reasonable doubt remains."}


async def test_speaker_info_uses_state_only():
    state = {
        "current_round": 2,
        "selected_witness_id": 7,
        "current_questioner": "defense",
        "witnesses": [{"id": 7, "name": "Sarah", "role": "manager"}],
        "judge_evaluation": {"target_agent": "defense"},
    }
    assert live_dialogue.speaker_info("witness_response", state) == {
        "speaker": "witness", "round": 2, "witness_name": "Sarah",
        "witness_role": "manager", "questioner": "defense"}
    assert live_dialogue.speaker_info("clarification", state)["speaker"] == "defense"
    assert live_dialogue.speaker_info("select_witness", state) == {}


async def test_dialogue_fields_only_for_speaking_nodes():
    assert live_dialogue.dialogue_fields("select_witness", {"current_stage": "x"}, None) == {}
    assert live_dialogue.dialogue_fields("final_verdict", {"current_stage": "x"}, None) == {}
    fields = live_dialogue.dialogue_fields("judge_evaluation", {"judge_evaluation": {
        "decision": "continue_trial", "reasoning": "R", "target_agent": None,
        "question": None, "trial_complete": False}}, None)
    assert fields == {"speaker": "judge", "content": {
        "decision": "continue_trial", "reasoning": "R", "target_agent": None, "question": None}}


# -- execution service --------------------------------------------------------
class MultiModeGraph:
    """Scripted graph. A callable item is called with the run's callback
    handler, the way LangChain calls it during a model call."""

    def __init__(self, script):
        self.script = script
        self.stream_mode = None

    async def astream(self, graph_input, config, stream_mode):
        self.stream_mode = stream_mode
        callback = config["callbacks"][0]
        for item in self.script:
            await asyncio.sleep(0)
            if isinstance(item, BaseException):
                raise item
            if callable(item):
                await item(callback)
                continue
            yield item


def model_call(node, chunks, structured=True):
    """What LangChain reports to callbacks for one (streamed) model call."""
    async def _call(callback):
        run_id = uuid.uuid4()
        options = {"ls_structured_output_format": {"schema": {}}} if structured else {"stop": None}
        await callback.on_chat_model_start({}, [[]], run_id=run_id,
                                           metadata={"langgraph_node": node}, options=options)
        for chunk in chunks:
            await callback.on_llm_new_token(chunk, run_id=run_id)
        await callback.on_llm_end(None, run_id=run_id)
    return _call


@pytest.fixture
def use_graph(monkeypatch):
    async def fake_checkpointer():
        yield None

    def _use(graph):
        monkeypatch.setattr(execution, "compile_courtroom_graph", lambda checkpointer=None: graph)
        monkeypatch.setattr(execution, "get_checkpointer", fake_checkpointer)
        return graph
    return _use


async def _events(session_factory, trial_id):
    async with session_factory() as db:
        rows = await db.execute(
            select(TrialEvent).where(TrialEvent.trial_id == trial_id).order_by(TrialEvent.sequence)
        )
        return [(e.event_type, json.loads(e.payload)) for e in rows.scalars()]


ARGUMENT = {
    "agent": "prosecutor", "action": "opening_argument", "argument": "The footage is clear.",
    "supporting_evidence": ["E001"], "challenged_argument": None, "reasoning": "R.",
    "requires_response": False,
}


async def test_stream_graph_relays_tokens_and_persists_content(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    text = json.dumps(ARGUMENT)
    draft = json.dumps({**ARGUMENT, "argument": "A tool-loop draft that is not the statement."})
    graph = use_graph(MultiModeGraph([
        ("tasks", {"id": "task-9", "name": "prosecutor_opening", "input": {"current_round": 1}, "triggers": []}),
        model_call("prosecutor_opening", ["", ""], structured=False),          # tool call round
        model_call("prosecutor_opening", [draft[:30], draft[30:]], structured=False),  # JSON-looking reply
        model_call("prosecutor_opening", [text[:20], text[20:], text]),        # final + LangChain's repeat
        ("messages", (AIMessageChunk(content="ignored", id="x"), {"langgraph_node": "prosecutor_opening"})),
        ("tasks", {"id": "task-9", "name": "prosecutor_opening", "result": [], "error": None, "interrupts": []}),
        ("updates", {"prosecutor_opening": {"arguments": [ARGUMENT], "current_stage": "prosecutor_opening"}}),
        ("updates", {"final_verdict": {"current_stage": "trial_completed"}}),
    ]))
    subscriber = dialogue_relay.subscribe(trial_id)
    try:
        await execution.execute_trial(case_id=1, trial_id=trial_id)
    finally:
        dialogue_relay.unsubscribe(trial_id, subscriber)

    assert graph.stream_mode == ["updates", "tasks", "messages"]
    assert (await get_trial(trial_id)).status == "completed"

    live = _drain(subscriber)
    assert live[0]["event"] == "agent_speaking"
    assert live[0]["data"]["stream_id"] == "task-9"
    assert _rebuild(live) == {"argument": "The footage is clear."}
    # The tool-loop reply never reached clients, so nothing had to be reset.
    assert all(item["event"] == "agent_message_delta" for item in live[1:])
    assert "draft" not in json.dumps(live)

    events = await _events(isolated_db, trial_id)
    assert [t for t, _ in events] == ["trial_update", "trial_update", "trial_completed"]
    opening = events[0][1]
    assert opening["node"] == "prosecutor_opening"
    assert opening["message"] == "Prosecutor Opening completed"
    assert opening["stream_id"] == "task-9"
    assert opening["speaker"] == "prosecutor" and opening["round"] == 1
    assert opening["content"]["argument"] == "The footage is clear."
    # Non-speaking node payload is exactly as before.
    assert events[1][1] == {"node": "final_verdict", "stage": "trial_completed",
                            "message": "Final Verdict completed"}
    assert dialogue_relay.active(trial_id, "prosecutor_opening") is None


async def test_stream_graph_clears_relay_on_failure(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    use_graph(MultiModeGraph([
        ("tasks", {"id": "t1", "name": "defense_opening", "input": {}, "triggers": []}),
        model_call("defense_opening", ['{"argument": "Partial']),
        RuntimeError("provider dropped"),
    ]))
    await execution.execute_trial(case_id=1, trial_id=trial_id)
    assert (await get_trial(trial_id)).status == "failed"
    assert dialogue_relay.active(trial_id, "defense_opening") is None
    types = [t for t, _ in await _events(isolated_db, trial_id)]
    assert types == ["trial_failed"]   # partial text is never persisted


class _State(TypedDict, total=False):
    current_round: int
    arguments: list


async def test_real_langgraph_streams_tokens_from_inside_a_node(isolated_db, make_trial, use_graph):
    """Against the installed LangGraph/LangChain: node start arrives through
    the tasks mode, and only the final structured-output call made with
    ainvoke inside the node is relayed (a JSON-looking tool-loop reply is not)."""
    trial_id = await make_trial("pending")
    text = json.dumps(ARGUMENT)
    draft = json.dumps({**ARGUMENT, "argument": "Tool-loop draft, never shown."})
    model = GenericFakeChatModel(messages=iter([AIMessage(content=draft), AIMessage(content=text)]))
    # What with_structured_output(..., method="json_schema") binds.
    structured = model.bind(ls_structured_output_format={
        "schema": {"title": "AgentArgument", "type": "object", "properties": {}},
        "kwargs": {"method": "json_schema"},
    })

    async def prosecutor_opening(state):
        await model.ainvoke("gather information")
        response = await structured.ainvoke("prepare the opening")
        return {"arguments": [json.loads(response.content)], "current_stage": "prosecutor_opening"}

    builder = StateGraph(_State)
    builder.add_node("prosecutor_opening", prosecutor_opening)
    builder.add_edge(START, "prosecutor_opening")
    builder.add_edge("prosecutor_opening", END)
    use_graph(builder.compile())

    subscriber = dialogue_relay.subscribe(trial_id)
    try:
        await execution.execute_trial(case_id=1, trial_id=trial_id)
    finally:
        dialogue_relay.unsubscribe(trial_id, subscriber)

    live = _drain(subscriber)
    assert live[0]["event"] == "agent_speaking"
    deltas = [i for i in live if i["event"] == "agent_message_delta"]
    assert len(deltas) > 1, "text should arrive in several pieces while generated"
    assert _rebuild(live) == {"argument": "The footage is clear."}
    assert len(deltas) == len(live) - 1          # no snapshot/reset
    assert "Tool-loop draft" not in json.dumps(live)

    events = await _events(isolated_db, trial_id)
    assert events[0][1]["stream_id"] == live[0]["data"]["stream_id"]
    assert events[0][1]["content"]["argument"] == "The footage is clear."


# -- SSE route ----------------------------------------------------------------
async def test_sse_delivers_live_snapshot_without_id(isolated_db, make_trial, client):
    trial_id = await make_trial("completed")
    await publish_trial_event(trial_id, "trial_completed", {"message": "done"})
    dialogue_relay.begin(trial_id, "s1", "judge_evaluation", {"speaker": "judge"})
    dialogue_relay.feed(trial_id, "judge_evaluation", "m", '{"reasoning": "Weighing')
    try:
        response = await asyncio.wait_for(client.get(f"/api/trials/{trial_id}/events"), 10)
    finally:
        dialogue_relay.finish(trial_id)

    body = response.text
    assert "id: 1\nevent: trial_completed\n" in body
    snapshot_block = next(b for b in body.split("\n\n") if "agent_message_snapshot" in b)
    assert not snapshot_block.startswith("id:") and "\nid:" not in snapshot_block
    data = json.loads(snapshot_block.split("data: ", 1)[1])
    assert data["fields"] == {"reasoning": "Weighing"} and data["stream_id"] == "s1"
    assert dialogue_relay.subscriber_count(trial_id) == 0
