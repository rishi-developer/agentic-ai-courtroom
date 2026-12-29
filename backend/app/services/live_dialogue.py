"""Live courtroom dialogue: relays agent text to SSE clients while it is generated.

How it works
------------
``_stream_graph`` (trial_execution_service) asks LangGraph for three stream
modes. ``tasks`` reports when a node starts, so the speaker is known at once.
``messages`` carries the LLM tokens produced inside that node. ``updates``
is the existing completed-node output. ``messages`` makes LangChain call the
model in streaming mode; the tokens themselves are taken by
``StatementStreamCallback``.

Each agent first gathers information in a tool-calling loop, then makes one
final ``with_structured_output`` call (OpenAI ``json_schema``) whose result is
the statement that is saved. Only that final call is relayed: LangChain marks
it with ``ls_structured_output_format`` when the call starts. The tool loop's
own replies (which may also look like JSON) are never shown.
``JsonFieldStreamer`` reads the structured JSON as it arrives and extracts the
human-readable fields (an argument, a witness answer, the judge's reasoning),
so clients receive genuine model output while it is being generated. Nothing
is replayed or simulated.

Live events are *not* persisted and carry no SSE ``id``, so Last-Event-ID
replay is unchanged. A client that connects mid-sentence receives an
``agent_message_snapshot`` of the text so far, then deltas whose ``offset``
(UTF-16 code units, matching JavaScript string length) lets it ignore
anything it already has. The completed message is persisted in the existing
``trial_update`` event (additive ``speaker`` / ``round`` / ``content``
fields), which is what survives refreshes.

The relay is in-process memory: live text reaches SSE clients served by the
same server process that executes the trial. Completed messages always come
from the database.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler

logger = logging.getLogger(__name__)

# Node -> speaker and the structured-output fields streamed for it.
# Speaker None means it is decided from the node's input state.
SPEAKING_NODES: dict[str, dict] = {
    "evidence_analysis": {"speaker": "evidence_analyst", "fields": ["finding"]},
    "additional_evidence_analysis": {"speaker": "evidence_analyst", "fields": ["finding"]},
    "prosecutor_opening": {"speaker": "prosecutor", "fields": ["argument"]},
    "defense_opening": {"speaker": "defense", "fields": ["argument"]},
    "prosecutor_argument": {"speaker": "prosecutor", "fields": ["argument"]},
    "defense_argument": {"speaker": "defense", "fields": ["argument"]},
    "clarification": {"speaker": None, "fields": ["argument"]},
    "witness_response": {"speaker": "witness", "fields": ["question", "response"]},
    "judge_evaluation": {"speaker": "judge", "fields": ["decision", "reasoning"]},
    "final_verdict": {
        "speaker": "judge",
        "fields": ["outcome", "prosecution_assessment", "defense_assessment", "reasoning"],
    },
}

FIELD_SEPARATOR = "\n\n"
QUEUE_SIZE = 500

_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


class JsonFieldStreamer:
    """Incrementally extracts the string values of selected keys from JSON text.

    Feed it chunks of a JSON document as they arrive; it returns the decoded
    characters that belong to the selected keys. A key that occurs more than
    once (e.g. ``finding`` in a list of findings) is joined with a blank line.
    Only string values directly inside an object are captured.
    """

    def __init__(self, fields):
        self.fields = set(fields)
        self.stack: list[str] = []
        self.expect_key = False
        self.in_string = False
        self.string_is_key = False
        self.capture: str | None = None
        self.key_chars: list[str] = []
        self.last_key: str | None = None
        self.escape = False
        self.unicode_digits: str | None = None
        self.high_surrogate: int | None = None
        self.occurrences: dict[str, int] = {}
        self.done = False

    def feed(self, text: str) -> list[tuple[str, str]]:
        out: dict[str, list[str]] = {}
        order: list[str] = []

        def emit(char: str):
            if self.capture is None:
                return
            if self.capture not in out:
                out[self.capture] = []
                order.append(self.capture)
            out[self.capture].append(char)

        for char in text:
            if self.done:
                break  # one JSON document per message; ignore anything after it
            if not self.in_string:
                if char == "{":
                    self.stack.append("o")
                    self.expect_key = True
                elif char == "[":
                    self.stack.append("a")
                    self.expect_key = False
                elif char in "}]":
                    if self.stack:
                        self.stack.pop()
                        self.done = not self.stack
                    self.expect_key = False
                elif char == ":":
                    self.expect_key = False
                elif char == ",":
                    self.expect_key = bool(self.stack) and self.stack[-1] == "o"
                elif char == '"':
                    self.in_string = True
                    in_object = bool(self.stack) and self.stack[-1] == "o"
                    self.string_is_key = in_object and self.expect_key
                    self.key_chars = []
                    self.capture = None
                    if in_object and not self.string_is_key and self.last_key in self.fields:
                        self.capture = self.last_key
                        seen = self.occurrences.get(self.capture, 0)
                        if seen:
                            for c in FIELD_SEPARATOR:
                                emit(c)
                        self.occurrences[self.capture] = seen + 1
                continue

            # Inside a string.
            if self.unicode_digits is not None:
                self.unicode_digits += char
                if len(self.unicode_digits) == 4:
                    self._decoded(self._unicode(self.unicode_digits), emit)
                    self.unicode_digits = None
                continue
            if self.escape:
                self.escape = False
                if char == "u":
                    self.unicode_digits = ""
                else:
                    self._decoded(_ESCAPES.get(char, char), emit)
                continue
            if char == "\\":
                self.escape = True
                continue
            if char == '"':
                self.in_string = False
                if self.string_is_key:
                    self.last_key = "".join(self.key_chars)
                self.capture = None
                continue
            self._decoded(char, emit)

        return [(name, "".join(out[name])) for name in order]

    def _unicode(self, digits: str) -> str:
        try:
            code = int(digits, 16)
        except ValueError:
            return ""
        if 0xD800 <= code <= 0xDBFF:
            self.high_surrogate = code
            return ""
        if 0xDC00 <= code <= 0xDFFF and self.high_surrogate is not None:
            high, self.high_surrogate = self.high_surrogate, None
            return chr(0x10000 + ((high - 0xD800) << 10) + (code - 0xDC00))
        self.high_surrogate = None
        return chr(code)

    def _decoded(self, text: str, emit):
        if not text:
            return
        if self.string_is_key:
            self.key_chars.append(text)
        else:
            for c in text:
                emit(c)


@dataclass
class Utterance:
    stream_id: str
    node: str
    info: dict
    fields: list[str]
    text: dict[str, str] = field(default_factory=dict)
    lengths: dict[str, int] = field(default_factory=dict)
    message_id: str | None = None
    streamers: dict[str, JsonFieldStreamer | None] = field(default_factory=dict)

    def describe(self) -> dict:
        return {"stream_id": self.stream_id, "node": self.node, **self.info}


class Subscriber:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)


class DialogueRelay:
    """Per-trial in-memory fan-out of the utterance currently being generated."""

    def __init__(self):
        self._subscribers: dict[int, set[Subscriber]] = {}
        self._active: dict[int, Utterance] = {}

    # -- subscribers (SSE connections) ------------------------------------
    def subscribe(self, trial_id: int) -> Subscriber:
        subscriber = Subscriber()
        self._subscribers.setdefault(trial_id, set()).add(subscriber)
        utterance = self._active.get(trial_id)
        if utterance is not None:
            subscriber.queue.put_nowait(self._snapshot(utterance))
        return subscriber

    def unsubscribe(self, trial_id: int, subscriber: Subscriber) -> None:
        subscribers = self._subscribers.get(trial_id)
        if subscribers is None:
            return
        subscribers.discard(subscriber)
        if not subscribers:
            self._subscribers.pop(trial_id, None)

    def subscriber_count(self, trial_id: int) -> int:
        return len(self._subscribers.get(trial_id, ()))

    # -- producer (trial execution) ---------------------------------------
    def begin(self, trial_id: int, stream_id: str, node: str, info: dict) -> None:
        config = SPEAKING_NODES.get(node)
        if config is None:
            return
        utterance = Utterance(stream_id=stream_id, node=node, info=info, fields=config["fields"])
        self._active[trial_id] = utterance
        self._deliver(trial_id, "agent_speaking", utterance.describe())

    def feed(self, trial_id: int, node: str, message_id: str | None, content) -> None:
        """Feed one LLM token chunk produced inside ``node``."""
        utterance = self._active.get(trial_id)
        if utterance is None or utterance.node != node or not isinstance(content, str) or not content:
            return

        key = message_id or "-"
        if key not in utterance.streamers:
            # Only the structured-output call produces JSON; tool-calling
            # rounds and any free text before it are not courtroom speech.
            stripped = content.lstrip()
            if not stripped:
                return
            utterance.streamers[key] = (
                JsonFieldStreamer(utterance.fields) if stripped.startswith("{") else None
            )
        streamer = utterance.streamers[key]
        if streamer is None:
            return

        pieces = streamer.feed(content)
        if not pieces:
            return

        if utterance.message_id is None:
            utterance.message_id = key
        elif utterance.message_id != key:
            restarted: dict[str, str] = {}
            for name, text in pieces:
                restarted[name] = restarted.get(name, "") + text
            if restarted == utterance.text:
                # LangChain repeats the complete structured response as one
                # final chunk after streaming it: nothing new to show.
                return
            # A second structured response for the same node (e.g. a retry
            # after a dropped stream): start the text again.
            utterance.message_id = key
            utterance.text = restarted
            utterance.lengths = {name: utf16_length(text) for name, text in restarted.items()}
            self._deliver(trial_id, "agent_message_snapshot", self._snapshot(utterance)["data"])
            return

        for name, text in pieces:
            offset = utterance.lengths.get(name, 0)
            utterance.text[name] = utterance.text.get(name, "") + text
            utterance.lengths[name] = offset + utf16_length(text)
            self._deliver(trial_id, "agent_message_delta", {
                "stream_id": utterance.stream_id,
                "field": name,
                "offset": offset,
                "text": text,
            })

    def active(self, trial_id: int, node: str) -> Utterance | None:
        utterance = self._active.get(trial_id)
        if utterance is not None and utterance.node == node:
            return utterance
        return None

    def finish(self, trial_id: int, stream_id: str | None = None) -> None:
        utterance = self._active.get(trial_id)
        if utterance is not None and (stream_id is None or utterance.stream_id == stream_id):
            self._active.pop(trial_id, None)

    # -- internals ----------------------------------------------------------
    def _snapshot(self, utterance: Utterance) -> dict:
        return {
            "event": "agent_message_snapshot",
            "data": {**utterance.describe(), "fields": dict(utterance.text)},
        }

    def _deliver(self, trial_id: int, event: str, data: dict) -> None:
        subscribers = self._subscribers.get(trial_id)
        if not subscribers:
            return
        item = {"event": event, "data": data}
        for subscriber in list(subscribers):
            try:
                subscriber.queue.put_nowait(item)
            except asyncio.QueueFull:
                # A slow client: drop its backlog and send the full text so
                # far instead, so it never shows a gap.
                while not subscriber.queue.empty():
                    subscriber.queue.get_nowait()
                utterance = self._active.get(trial_id)
                if utterance is not None:
                    subscriber.queue.put_nowait(self._snapshot(utterance))


dialogue_relay = DialogueRelay()


class StatementStreamCallback(AsyncCallbackHandler):
    """Relays the tokens of the agents' final structured-output calls.

    Attached to one graph run (``config["callbacks"]``). Errors here are
    logged and never interrupt the trial (``raise_error`` is False).
    """

    run_inline = True  # keep token order

    def __init__(self, trial_id: int, relay: DialogueRelay | None = None):
        self.trial_id = trial_id
        self.relay = relay or dialogue_relay
        self._runs: dict[UUID, str] = {}

    async def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None,
                                  tags=None, metadata=None, **kwargs):
        options = kwargs.get("options") or {}
        if not options.get("ls_structured_output_format"):
            return
        node = (metadata or {}).get("langgraph_node")
        if node in SPEAKING_NODES:
            self._runs[run_id] = node

    async def on_llm_new_token(self, token, *, chunk=None, run_id, parent_run_id=None, **kwargs):
        node = self._runs.get(run_id)
        if node is None or not isinstance(token, str):
            return
        try:
            self.relay.feed(self.trial_id, node, str(run_id), token)
        except Exception:
            logger.exception("Live dialogue relay failed for trial %s (node=%s)", self.trial_id, node)

    async def on_llm_end(self, response, *, run_id, parent_run_id=None, **kwargs):
        self._runs.pop(run_id, None)

    async def on_llm_error(self, error, *, run_id, parent_run_id=None, **kwargs):
        self._runs.pop(run_id, None)


# -- metadata and persisted content ------------------------------------------
def speaker_info(node: str, state) -> dict:
    """Who is speaking, taken from the node's input state (never invented)."""
    config = SPEAKING_NODES.get(node)
    if config is None:
        return {}
    state = state if isinstance(state, dict) else {}
    info: dict = {"speaker": config["speaker"]}
    if isinstance(state.get("current_round"), int):
        info["round"] = state["current_round"]

    if node == "clarification":
        evaluation = state.get("judge_evaluation") or {}
        target = evaluation.get("target_agent")
        info["speaker"] = target if target in ("prosecutor", "defense") else None

    if node == "witness_response":
        witness_id = state.get("selected_witness_id")
        for witness in state.get("witnesses") or []:
            if isinstance(witness, dict) and witness.get("id") == witness_id:
                info["witness_name"] = witness.get("name")
                info["witness_role"] = witness.get("role")
                break
        if state.get("current_questioner") in ("prosecutor", "defense"):
            info["questioner"] = state["current_questioner"]

    return info


