import { useEffect, useRef, useState } from "react";
import { API_URL } from "../utils/api";

// Every event type published to /api/trials/:id/events
// (backend/app/services/trial_execution_service.py).
const EVENT_TYPES = [
    "trial_update",
    "user_interaction_required",
    "trial_paused",
    "user_interaction_completed",
    "judge_answer",
    "trial_completed",
    "trial_failed"
];

const TERMINAL_EVENTS = ["trial_completed", "trial_failed"];

// Live dialogue events (backend/app/services/live_dialogue.py). They carry the
// text an agent is generating right now, are never persisted and have no SSE
// id, so they are handled apart from the event log above.
const LIVE_EVENT_TYPES = [
    "agent_speaking",
    "agent_message_delta",
    "agent_message_snapshot"
];

// Apply one live event to the list of in-progress statements ("drafts").
// Deltas carry the UTF-16 offset of their first character, so a piece the
// client already has (e.g. after a snapshot) is never appended twice.
function applyLiveEvent(drafts, type, data) {
    if (!data?.stream_id) return drafts;

    const index = drafts.findIndex((draft) => draft.stream_id === data.stream_id);
    const existing = index >= 0 ? drafts[index] : null;

    let next;

    if (type === "agent_speaking" || type === "agent_message_snapshot") {
        const { fields, ...info } = data;
        next = {
            ...(existing || { fields: {} }),
            ...info,
            fields: type === "agent_message_snapshot" ? { ...fields } : existing?.fields || {}
        };
    } else if (type === "agent_message_delta") {
        if (!existing) return drafts;
        const current = existing.fields[data.field] || "";
        const offset = Number(data.offset);
        const text = String(data.text || "");

        if (offset > current.length) return drafts; // gap: wait for the record
        const fresh = text.slice(current.length - offset);
        if (!fresh) return drafts;

        next = { ...existing, fields: { ...existing.fields, [data.field]: current + fresh } };
    } else {
        return drafts;
    }

    if (index < 0) {
        // A new speaker means the previous node finished: its statement is
        // complete and only waiting for its record (polled every second).
        const finished = type === "agent_speaking"
            ? drafts.map((draft) => (draft.finished ? draft : { ...draft, finished: true }))
            : drafts;
        return [...finished, next];
    }
    const copy = drafts.slice();
    copy[index] = next;
    return copy;
}

// A completed statement replaces its draft. Older drafts of the same node are
// also dropped: their record may have been published without a stream id.
function settleDrafts(drafts, event) {
    if (event.type !== "trial_update" || drafts.length === 0) return drafts;

    const newest = drafts[drafts.length - 1];
    const remaining = drafts.filter((draft) =>
        draft.stream_id !== event.stream_id &&
        !(draft.node === event.node && draft !== newest)
    );

    return remaining.length === drafts.length ? drafts : remaining;
}

// Event types that do not answer a pending user interaction.
const KEEPS_INTERACTION = ["user_interaction_required", "trial_paused"];

// The pending interaction is the latest user_interaction_required event that
// no later progress has answered. Derived from the event log so that a page
// refresh (which replays every event) restores exactly the current state.
function pendingInteraction(events) {
    for (let i = events.length - 1; i >= 0; i -= 1) {
        const event = events[i];

        if (event.type === "user_interaction_required") return event;
        if (!KEEPS_INTERACTION.includes(event.type)) return null;
    }

    return null;
}

// Streams a trial's courtroom events. The browser's EventSource reconnects on
// its own and resumes after the last received event (Last-Event-ID).
//
// `status` (optional) is the trial status from the backend; once it is final,
// a dropped stream is closed instead of reconnecting indefinitely.
export function useTrialEvents(trialId, { status } = {}) {

    const [events, setEvents] = useState([]);
    const [drafts, setDrafts] = useState([]);
    const [connection, setConnection] = useState("connecting");
    const [error, setError] = useState(null);
    const [lastEventAt, setLastEventAt] = useState(() => Date.now());
    const [reconnectCount, setReconnectCount] = useState(0);

    const statusRef = useRef(status);
    const seenIds = useRef(new Set());
    // Stream ids whose completed statement is already in the event log.
    const settledStreams = useRef(new Set());

    useEffect(() => {
        statusRef.current = status;
    }, [status]);

    useEffect(() => {

        if (!trialId) return;

        const eventSource = new EventSource(
            `${API_URL}/api/trials/${trialId}/events`
        );

        const finish = () => {
            eventSource.close();
            setConnection("ended");
        };

        eventSource.onopen = () => {
            setConnection("open");
            setError(null);
        };

        const handleEvent = (event) => {
            // A manual reconnect replays earlier events; keep each one once.
            if (event.lastEventId && seenIds.current.has(event.lastEventId)) return;
            if (event.lastEventId) seenIds.current.add(event.lastEventId);

            let data;

            try {
                data = JSON.parse(event.data);
            } catch {
                data = { message: String(event.data || "") };
            }

            const record = { id: event.lastEventId, type: event.type, ...data };
            if (record.stream_id) settledStreams.current.add(record.stream_id);

            setEvents((previous) => [...previous, record]);
            setDrafts((previous) => settleDrafts(previous, record));
            setLastEventAt(Date.now());

            if (event.type === "trial_failed") {
                setError("Trial execution failed");
            }

            if (TERMINAL_EVENTS.includes(event.type)) {
                finish();
            }
        };

        EVENT_TYPES.forEach((type) => eventSource.addEventListener(type, handleEvent));

        const handleLiveEvent = (event) => {
            let data;

            try {
                data = JSON.parse(event.data);
            } catch {
                return;
            }

            if (settledStreams.current.has(data?.stream_id)) return;

            setDrafts((previous) => applyLiveEvent(previous, event.type, data));
            setLastEventAt(Date.now());
        };

        LIVE_EVENT_TYPES.forEach((type) => eventSource.addEventListener(type, handleLiveEvent));

        eventSource.onerror = () => {
            if (eventSource.readyState === EventSource.CLOSED) {
                // The server refused the stream (e.g. the trial was deleted).
                setConnection("closed");
                setError("Live updates are unavailable for this trial.");
                return;
            }

            if (statusRef.current === "completed" || statusRef.current === "failed") {
                // The server ends the stream once a finished trial is replayed.
                finish();
                return;
            }

            setConnection("reconnecting");
            setError("Connection interrupted. Reconnecting...");
        };

        return () => {
            eventSource.close();
        };

    }, [trialId, reconnectCount]);

    const reconnect = () => {
        setConnection("connecting");
        setError(null);
        setReconnectCount((count) => count + 1);
    };

    const interactionEvent = pendingInteraction(events);

    // A statement still being generated when the trial failed was never
    // completed: it is reported as interrupted, not as part of the record.
    const failed = events.some((event) => event.type === "trial_failed");
    const liveDrafts = failed
        ? drafts.map((draft) => ({ ...draft, interrupted: true }))
        : drafts;

    return {
        events,
        drafts: liveDrafts,
        connected: connection === "open",
        connection,
        error,
        lastEventAt,
        reconnect,
        userInteraction: interactionEvent,
        userInteractionId: interactionEvent?.id ?? null
    };
}
