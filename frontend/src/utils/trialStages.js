// Presentation metadata for the courtroom events published by the backend
// (backend/app/services/trial_execution_service.py). Every phase and step
// shown in the UI is derived from events that were actually received; this
// module only maps their node/stage names to readable labels.

// Phases of the courtroom graph (backend/app/graph/courtroom_graph.py), in
// the order the workflow first reaches them.
export const TRIAL_PHASES = [
    { key: "setup", label: "Trial setup" },
    { key: "evidence", label: "Evidence analysis" },
    { key: "openings", label: "Opening statements" },
    { key: "witnesses", label: "Witness examination" },
    { key: "arguments", label: "Arguments" },
    { key: "judge", label: "Judge evaluation" },
    { key: "user", label: "Your input" },
    { key: "verdict", label: "Final verdict" }
];

// Graph node (trial_update events) -> phase and readable step name.
const NODE_INFO = {
    initialize_trial: { phase: "setup", label: "Trial initialized" },
    evidence_analysis: { phase: "evidence", label: "Evidence analyzed" },
    additional_evidence_analysis: { phase: "evidence", label: "Additional evidence analyzed" },
    prosecutor_opening: { phase: "openings", label: "Prosecution opening statement" },
    defense_opening: { phase: "openings", label: "Defense opening statement" },
    select_witness: { phase: "witnesses", label: "Witness selected" },
    prosecutor_question: { phase: "witnesses", label: "Prosecution questioned the witness" },
    witness_response: { phase: "witnesses", label: "Witness responded" },
    defense_question: { phase: "witnesses", label: "Defense questioned the witness" },
    advance_witness: { phase: "witnesses", label: "Witness examination finished" },
    prosecutor_argument: { phase: "arguments", label: "Prosecution argument" },
    defense_argument: { phase: "arguments", label: "Defense counterargument" },
    increment_debate_round: { phase: "arguments", label: "New debate round" },
    judge_evaluation: { phase: "judge", label: "Judge evaluated the arguments" },
    clarification: { phase: "judge", label: "Judge requested clarification" },
    answer_user_question: { phase: "user", label: "Judge answered your question" },
    final_verdict: { phase: "verdict", label: "Final verdict delivered" }
};

// Stage values used when an event carries no node name.
const STAGE_INFO = {
    initialization: NODE_INFO.initialize_trial,
    evidence_analysis: NODE_INFO.evidence_analysis,
    additional_evidence_analysis: NODE_INFO.additional_evidence_analysis,
    prosecutor_opening: NODE_INFO.prosecutor_opening,
    defense_opening: NODE_INFO.defense_opening,
    witness_selected: NODE_INFO.select_witness,
    witnesses_completed: { phase: "witnesses", label: "All witnesses examined" },
    prosecutor_question: NODE_INFO.prosecutor_question,
    prosecutor_questions_completed: { phase: "witnesses", label: "Prosecution finished questioning" },
    witness_response: NODE_INFO.witness_response,
    defense_question: NODE_INFO.defense_question,
    defense_questions_completed: { phase: "witnesses", label: "Defense finished questioning" },
    advance_witness: NODE_INFO.advance_witness,
    prosecutor_argument: NODE_INFO.prosecutor_argument,
    defense_argument: NODE_INFO.defense_argument,
    arguments: { phase: "arguments", label: "Arguments" },
    new_debate_round: NODE_INFO.increment_debate_round,
    investigation: { phase: "judge", label: "Investigation requested" },
    judge_evaluation: NODE_INFO.judge_evaluation,
    clarification: NODE_INFO.clarification,
    user_question_answered: NODE_INFO.answer_user_question,
    user_interaction_completed: { phase: "user", label: "Your response was received" },
    waiting_for_user: { phase: "user", label: "Courtroom paused for your input" },
    trial_completed: NODE_INFO.final_verdict
};

// Messages for the error_code carried by trial_failed events
// (backend/app/core/errors.py classify_exception).
const FAILURE_MESSAGES = {
    execution_interrupted:
        "Execution was interrupted (for example, the server shut down) and cannot be resumed automatically.",
    llm_rate_limited: "The AI provider was rate limiting requests.",
    llm_timeout: "The AI provider did not respond in time.",
    llm_unavailable: "The AI provider was unreachable.",
    llm_provider_configuration_error: "The AI provider rejected the server's configuration.",
    llm_request_rejected: "The AI provider rejected a request.",
    llm_provider_error: "The AI provider returned an error.",
    llm_token_limit_exceeded: "A request exceeded the AI model's context length.",
    trial_execution_error: "The courtroom workflow failed to execute.",
    database_busy: "The database was busy.",
    database_error: "A database error occurred."
};

export function describeFailure(errorCode) {
    return FAILURE_MESSAGES[errorCode] || "An unexpected error stopped the trial.";
}

function prettify(value) {
    if (!value) return "Courtroom update";
    const text = String(value).replace(/_/g, " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
}

// Phase key and readable title for one received event.
export function describeEvent(event) {
    switch (event.type) {
        case "user_interaction_required":
            return { phase: "user", title: "Courtroom paused for your input" };
        case "trial_paused":
            return { phase: "user", title: "Waiting for your input" };
        case "user_interaction_completed":
            return { phase: "user", title: "Your response was received" };
        case "judge_answer":
            return { phase: "user", title: "Judge answered your question" };
        case "trial_completed":
            return { phase: "verdict", title: "Trial completed" };
        case "trial_failed":
            return { phase: null, title: "Trial execution failed" };
        default: {
            const info = NODE_INFO[event.node] || STAGE_INFO[event.stage];
            return {
                phase: info?.phase || null,
                title: info?.label || prettify(event.node || event.stage)
            };
        }
    }
}

export function phaseLabel(key) {
    return TRIAL_PHASES.find((phase) => phase.key === key)?.label || "";
}

// Phase states for the progress view, derived only from received events and
// the trial status reported by the backend.
//   completed | active | waiting | pending | skipped | not_reached
export function computePhaseStates(events, status) {
    const reached = new Set();
    let latestPhase = null;

    for (const event of events) {
        const { phase } = describeEvent(event);
        if (!phase) continue;
        reached.add(phase);
        latestPhase = phase;
    }

    const failed = status === "failed" || events.some((e) => e.type === "trial_failed");
    const completed = !failed && (
        status === "completed" || events.some((e) => e.type === "trial_completed")
    );
    const waiting = !failed && !completed && status === "waiting_for_user";
    const finished = failed || completed;

    const latestIndex = TRIAL_PHASES.findIndex((phase) => phase.key === latestPhase);

    return TRIAL_PHASES.map((phase, index) => {
        let state;

        if (waiting && phase.key === "user") {
            state = "waiting";
        } else if (reached.has(phase.key)) {
            state = !finished && phase.key === latestPhase ? "active" : "completed";
        } else if (finished) {
            state = "not_reached";
        } else if (index < latestIndex) {
            // A later phase was reached without this one (e.g. no user input).
            state = "skipped";
        } else {
            state = "pending";
        }

        return { ...phase, state };
    });
}
