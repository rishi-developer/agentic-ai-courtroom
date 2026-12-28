import { useEffect, useState } from "react";
import { EmptyState, ErrorState, LoadingState } from "../components/Feedback";
import TrialActivity from "../components/TrialActivity";
import TrialStatusBadge from "../components/TrialStatusBadge";
import { VerdictContent } from "../components/TrialVerdict";
import {
    formatDateTime,
    getStatusMeta,
    isTrialActive
} from "../utils/trialStatus";
import { requestJson } from "../utils/api";

// Refresh interval while the trial is still pending/running/waiting.
const ACTIVE_POLL_MS = 5000;

const textStyle = {
    whiteSpace: "pre-wrap",
    overflowWrap: "anywhere"
};

const cardStyle = {
    border: "1px solid var(--border)",
    borderRadius: "8px",
    padding: "12px 16px",
    marginBottom: "12px"
};

function Section({ title, count, children }) {
    return (
        <section
            style={{
                borderTop: "1px solid var(--border)",
                padding: "20px 0"
            }}
        >
            <h2>
                {title}
                {typeof count === "number" && (
                    <small style={{ fontWeight: 400 }}> ({count})</small>
                )}
            </h2>
            {children}
        </section>
    );
}

function Field({ label, value }) {
    if (value === null || value === undefined || value === "") return null;

    return (
        <p style={{ ...textStyle, marginBottom: "6px" }}>
            <strong>{label}:</strong> {value}
        </p>
    );
}

// Renders a JSON-decoded list field; falls back to plain text if the
// backend could not decode it.
function ValueList({ label, value }) {
    if (value === null || value === undefined || value === "") return null;

    if (Array.isArray(value)) {
        if (value.length === 0) return null;

        return (
            <div style={{ marginBottom: "6px" }}>
                <strong>{label}:</strong>
                <ul style={{ margin: "4px 0" }}>
                    {value.map((item, index) => (
                        <li key={index} style={textStyle}>
                            {typeof item === "object"
                                ? JSON.stringify(item)
                                : String(item)}
                        </li>
                    ))}
                </ul>
            </div>
        );
    }

    return (
        <Field
            label={label}
            value={typeof value === "object" ? JSON.stringify(value) : String(value)}
        />
    );
}

function EmptyNote({ children }) {
    return <EmptyState>{children}</EmptyState>;
}

function StatusNotice({ status }) {
    const meta = getStatusMeta(status);

    const messages = {
        pending: "This trial is awaiting execution. Details will update automatically.",
        running: "This trial is currently executing. Details will update automatically.",
        in_progress: "This trial is currently executing. Details will update automatically.",
        waiting_for_user:
            "User input is required. Use the Courtroom Activity section below to continue the trial.",
        completed: "This trial has completed.",
        failed:
            "This trial failed before completing. Any records saved before the failure are shown below."
    };

    return (
        <div
            role="status"
            style={{
                borderLeft: `4px solid ${meta.color}`,
                background: `${meta.color}1a`,
                padding: "10px 14px",
                borderRadius: "4px",
                margin: "12px 0"
            }}
        >
            {messages[status] || meta.description || `Status: ${status}`}
        </div>
    );
}

function ArgumentCard({ argument, side }) {
    return (
        <div
            style={
                side
                    ? {
                        ...cardStyle,
                        borderLeft: `4px solid var(${side === "prosecution" ? "--status-red" : "--status-blue"})`
                    }
                    : cardStyle
            }
        >
            <p style={{ marginBottom: "6px" }}>
                <strong style={{ color: "var(--text-h)" }}>
                    {argument.action
                        ? argument.action.replace(/_/g, " ")
                        : "Argument"}
                </strong>{" "}
                <small>
                    ({argument.agent}
                    {argument.created_at
                        ? ` · ${formatDateTime(argument.created_at)}`
                        : ""}
                    )
                </small>
            </p>
            <p style={{ ...textStyle, marginBottom: "8px" }}>{argument.argument}</p>
            <ValueList label="Supporting evidence" value={argument.supporting_evidence} />
            <Field label="Challenged argument" value={argument.challenged_argument} />
            <Field label="Reasoning" value={argument.reasoning} />
        </div>
    );
}

