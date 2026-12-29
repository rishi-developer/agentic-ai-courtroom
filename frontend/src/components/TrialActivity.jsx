import { useEffect, useState } from "react";
import { useTrialEvents } from "../hooks/useTrialEvents";
import { castFor } from "../utils/courtroomCast";
import { buildTranscript, latestRound } from "../utils/dialogue";
import { describeEvent, describeFailure, phaseLabel } from "../utils/trialStages";
import "../styles/courtroom-theme.css";
import CourtroomStage from "./CourtroomStage";
import { Notice } from "./Feedback";
import ProceedingsTimeline from "./ProceedingsTimeline";
import TrialProgress from "./TrialProgress";
import UserInteraction from "./userInteraction";

// Without any new event for this long, a running trial may have been
// interrupted (e.g. a server restart); the notice says so without guessing.
const STALE_AFTER_MS = 3 * 60 * 1000;

const EXECUTING = ["pending", "running", "in_progress"];

// `status` (optional) is the trial status reported by the backend; it gates
// the user action and lets the view describe the trial accurately.
export default function TrialActivity({ trialId, status: reportedStatus, onStatusRefresh }) {

    const {
        events,
        drafts,
        connection,
        error,
        lastEventAt,
        reconnect,
        userInteraction,
        userInteractionId
    } = useTrialEvents(trialId, { status: reportedStatus });

    const [now, setNow] = useState(() => Date.now());

    useEffect(() => {
        const intervalId = setInterval(() => setNow(Date.now()), 30000);
        return () => clearInterval(intervalId);
    }, []);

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

    const entries = buildTranscript(events, drafts);
    const speaking = [...drafts].reverse().find((draft) => !draft.interrupted && !draft.finished);
    const activeSpeaker = !failed && !completed ? speaking?.speaker : null;
    const activePerson = activeSpeaker ? castFor(activeSpeaker, speaking) : null;
    const witnessCalled = events.some((event) => describeEvent(event).phase === "witnesses");

    // While an agent is speaking, its step is the current stage.
    const livePhase = activeSpeaker
        ? describeEvent({ type: "trial_update", node: speaking.node }).phase
        : null;

    const stageLabel = failed
        ? "Stopped (execution failed)"
        : completed
            ? "Trial completed"
            : status === "waiting_for_user"
                ? phaseLabel("user") + " — the courtroom is paused"
                : livePhase || latestInfo
                    ? phaseLabel(livePhase || latestInfo.phase)
                    : "Not started yet";

    return (
        <div className="trial-activity courtroom">
            <div className="courtroom-heading">
                <h2>Courtroom Activity</h2>
                {error && connection !== "ended" && connection === "closed" && (
                    <button type="button" className="court-button-quiet" onClick={reconnect}>
                        Reconnect
                    </button>
                )}
            </div>

            {error && connection !== "ended" && (
                <Notice tone={connection === "closed" ? "error" : "warning"}>
                    {error}
                </Notice>
            )}

            <CourtroomStage
                trialId={trialId}
                entries={entries}
                activeSpeaker={activeSpeaker}
                status={status}
                stageLabel={stageLabel}
                round={latestRound(entries)}
                connection={connection}
                executing={executing}
                concluded={completed || failed}
                witnessCalled={witnessCalled}
            />

            <div className="activity-summary court-summary">
                <p>
                    <strong>Current stage:</strong> {stageLabel}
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
                        {activePerson
                            ? `${activePerson.name} is ${activeSpeaker === "witness" ? "testifying" : "addressing the court"}...`
                            : status === "pending"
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

            <UserInteraction
                interaction={userInteraction}
                interactionId={userInteractionId}
                trialId={trialId}
                status={status}
                onStatusRefresh={onStatusRefresh}
            />

            <ProceedingsTimeline
                entries={entries}
                emptyText={
                    connection === "connecting" || connection === "reconnecting"
                        ? "Waiting for courtroom events..."
                        : "No courtroom events have been recorded yet."
                }
            />

            <details className="court-progress" open>
                <summary>Trial progress by phase</summary>
                <TrialProgress events={events} status={status} />
            </details>
        </div>
    );
}
