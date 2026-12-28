import { useEffect, useRef, useState } from "react";
import { useTrialEvents } from "../hooks/useTrialEvents";
import { describeEvent, describeFailure, phaseLabel } from "../utils/trialStages";
import { Notice } from "./Feedback";
import TrialProgress from "./TrialProgress";
import UserInteraction from "./userInteraction";

// Without any new event for this long, a running trial may have been
// interrupted (e.g. a server restart); the notice says so without guessing.
const STALE_AFTER_MS = 3 * 60 * 1000;

const CONNECTION_LABELS = {
    connecting: "Connecting...",
    open: "Live",
    reconnecting: "Reconnecting...",
    closed: "Disconnected",
    ended: "Up to date"
};

const EXECUTING = ["pending", "running", "in_progress"];

function EventDetails({ event }) {
    if (event.type === "judge_answer") {
        return (
            <div className="event-qa">
                {event.question && <p><strong>Question:</strong> {event.question}</p>}
                {event.answer && <p><strong>Answer:</strong> {event.answer}</p>}
            </div>
        );
    }

    if (event.type === "trial_failed") {
        return <p className="event-message">{describeFailure(event.error_code)}</p>;
    }

    return event.message ? <p className="event-message">{event.message}</p> : null;
}

// `status` (optional) is the trial status reported by the backend; it gates
// the user action and lets the view describe the trial accurately.
export default function TrialActivity({ trialId, status: reportedStatus, onStatusRefresh }) {

    const {
        events,
        connection,
        error,
        lastEventAt,
        reconnect,
        userInteraction,
        userInteractionId
    } = useTrialEvents(trialId, { status: reportedStatus });

    const [now, setNow] = useState(() => Date.now());
    const logRef = useRef(null);
    const stickToBottom = useRef(true);

    useEffect(() => {
        const intervalId = setInterval(() => setNow(Date.now()), 30000);
        return () => clearInterval(intervalId);
    }, []);

    // Follow new events unless the user scrolled up to read earlier ones.
    useEffect(() => {
        const log = logRef.current;
        if (log && stickToBottom.current) log.scrollTop = log.scrollHeight;
    }, [events.length]);

    const handleScroll = () => {
        const log = logRef.current;
        if (!log) return;
        stickToBottom.current = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    };

    // The status poll can lag behind the event stream: once an event after the
    // pause has arrived (e.g. user_interaction_completed), the trial resumed.
    const lastEvent = events[events.length - 1];
    const status =
        reportedStatus === "waiting_for_user" &&
        lastEvent &&
        !["user_interaction_required", "trial_paused"].includes(lastEvent.type)
            ? "running"
            : reportedStatus;

    const failedEvent = events.find((event) => event.type === "trial_failed");
    const completed = status === "completed" || events.some((e) => e.type === "trial_completed");
    const failed = status === "failed" || Boolean(failedEvent);

    const latest = [...events].reverse().find((event) => describeEvent(event).phase);
    const latestInfo = latest ? describeEvent(latest) : null;

    const executing = !failed && !completed && EXECUTING.includes(status);
    const stale = executing && now - lastEventAt > STALE_AFTER_MS;
    const minutesQuiet = Math.floor((now - lastEventAt) / 60000);

    return (
        <div className="trial-activity">
            <div className="activity-header">
                <h2>Courtroom Activity</h2>

                <span className={`connection connection-${connection}`} role="status">
                    <span className="connection-dot" aria-hidden="true" />
                    {CONNECTION_LABELS[connection]}
                </span>
            </div>

            {error && connection !== "ended" && (
                <Notice tone={connection === "closed" ? "error" : "warning"}>
                    {error}
                    {connection === "closed" && (
                        <>
                            {" "}
                            <button type="button" onClick={reconnect}>
                                Reconnect
                            </button>
                        </>
                    )}
                </Notice>
            )}

            <div className="activity-summary">
                <p>
                    <strong>Current stage:</strong>{" "}
                    {failed
                        ? "Stopped (execution failed)"
                        : completed
                            ? "Trial completed"
                            : status === "waiting_for_user"
                                ? phaseLabel("user") + " — the courtroom is paused"
                                : latestInfo
                                    ? phaseLabel(latestInfo.phase)
                                    : "Not started yet"}
                </p>
                {latestInfo && (
                    <p>
                        <strong>{failed ? "Last completed step" : "Latest step"}:</strong>{" "}
                        {latestInfo.title}
                    </p>
                )}
                {executing && (
                    <p className="activity-working" role="status">
                        <span className="spinner" aria-hidden="true" />
                        {status === "pending"
                            ? "Waiting for the courtroom to start..."
                            : "The courtroom is working on the next step..."}
                    </p>
                )}
            </div>

            {failed && (
                <Notice tone="error" role="alert">
                    <strong>Trial execution failed.</strong>{" "}
                    {failedEvent
                        ? describeFailure(failedEvent.error_code)
                        : "The trial stopped before reaching a verdict."}{" "}
                    A failed trial cannot be resumed; start a new trial to try again.
                </Notice>
            )}

            {stale && (
                <Notice tone="warning">
                    No new courtroom activity for {minutesQuiet} minute{minutesQuiet === 1 ? "" : "s"}.
                    Some steps take a while. If the server was restarted while this trial
                    was running, the execution cannot be recovered automatically and the
                    trial will not progress.
                </Notice>
            )}

            <TrialProgress events={events} status={status} />

            <UserInteraction
                interaction={userInteraction}
                interactionId={userInteractionId}
                trialId={trialId}
                status={status}
                onStatusRefresh={onStatusRefresh}
            />

            {events.length === 0 ? (
                <p className="feedback-empty">
                    {connection === "connecting" || connection === "reconnecting"
                        ? "Waiting for courtroom events..."
                        : "No courtroom events have been recorded yet."}
                </p>
            ) : (
                <ol
                    className="event-log"
                    ref={logRef}
                    onScroll={handleScroll}
                    aria-label="Courtroom events"
                >
                    {events.map((event, index) => {
                        const info = describeEvent(event);

                        return (
                            <li
                                key={event.id || index}
                                className={`event event-${event.type}${info.phase ? ` event-phase-${info.phase}` : ""}`}
                            >
                                <div className="event-heading">
                                    {info.phase && (
                                        <span className="event-tag">{phaseLabel(info.phase)}</span>
                                    )}
                                    <strong>{info.title}</strong>
                                </div>
                                <EventDetails event={event} />
                            </li>
                        );
                    })}
                </ol>
            )}
        </div>
    );
}