function ArgumentGroup({ title, items, side }) {
    return (
        <div style={{ marginBottom: "16px", minWidth: 0 }}>
            <h3>
                {title} ({items.length})
            </h3>
            {items.length === 0 ? (
                <EmptyNote>No arguments recorded.</EmptyNote>
            ) : (
                items.map((argument) => (
                    <ArgumentCard key={argument.id} argument={argument} side={side} />
                ))
            )}
        </div>
    );
}

function EvidenceFindingCard({ analysis, index }) {
    // Each entry is an EvidenceAnalysis object from the evidence analyst.
    if (!analysis || typeof analysis !== "object") {
        return (
            <div style={cardStyle}>
                <p style={textStyle}>{String(analysis ?? "")}</p>
            </div>
        );
    }

    const findings = Array.isArray(analysis.findings) ? analysis.findings : [];

    return (
        <div style={cardStyle}>
            <h3 style={{ marginTop: 0 }}>Analysis {index + 1}</h3>

            {findings.length > 0 ? (
                <div style={{ marginBottom: "6px" }}>
                    <strong>Findings:</strong>
                    <ul style={{ margin: "4px 0" }}>
                        {findings.map((finding, i) => (
                            <li key={i} style={textStyle}>
                                {finding.status && (
                                    <span className={`finding-status finding-${finding.status}`}>
                                        {String(finding.status).toUpperCase()}
                                    </span>
                                )}{" "}
                                {finding.finding}
                                {Array.isArray(finding.evidence_ids) &&
                                    finding.evidence_ids.length > 0 && (
                                        <small> — Evidence: {finding.evidence_ids.join(", ")}</small>
                                    )}
                            </li>
                        ))}
                    </ul>
                </div>
            ) : (
                <EmptyNote>No individual findings recorded.</EmptyNote>
            )}

            <ValueList label="Contradictions" value={analysis.contradictions} />
            <ValueList label="Missing information" value={analysis.missing_information} />
            <ValueList label="Recommendations" value={analysis.recommendations} />
        </div>
    );
}

function VerdictSection({ verdict, status }) {
    if (verdict) {
        return (
            <section style={{ borderTop: "1px solid var(--border)", padding: "20px 0" }}>
                {/* The recorded time is shown inside the verdict banner. */}
                <VerdictContent verdict={verdict} />
            </section>
        );
    }

    let message;

    if (isTrialActive(status)) {
        message = "Verdict pending. The verdict will appear here once the trial completes.";
    } else if (status === "failed") {
        message = "No verdict was reached because the trial failed.";
    } else {
        message = "No verdict has been recorded for this trial.";
    }

    return (
        <Section title="Final Verdict">
            <EmptyNote>{message}</EmptyNote>
        </Section>
    );
}

