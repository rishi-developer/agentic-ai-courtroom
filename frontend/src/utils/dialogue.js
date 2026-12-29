// Builds the courtroom transcript from received events. Completed statements
// come from persisted trial_update events (which carry the agent's output);
// statements still being generated come from live drafts. Nothing here is
// invented: entries without recorded content are shown as procedural notes.
import { describeEvent, describeFailure } from "./trialStages";

export const STATEMENT_LABELS = {
    evidence_analysis: "Evidence analysis",
    additional_evidence_analysis: "Further evidence analysis",
    prosecutor_opening: "Opening statement",
    defense_opening: "Opening statement",
    prosecutor_argument: "Argument",
    defense_argument: "Counterargument",
    clarification: "Clarification",
    witness_response: "Testimony",
    judge_evaluation: "Evaluation",
    final_verdict: "Judgment",
    answer_user_question: "Answer to your question"
};

const SPEAKING_NODES = new Set(Object.keys(STATEMENT_LABELS));

export const DECISION_LABELS = {
    continue_trial: "Continue the trial",
    request_clarification: "Clarification requested",
    request_investigation: "Further investigation requested",
    request_another_round: "Another round of argument",
    conclude_trial: "Conclude the trial"
};

// Field labels for statements that stream more than one field.
export const FIELD_LABELS = {
    question: "Question",
    response: "Answer",
    decision: "Decision",
    outcome: "Outcome",
    prosecution_assessment: "On the prosecution's case",
    defense_assessment: "On the defense's case",
    reasoning: "Reasoning"
};

function speakerDetails(source) {
    return {
        witness_name: source.witness_name,
        witness_role: source.witness_role,
        questioner: source.questioner
    };
}

function noteFor(event) {
    switch (event.type) {
        case "trial_paused":
            return null; // always follows user_interaction_required
        case "user_interaction_required":
            return { tone: "pause", text: "The court pauses and awaits your direction." };
        case "user_interaction_completed":
            return { tone: "user", text: "Your direction was received. Proceedings resume." };
        case "trial_completed":
            return { tone: "complete", text: "The proceedings are concluded." };
        case "trial_failed":
            return { tone: "error", text: `The proceedings stopped. ${describeFailure(event.error_code)}` };
        default: {
            const { title } = describeEvent(event);
            const legacy = event.type === "trial_update" && SPEAKING_NODES.has(event.node);
            return {
                tone: "step",
                text: legacy ? `${title} (no transcript was recorded for this step)` : title
            };
        }
    }
}

export function buildTranscript(events, drafts) {
    const entries = [];

    events.forEach((event, index) => {
        const key = `e-${event.id || index}`;
        const seq = event.id ? Number(event.id) : null;

        if (event.type === "trial_update" && event.content && event.speaker) {
            entries.push({
                kind: "speech",
                key,
                seq,
                speaker: event.speaker,
                node: event.node,
                round: event.round,
                details: speakerDetails(event),
                content: event.content,
                live: false
            });
            return;
        }

        if (event.type === "judge_answer") {
            entries.push({
                kind: "speech",
                key,
                seq,
                speaker: "judge",
                node: "answer_user_question",
                details: {},
                content: { question: event.question, answer: event.answer },
                live: false
            });
            return;
        }

        const note = noteFor(event);
        if (note) entries.push({ kind: "note", key, seq, ...note });
    });

    drafts.forEach((draft) => {
        entries.push({
            kind: "speech",
            key: `live-${draft.stream_id}`,
            seq: null,
            speaker: draft.speaker,
            node: draft.node,
            round: draft.round,
            details: speakerDetails(draft),
            fields: draft.fields || {},
            live: !draft.interrupted && !draft.finished,
            finished: Boolean(draft.finished) && !draft.interrupted,
            interrupted: Boolean(draft.interrupted)
        });
    });

    return entries;
}

// Latest round reported by any statement (only speaking nodes carry it).
export function latestRound(entries) {
    for (let i = entries.length - 1; i >= 0; i -= 1) {
        if (Number.isInteger(entries[i].round)) return entries[i].round;
    }
    return null;
}

// The most recent statement of one speaker (live or completed).
export function latestStatementBy(entries, speaker) {
    for (let i = entries.length - 1; i >= 0; i -= 1) {
        if (entries[i].kind === "speech" && entries[i].speaker === speaker) return entries[i];
    }
    return null;
}

// Plain text of a statement, for the short excerpt shown on the stage.
export function statementText(entry) {
    if (!entry) return "";

    if (entry.fields) {
        const f = entry.fields;
        return (
            f.argument || f.response || f.reasoning || f.defense_assessment ||
            f.prosecution_assessment || f.finding || f.question || ""
        );
    }

    const c = entry.content || {};
    return (
        c.argument || c.response || c.answer || c.reasoning ||
        (Array.isArray(c.findings) ? c.findings.map((f) => f?.finding).filter(Boolean).join(" ") : "") ||
        ""
    );
}
