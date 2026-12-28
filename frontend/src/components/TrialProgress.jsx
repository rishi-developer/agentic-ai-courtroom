import { computePhaseStates } from "../utils/trialStages";

const STATE_LABELS = {
    completed: "Completed",
    active: "Latest activity",
    waiting: "Waiting for you",
    pending: "Pending",
    skipped: "Skipped",
    not_reached: "Not reached"
};

// Courtroom phases with their state, derived from the received events and
// the trial status. Nothing here is estimated: a phase is only marked once
// an event for it has arrived.
export default function TrialProgress({ events, status }) {
    const phases = computePhaseStates(events, status);

    return (
        <ol className="trial-progress" aria-label="Courtroom progress">
            {phases.map((phase, index) => (
                <li key={phase.key} className={`phase phase-${phase.state}`}>
                    <span className="phase-marker" aria-hidden="true">
                        {phase.state === "completed" ? "✓" : index + 1}
                    </span>
                    <span className="phase-text">
                        <span className="phase-label">{phase.label}</span>
                        <span className="phase-state">{STATE_LABELS[phase.state]}</span>
                    </span>
                </li>
            ))}
        </ol>
    );
}