export default function TrialDetails({ trialId, backQuery }) {
    const [reloadCount, setReloadCount] = useState(0);
    const [result, setResult] = useState(null);
    // Once a trial is seen active, keep its live activity visible.
    const [liveTrialId, setLiveTrialId] = useState(null);

    const validId = /^\d+$/.test(trialId || "") && Number(trialId) > 0;
    const requestKey = `${trialId}#${reloadCount}`;

    useEffect(() => {
        if (!validId) return;

        const controller = new AbortController();
        let timeoutId;
        let lastStatus = null;

        const fetchDetails = async () => {
            try {
                const data = await requestJson(`/api/trials/${trialId}/details`, {
                    signal: controller.signal,
                    fallbackMessage: "Failed to load trial details."
                });

                setResult({ key: requestKey, data, error: "" });
                lastStatus = data.status;

                // Failed trials also show their activity, which explains why
                // the execution stopped.
                if (data.status === "failed") setLiveTrialId(trialId);

                if (isTrialActive(data.status)) {
                    setLiveTrialId(trialId);
                    timeoutId = setTimeout(fetchDetails, ACTIVE_POLL_MS);
                }
            } catch (err) {
                if (err.name === "AbortError") return;

                // Keep previously loaded details visible if a refresh fails.
                const notFound = err.status === 404;

                setResult((previous) => ({
                    key: requestKey,
                    data: previous?.key === requestKey && !notFound ? previous.data : null,
                    error: notFound
                        ? `Trial #${trialId} was not found. It may have been deleted.`
                        : err.message || "Failed to load trial details.",
                    notFound
                }));

                // Keep refreshing an active trial after a transient failure.
                if (!notFound && isTrialActive(lastStatus)) {
                    timeoutId = setTimeout(fetchDetails, ACTIVE_POLL_MS);
                }
            }
        };

        fetchDetails();

        return () => {
            controller.abort();
            clearTimeout(timeoutId);
        };
    }, [trialId, validId, requestKey]);

    const backHref = `#/history${backQuery ? `?${backQuery}` : ""}`;

    const backLink = (
        <p style={{ marginBottom: "16px" }}>
            <a href={backHref}>← Back to Trial History</a>
        </p>
    );

    if (!validId) {
        return (
            <div style={{ textAlign: "left" }}>
                {backLink}
                <ErrorState message={`"${trialId}" is not a valid trial ID.`} />
            </div>
        );
    }

    const current = result?.key === requestKey ? result : null;
    const details = current?.data;
    const error = current?.error;

    if (!details) {
        return (
            <div style={{ textAlign: "left" }}>
                {backLink}
                {error ? (
                    <ErrorState
                        message={error}
                        onRetry={
                            current?.notFound
                                ? undefined
                                : () => setReloadCount((c) => c + 1)
                        }
                    />
                ) : (
                    <LoadingState message="Loading trial details..." />
                )}
            </div>
        );
    }

    const evidence = details.evidence || [];
    const evidenceFindings = details.evidence_findings || [];
    const witnesses = details.witnesses || [];
    const testimonies = details.testimonies || [];
    const argumentsByRole = details.arguments || {};
    const prosecution = argumentsByRole.prosecution || [];
    const defense = argumentsByRole.defense || [];
    const otherArguments = argumentsByRole.other || [];
    const totalArguments = prosecution.length + defense.length + otherArguments.length;

    return (
        <div style={{ textAlign: "left" }}>
            {backLink}

            <h2>
                Trial #{details.trial_id}{" "}
                <TrialStatusBadge status={details.status} />
            </h2>

            <StatusNotice status={details.status} />

            {error && (
                <ErrorState
                    message={`Unable to refresh trial details: ${error} Showing the last loaded details.`}
                />
            )}

            <div style={{ marginBottom: "12px" }}>
                <Field label="Case" value={details.case?.title} />
                <Field label="Created" value={formatDateTime(details.created_at)} />
                <Field
                    label="Started"
                    value={details.started_at ? formatDateTime(details.started_at) : null}
                />
                <Field
                    label="Completed"
                    value={details.completed_at ? formatDateTime(details.completed_at) : null}
                />
                <Field
                    label="Checkpoint"
                    value={
                        details.checkpoint_available
                            ? "Available (trial state is saved and can be recovered)"
                            : "Not available"
                    }
                />
            </div>

            {liveTrialId === trialId && (
                <section style={{ borderTop: "1px solid var(--border)", padding: "20px 0" }}>
                    <TrialActivity
                        key={trialId}
                        trialId={Number(trialId)}
                        status={details.status}
                    />
                </section>
            )}

            <VerdictSection verdict={details.verdict} status={details.status} />

            <Section title="Case Details">
                {details.case ? (
                    <>
                        <Field label="Case ID" value={details.case.id} />
                        <Field label="Title" value={details.case.title} />
                        <Field label="Type" value={details.case.case_type} />
                        <Field label="Description" value={details.case.description} />
                    </>
                ) : (
                    <EmptyNote>Case information is not available.</EmptyNote>
                )}
            </Section>

            <Section title="Evidence" count={evidence.length}>
                {evidence.length === 0 ? (
                    <EmptyNote>No evidence recorded for this case.</EmptyNote>
                ) : (
                    evidence.map((item) => (
                        <div key={item.id} style={cardStyle}>
                            <p style={{ marginBottom: "6px" }}>
                                <strong style={{ color: "var(--text-h)" }}>
                                    {item.evidence_code ? `${item.evidence_code} — ` : ""}
                                    {item.title}
                                </strong>
                            </p>
                            <Field label="Type" value={item.evidence_type} />
                            <Field label="Origin" value={item.origin} />
                            <Field label="Verification" value={item.verification_status} />
                            <Field label="Description" value={item.description} />
                            <Field label="Content" value={item.content} />
                        </div>
                    ))
                )}
            </Section>

            <Section title="Evidence Findings" count={evidenceFindings.length}>
                {evidenceFindings.length === 0 ? (
                    <EmptyNote>
                        {details.checkpoint_available
                            ? "No evidence findings recorded."
                            : "Evidence findings are not available (no saved checkpoint)."}
                    </EmptyNote>
                ) : (
                    evidenceFindings.map((analysis, index) => (
                        <EvidenceFindingCard
                            key={index}
                            analysis={analysis}
                            index={index}
                        />
                    ))
                )}
            </Section>

            <Section title="Witnesses" count={witnesses.length}>
                {witnesses.length === 0 ? (
                    <EmptyNote>No witnesses recorded for this case.</EmptyNote>
                ) : (
                    witnesses.map((witness) => (
                        <div key={witness.id} style={cardStyle}>
                            <p style={{ marginBottom: "6px" }}>
                                <strong style={{ color: "var(--text-h)" }}>
                                    {witness.name}
                                </strong>
                                {witness.role && <small> — {witness.role}</small>}
                            </p>
                            <Field label="Original statement" value={witness.original_statement} />
                            <Field label="Knowledge profile" value={witness.knowledge_profile} />
                        </div>
                    ))
                )}
            </Section>

            <Section title="Witness Testimonies" count={testimonies.length}>
                {testimonies.length === 0 ? (
                    <EmptyNote>No witness testimonies recorded for this trial.</EmptyNote>
                ) : (
                    testimonies.map((testimony) => (
                        <div key={testimony.id} style={cardStyle}>
                            <p style={{ marginBottom: "6px" }}>
                                <strong style={{ color: "var(--text-h)" }}>
                                    {testimony.witness_name || `Witness #${testimony.witness_id}`}
                                </strong>{" "}
                                <small>
                                    questioned by {testimony.questioner}
                                    {testimony.created_at
                                        ? ` · ${formatDateTime(testimony.created_at)}`
                                        : ""}
                                </small>
                            </p>
                            <div className="testimony-qa">
                                <Field label="Question" value={testimony.question} />
                                <Field label="Response" value={testimony.response} />
                            </div>
                            <Field label="Knowledge status" value={testimony.knowledge_status} />
                            <ValueList
                                label="Supporting evidence"
                                value={testimony.supporting_evidence}
                            />
                            {testimony.contradicts_previous_statement && (
                                <p className="flag-contradiction">
                                    <strong>Contradicts the witness's previous statement.</strong>
                                </p>
                            )}
                        </div>
                    ))
                )}
            </Section>

            <Section title="Trial Arguments" count={totalArguments}>
                {totalArguments === 0 ? (
                    <EmptyNote>No arguments recorded for this trial.</EmptyNote>
                ) : (
                    <>
                        <div className="side-by-side">
                            <ArgumentGroup title="Prosecution" items={prosecution} side="prosecution" />
                            <ArgumentGroup title="Defense" items={defense} side="defense" />
                        </div>
                        {otherArguments.length > 0 && (
                            <ArgumentGroup title="Other" items={otherArguments} />
                        )}
                    </>
                )}
            </Section>

            {backLink}
        </div>
    );
}
