import { useEffect, useRef } from "react";
import { castFor, CAST } from "../utils/courtroomCast";
import { DECISION_LABELS, FIELD_LABELS, STATEMENT_LABELS } from "../utils/dialogue";
import Portrait from "./Portrait";

const QUESTIONER_LABELS = {
    prosecutor: "Examined by the prosecution",
    defense: "Cross-examined by the defense"
};

const KNOWLEDGE_LABELS = {
    known: "Within the witness's knowledge",
    unknown: "Outside the witness's knowledge",
    uncertain: "Witness uncertain"
};

function humanize(value) {
    return String(value || "").replace(/_/g, " ");
}

function Paragraphs({ text }) {
    return String(text || "")
        .split(/\n{2,}/)
        .filter((part) => part.trim())
        .map((part, index) => <p key={index}>{part}</p>);
}

function EvidenceCited({ items }) {
    if (!Array.isArray(items) || items.length === 0) return null;
    return (
        <p className="statement-meta">
            Evidence cited: {items.map((item) => <code key={item}>{item}</code>)}
        </p>
    );
}

function CompletedBody({ entry }) {
    const c = entry.content || {};

    switch (entry.node) {
        case "witness_response":
            return (
                <div className="statement-testimony">
                    {c.question && (
                        <div className="testimony-line testimony-question">
                            <span className="testimony-label">Question</span>
                            <p>{c.question}</p>
                        </div>
                    )}
                    <div className="testimony-line testimony-answer">
                        <span className="testimony-label">Answer</span>
                        <Paragraphs text={c.response} />
                    </div>
                    <p className="statement-meta">
                        {KNOWLEDGE_LABELS[c.knowledge_status] && (
                            <span className="statement-tag">{KNOWLEDGE_LABELS[c.knowledge_status]}</span>
                        )}
                        {c.contradicts_previous_statement && (
                            <span className="statement-tag tag-alert">Contradicts earlier testimony</span>
                        )}
                    </p>
                    <EvidenceCited items={c.supporting_evidence} />
                </div>
            );

        case "judge_evaluation":
            return (
                <>
                    {c.decision && (
                        <p className="statement-decision">
                            Ruling: <strong>{DECISION_LABELS[c.decision] || humanize(c.decision)}</strong>
                            {c.target_agent && c.question && (
                                <> — question to the {humanize(c.target_agent)}: “{c.question}”</>
                            )}
                        </p>
                    )}
                    <Paragraphs text={c.reasoning} />
                </>
            );

        case "final_verdict":
            return (
                <>
                    <p className="statement-decision">
                        Outcome: <strong>{humanize(c.outcome).toUpperCase()}</strong>
                        {c.accused && <> — accused: {c.accused}</>}
                    </p>
                    <Paragraphs text={c.reasoning} />
                    <p className="statement-meta">The full judgment is set out below.</p>
                </>
            );

        case "evidence_analysis":
        case "additional_evidence_analysis":
            return (
                <>
                    {Array.isArray(c.findings) && c.findings.length > 0 ? (
                        <ul className="statement-findings">
                            {c.findings.map((finding, index) => (
                                <li key={index}>
                                    {finding?.status && (
                                        <span className={`finding-status finding-${finding.status}`}>
                                            {finding.status}
                                        </span>
                                    )}{" "}
                                    {finding?.finding}
                                </li>
                            ))}
                        </ul>
                    ) : (
                        <p className="statement-meta">No findings were reported.</p>
                    )}
                    {Array.isArray(c.contradictions) && c.contradictions.length > 0 && (
                        <details className="statement-more">
                            <summary>Contradictions noted ({c.contradictions.length})</summary>
                            <ul>{c.contradictions.map((item, i) => <li key={i}>{item}</li>)}</ul>
                        </details>
                    )}
                </>
            );

        case "answer_user_question":
            return (
                <div className="statement-testimony">
                    {c.question && (
                        <div className="testimony-line testimony-question">
                            <span className="testimony-label">Your question</span>
                            <p>{c.question}</p>
                        </div>
                    )}
                    <div className="testimony-line testimony-answer">
                        <span className="testimony-label">Answer</span>
                        <Paragraphs text={c.answer} />
                    </div>
                </div>
            );

        default:
            return (
                <>
                    <Paragraphs text={c.argument} />
                    {(c.reasoning || c.supporting_evidence?.length > 0) && (
                        <details className="statement-more">
                            <summary>Reasoning and evidence cited</summary>
                            <Paragraphs text={c.reasoning} />
                            <EvidenceCited items={c.supporting_evidence} />
                        </details>
                    )}
                </>
            );
    }
}

