import { castFor, CAST } from "../utils/courtroomCast";
import { latestStatementBy, STATEMENT_LABELS, statementText } from "../utils/dialogue";
import { getStatusMeta } from "../utils/trialStatus";
import Portrait from "./Portrait";

const CONNECTION_LABELS = {
    connecting: "Connecting",
    open: "Live",
    reconnecting: "Reconnecting",
    closed: "Disconnected",
    ended: "Up to date"
};

const EXCERPT_CHARS = 260;

function excerpt(text, live) {
    const value = String(text || "").replace(/\s+/g, " ").trim();
    if (value.length <= EXCERPT_CHARS) return value;
    // While speaking, show the newest words; otherwise the opening words.
    return live
        ? `…${value.slice(-EXCERPT_CHARS)}`
        : `${value.slice(0, EXCERPT_CHARS)}…`;
}

function Seat({ speaker, entries, activeSpeaker, executing, concluded, emptyText, size = "md", className = "" }) {
    const latest = latestStatementBy(entries, speaker);
    const person = castFor(speaker, latest?.details) || CAST[speaker];
    const speaking = activeSpeaker === speaker;

    let state = concluded ? "Proceedings closed" : "Listening";
    if (speaking) state = speaker === "witness" ? "Testifying" : "Speaking";
    else if (!latest) state = executing ? "Waiting" : "No statement";

    const text = statementText(latest);

    return (
        <article
            className={`seat seat-${speaker}${speaking ? " seat-speaking" : ""} ${className}`}
            aria-label={`${person.name}, ${person.role}: ${state}`}
        >
            <div className="seat-identity">
                <Portrait person={person} size={size} speaking={speaking} />
                <div className="seat-names">
                    <span className="seat-side">{person.side}</span>
                    <strong className="seat-name">{person.name}</strong>
                    <span className="seat-role">{person.role}</span>
                    <span className={`seat-state${speaking ? " is-live" : ""}`}>
                        {speaking && <span className="live-dot" aria-hidden="true" />}
                        {state}
                    </span>
                </div>
            </div>

            <p className="seat-line">
                {text ? (
                    <>
                        {latest && STATEMENT_LABELS[latest.node] && (
                            <span className="seat-line-label">{STATEMENT_LABELS[latest.node]}: </span>
                        )}
                        “{excerpt(text, latest?.live)}”
                        {speaking && <span className="typing-caret" aria-hidden="true" />}
                    </>
                ) : (
                    <span className="seat-line-empty">
                        {speaking ? "Preparing a statement…" : emptyText}
                    </span>
                )}
            </p>
        </article>
    );
}

// The courtroom at a glance: who is speaking, who is listening, and the
// current state of the proceedings. Everything shown comes from events.
export default function CourtroomStage({
    trialId,
    entries,
    activeSpeaker,
    status,
    stageLabel,
    round,
    connection,
    executing,
    concluded,
    witnessCalled
}) {
    const statusMeta = getStatusMeta(status);
    const analystSpoke = entries.some(
        (entry) => entry.kind === "speech" && entry.speaker === "evidence_analyst"
    );

    return (
        <section className="court-stage" aria-label="Courtroom">
            <header className="court-status">
                <div className="court-status-item">
                    <span className="court-status-label">Trial</span>
                    <strong>#{trialId}</strong>
                </div>
                <div className="court-status-item">
                    <span className="court-status-label">Round</span>
                    <strong>{round ?? "—"}</strong>
                </div>
                <div className="court-status-item court-status-stage">
                    <span className="court-status-label">Stage</span>
                    <strong>{stageLabel}</strong>
                </div>
                <div className="court-status-item">
                    <span className="court-status-label">Status</span>
                    <strong className={`court-status-chip status-${status || "unknown"}`} title={statusMeta.description}>
                        {statusMeta.label}
                    </strong>
                </div>
                <div className={`court-status-item court-live connection-${connection}`} role="status">
                    <span className="live-dot" aria-hidden="true" />
                    {CONNECTION_LABELS[connection]}
                </div>
            </header>

            <div className="court-bench">
                <Seat
                    speaker="judge"
                    entries={entries}
                    activeSpeaker={activeSpeaker}
                    executing={executing}
                    concluded={concluded}
                    emptyText="The court will evaluate once both sides have been heard."
                    size="lg"
                    className="seat-judge-main"
                />
                {(analystSpoke || activeSpeaker === "evidence_analyst") && (
                    <Seat
                        speaker="evidence_analyst"
                        entries={entries}
                        activeSpeaker={activeSpeaker}
                        executing={executing}
                        concluded={concluded}
                        emptyText="Evidence has not been analyzed yet."
                        size="sm"
                    />
                )}
            </div>

            <div className="court-floor">
                <Seat
                    speaker="prosecutor"
                    entries={entries}
                    activeSpeaker={activeSpeaker}
                    executing={executing}
                    concluded={concluded}
                    emptyText="The prosecution has not addressed the court yet."
                />

                {witnessCalled || activeSpeaker === "witness" ? (
                    <Seat
                        speaker="witness"
                        entries={entries}
                        activeSpeaker={activeSpeaker}
                        executing={executing}
                        concluded={concluded}
                        emptyText="The witness has taken the stand."
                        className="seat-witness-stand"
                    />
                ) : (
                    <div className="seat seat-empty-stand" aria-label="Witness stand">
                        <span className="seat-side">Witness Stand</span>
                        <p className="seat-line-empty">No witness has been called yet.</p>
                    </div>
                )}

                <Seat
                    speaker="defense"
                    entries={entries}
                    activeSpeaker={activeSpeaker}
                    executing={executing}
                    concluded={concluded}
                    emptyText="The defense has not addressed the court yet."
                />
            </div>
        </section>
    );
}