def _last(items):
    return items[-1] if isinstance(items, list) and items and isinstance(items[-1], dict) else None


def completed_content(node: str, output: dict) -> dict | None:
    """The completed agent output to persist with the node's trial_update."""
    if node in ("prosecutor_opening", "defense_opening", "prosecutor_argument",
                "defense_argument", "clarification"):
        argument = _last(output.get("arguments"))
        if argument is None:
            return None
        return {key: argument.get(key) for key in (
            "agent", "action", "argument", "reasoning", "supporting_evidence",
        )}

    if node == "witness_response":
        testimony = _last(output.get("testimonies"))
        if testimony is None:
            return None
        return {key: testimony.get(key) for key in (
            "witness_id", "question", "response", "knowledge_status",
            "supporting_evidence", "contradicts_previous_statement",
        )}

    if node == "judge_evaluation":
        evaluation = output.get("judge_evaluation")
        if not isinstance(evaluation, dict):
            return None
        return {key: evaluation.get(key) for key in (
            "decision", "reasoning", "target_agent", "question",
        )}

    if node == "final_verdict":
        verdict = output.get("verdict")
        if not isinstance(verdict, dict):
            return None
        return {key: verdict.get(key) for key in (
            "outcome", "accused", "prosecution_assessment", "defense_assessment", "reasoning",
        )}

    if node in ("evidence_analysis", "additional_evidence_analysis"):
        analysis = _last(output.get("evidence_findings"))
        if analysis is None:
            return None
        return {key: analysis.get(key) for key in (
            "findings", "contradictions", "missing_information",
        )}

    return None


def dialogue_fields(node: str, output: dict, utterance: Utterance | None) -> dict:
    """Additive trial_update payload fields for a speaking node ({} otherwise)."""
    if node not in SPEAKING_NODES or not isinstance(output, dict):
        return {}
    content = completed_content(node, output)
    if content is None:
        return {}

    fields: dict = {}
    if utterance is not None:
        fields["stream_id"] = utterance.stream_id
        fields.update(utterance.info)
    else:
        fields["speaker"] = SPEAKING_NODES[node]["speaker"]
    if node == "clarification" and content.get("agent") in ("prosecutor", "defense"):
        fields["speaker"] = content["agent"]
    fields["content"] = content
    return fields
