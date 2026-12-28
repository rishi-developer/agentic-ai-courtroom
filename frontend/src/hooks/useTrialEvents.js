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
    const [connection, setConnection] = useState("connecting");
    const [error, setError] = useState(null);
    const [lastEventAt, setLastEventAt] = useState(() => Date.now());
    const [reconnectCount, setReconnectCount] = useState(0);

    const statusRef = useRef(status);
    const seenIds = useRef(new Set());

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

            let data = {};

            try {
                data = JSON.parse(event.data);
            } catch {
                data = { message: String(event.data || "") };
            }

            setEvents((previous) => [
                ...previous,
                { id: event.lastEventId, type: event.type, ...data }
            ]);
            setLastEventAt(Date.now());

            if (event.type === "trial_failed") {
                setError("Trial execution failed");
            }

            if (TERMINAL_EVENTS.includes(event.type)) {
                finish();
            }
        };

        EVENT_TYPES.forEach((type) => eventSource.addEventListener(type, handleEvent));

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

    return {
        events,
        connected: connection === "open",
        connection,
        error,
        lastEventAt,
        reconnect,
        userInteraction: interactionEvent,
        userInteractionId: interactionEvent?.id ?? null
    };
}
