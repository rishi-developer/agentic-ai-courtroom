
import { useEffect, useState } from "react";
import { requestJson } from "../utils/api";
import { formatDateTime } from "../utils/trialStatus";
import { EmptyState, ErrorState, LoadingState } from "./Feedback";

// Loads the persisted verdict once the trial is completed. `status` is the
// trial status reported by the backend (see useTrialStatus); the verdict is
// requested only for a completed trial instead of being polled.
export default function TrialVerdict({ trialId, status }) {
    const [result, setResult] = useState(null);
    const [attempt, setAttempt] = useState(0);

    const ready = status === "completed";
    const requestKey = `${trialId}#${attempt}`;

    useEffect(() => {
        if (!trialId || !ready) return;

        const controller = new AbortController();

        requestJson(`/api/trials/${trialId}/verdict`, {
            signal: controller.signal,
            fallbackMessage: "Failed to fetch verdict."
        })
            .then((data) => setResult({ key: requestKey, verdict: data, error: null }))
            .catch((err) => {
                if (err.name === "AbortError") return;
                setResult({ key: requestKey, verdict: null, error: err });
            });

        return () => controller.abort();
    }, [trialId, ready, requestKey]);

    if (status === "failed") {
        return (
            <section className="verdict-placeholder">
                <h2>Final Verdict</h2>
                <EmptyState>No verdict was reached because the trial failed.</EmptyState>
            </section>
        );
    }

    if (!ready) {
        return (
            <section className="verdict-placeholder">
                <h2>Final Verdict</h2>
                <EmptyState>
                    Verdict is not available yet.
                    Waiting for trial completion...
                </EmptyState>
            </section>
        );
    }

    const current = result?.key === requestKey ? result : null;

    if (!current) return <LoadingState message="Loading verdict..." />;

    if (current.error) {
        return (
            <section className="verdict-placeholder">
                <h2>Final Verdict</h2>
                {current.error.status === 404 ? (
                    <EmptyState>No verdict has been recorded for this trial.</EmptyState>
                ) : (
                    <ErrorState
                        message={current.error.message}
                        requestId={current.error.requestId}
                        onRetry={() => setAttempt((count) => count + 1)}
                    />
                )}
            </section>
        );
    }

    return <VerdictContent verdict={current.verdict} />;
}

const OUTCOME_TONES = {
    guilty: "guilty",
    not_guilty: "not-guilty",
    not_proven: "not-proven"
};

function formatOutcome(outcome) {
    return outcome ? String(outcome).replace(/_/g, " ").toUpperCase() : "UNKNOWN";
}

function VerdictList({ title, items, emptyText }) {
    return (
        <div className="verdict-block">
            <h3>{title}</h3>
            {Array.isArray(items) && items.length > 0 ? (
                <ul>
                    {items.map((item, index) => (
                        <li key={index}>{item}</li>
                    ))}
                </ul>
            ) : (
                <EmptyState>{emptyText}</EmptyState>
            )}
        </div>
    );
}

// Presentational verdict view, shared with the Trial Details screen.
export function VerdictContent({ verdict }) {
    const tone = OUTCOME_TONES[verdict.outcome] || "neutral";

    return (
        <div className="verdict">
            <h2>Final Verdict</h2>

            <div className={`verdict-banner verdict-${tone}`} role="status">
                <span className="verdict-banner-label">Outcome</span>
                <h3 className="verdict-outcome">Outcome: {formatOutcome(verdict.outcome)}</h3>
                <p><strong>Accused:</strong> {verdict.accused}</p>
                {verdict.created_at && (
                    <p><small>Verdict recorded: {formatDateTime(verdict.created_at)}</small></p>
                )}
            </div>

            <div className="verdict-block">
                <h3>Judge's Reasoning</h3>
                <p className="prose">{verdict.reasoning}</p>
            </div>

            <div className="side-by-side">
                <div className="verdict-block side side-prosecution">
                    <h3>Prosecution Assessment</h3>
                    <p className="prose">{verdict.prosecution_assessment}</p>
                </div>

                <div className="verdict-block side side-defense">
                    <h3>Defense Assessment</h3>
                    <p className="prose">{verdict.defense_assessment}</p>
                </div>
            </div>

            <VerdictList
                title="Evidence Considered"
                items={verdict.evidence_considered}
                emptyText="No evidence listed."
            />

            <VerdictList
                title="Unresolved Questions"
                items={verdict.unresolved_questions}
                emptyText="None recorded."
            />

            <VerdictList
                title="Limitations"
                items={verdict.limitations}
                emptyText="None recorded."
            />
        </div>
    );
}