// Text of a statement that is still being generated, field by field, in the
// order the model produces them.
function LiveBody({ entry }) {
    const fields = Object.entries(entry.fields || {}).filter(([, text]) => text);

    if (fields.length === 0) {
        return <p className="statement-pending">Preparing a statement…</p>;
    }

    const single = fields.length === 1 && ["argument", "finding", "response", "reasoning"].includes(fields[0][0]);

    return (
        <>
            {fields.map(([name, text], index) => {
                const last = index === fields.length - 1;
                const value = name === "decision"
                    ? DECISION_LABELS[text] || humanize(text)
                    : name === "outcome" ? humanize(text).toUpperCase() : text;

                return (
                    <div key={name} className="live-field">
                        {!single && FIELD_LABELS[name] && (
                            <span className="testimony-label">{FIELD_LABELS[name]}</span>
                        )}
                        <p>
                            {value}
                            {last && entry.live && <span className="typing-caret" aria-hidden="true" />}
                        </p>
                    </div>
                );
            })}
        </>
    );
}

function Statement({ entry }) {
    const person = castFor(entry.speaker, entry.details) || CAST.judge;
    const label = STATEMENT_LABELS[entry.node] || "Statement";
    const context = [
        person.side,
        Number.isInteger(entry.round) && entry.speaker !== "witness" ? `Round ${entry.round}` : null
    ].filter(Boolean).join(" · ");

    return (
        <li className={`statement statement-${entry.speaker}${entry.live ? " statement-live" : ""}${entry.interrupted ? " statement-interrupted" : ""}`}>
            <div className="statement-portrait">
                <Portrait person={person} size="sm" speaking={entry.live} />
            </div>

            <div className="statement-card">
                <header className="statement-header">
                    <span className="statement-context">{context}</span>
                    <span className="statement-seq">
                        {entry.live ? (
                            <span className="live-badge">
                                <span className="typing-dots" aria-hidden="true"><i /><i /><i /></span>
                                {entry.speaker === "witness" ? "Testifying" : "Speaking"}
                            </span>
                        ) : entry.interrupted ? (
                            "Interrupted"
                        ) : entry.finished ? (
                            "Entering the record"
                        ) : entry.seq ? (
                            `Record No. ${entry.seq}`
                        ) : null}
                    </span>
                </header>

                <div className="statement-speaker">
                    <strong>{person.name}</strong>
                    <span>{person.role} — {label}</span>
                    {entry.speaker === "witness" && QUESTIONER_LABELS[entry.details?.questioner] && (
                        <span className="statement-examiner">{QUESTIONER_LABELS[entry.details.questioner]}</span>
                    )}
                </div>

                <div className="statement-body" aria-live={entry.live ? "off" : undefined}>
                    {entry.fields ? <LiveBody entry={entry} /> : <CompletedBody entry={entry} />}
                </div>

                {entry.interrupted && (
                    <p className="statement-meta">
                        This statement was interrupted before it was completed and is not part of the record.
                    </p>
                )}
            </div>
        </li>
    );
}

// Chronological transcript. Follows new entries while the reader is at the
// bottom; stays put if they scrolled up to read earlier statements.
export default function ProceedingsTimeline({ entries, emptyText }) {
    const listRef = useRef(null);
    const stickToBottom = useRef(true);

    const liveSize = entries.reduce(
        (total, entry) => total + (entry.fields ? Object.values(entry.fields).join("").length : 0),
        0
    );

    useEffect(() => {
        const list = listRef.current;
        if (list && stickToBottom.current) list.scrollTop = list.scrollHeight;
    }, [entries.length, liveSize]);

    const handleScroll = () => {
        const list = listRef.current;
        if (!list) return;
        stickToBottom.current = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    };

    return (
        <section className="proceedings" aria-label="Proceedings">
            <header className="proceedings-header">
                <h3>Record of Proceedings</h3>
                <span>{entries.filter((entry) => entry.kind === "speech" && !entry.fields).length} statements on record</span>
            </header>

            {entries.length === 0 ? (
                <p className="proceedings-empty">{emptyText}</p>
            ) : (
                <ol className="proceedings-list" ref={listRef} onScroll={handleScroll}>
                    {entries.map((entry) =>
                        entry.kind === "note" ? (
                            <li key={entry.key} className={`proceedings-note note-${entry.tone}`}>
                                <span>{entry.text}</span>
                            </li>
                        ) : (
                            <Statement key={entry.key} entry={entry} />
                        )
                    )}
                </ol>
            )}
        </section>
    );
}
