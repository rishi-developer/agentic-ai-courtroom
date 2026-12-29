
import { useEffect, useState } from "react";
import { requestJson } from "../utils/api";
import { formatDateTime } from "../utils/trialStatus";
import { CAST } from "../utils/courtroomCast";
import emblem from "../assets/courtroom/emblem.svg";
import "../styles/courtroom-theme.css";
import { EmptyState, ErrorState, LoadingState } from "./Feedback";
import Portrait from "./Portrait";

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
            <section className="verdict-placeholder judgment judgment-placeholder">
                <h2>Final Verdict</h2>
                <EmptyState>No verdict was reached because the trial failed.</EmptyState>
            </section>
        );
    }

    if (!ready) {
        return (
            <section className="verdict-placeholder judgment judgment-placeholder">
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
            <section className="verdict-placeholder judgment judgment-placeholder">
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

function Paragraphs({ text }) {
    return String(text || "")
        .split(/\n{2,}/)
        .filter((part) => part.trim())
        .map((part, index) => <p key={index}>{part}</p>);
}

function VerdictList({ title, items, emptyText }) {
    return (
        <section className="verdict-block judgment-section">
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
        </section>
    );
}

// Presentational verdict view, shared with the Trial Details screen. It shows
// the persisted verdict exactly as recorded; nothing is added or rephrased.
export function VerdictContent({ verdict }) {
    const tone = OUTCOME_TONES[verdict.outcome] || "neutral";

    return (
        <article className="verdict judgment">
            <header className="judgment-header">
                <img className="judgment-emblem" src={emblem} alt="" width="56" height="56" />
                <span className="judgment-kicker">Judgment of the Court</span>
                <h2>Final Verdict</h2>
                {verdict.trial_id && <span className="judgment-matter">In the matter of Trial #{verdict.trial_id}</span>}
            </header>

            <div className={`verdict-banner judgment-outcome verdict-${tone}`} role="status">
                <span className="verdict-banner-label">Outcome</span>
                <h3 className="verdict-outcome">Outcome: {formatOutcome(verdict.outcome)}</h3>
                <p><strong>Accused:</strong> {verdict.accused}</p>
                <p className="judgment-recorded">
                    <small>
                        Trial concluded
                        {verdict.created_at && <> · Verdict recorded: {formatDateTime(verdict.created_at)}</>}
                    </small>
                </p>
            </div>

            <section className="verdict-block judgment-section judgment-reasoning">
                <h3>Judge's Reasoning</h3>
                <div className="prose"><Paragraphs text={verdict.reasoning} /></div>
            </section>

            <div className="side-by-side judgment-assessments">
                <section className="verdict-block side side-prosecution judgment-section">
                    <div className="judgment-party">
                        <Portrait person={CAST.prosecutor} size="xs" />
                        <h3>Prosecution Assessment</h3>
                    </div>
                    <div className="prose"><Paragraphs text={verdict.prosecution_assessment} /></div>
                </section>

                <section className="verdict-block side side-defense judgment-section">
                    <div className="judgment-party">
                        <Portrait person={CAST.defense} size="xs" />
                        <h3>Defense Assessment</h3>
                    </div>
                    <div className="prose"><Paragraphs text={verdict.defense_assessment} /></div>
                </section>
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

            <footer className="judgment-signature">
                <Portrait person={CAST.judge} size="xs" />
                <span>
                    <strong>{CAST.judge.name}</strong>
                    <small>{CAST.judge.role}</small>
                </span>
            </footer>
        </article>
    );
}
