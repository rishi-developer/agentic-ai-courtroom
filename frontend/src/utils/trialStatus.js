// Shared metadata for the trial statuses written by the backend
// (see backend/app/services/trial_execution_service.py and graph/nodes.py).

export const TRIAL_STATUSES = {
    pending: {
        label: "Pending",
        description: "The trial has been created and is awaiting execution.",
        color: "#6b7280",
        active: true
    },
    running: {
        label: "Running",
        description: "The trial is currently executing.",
        color: "#2563eb",
        active: true
    },
    // Set by the initialization node while the courtroom graph is executing.
    in_progress: {
        label: "In Progress",
        description: "The trial is currently executing.",
        color: "#2563eb",
        active: true
    },
    waiting_for_user: {
        label: "Waiting for User",
        description: "The courtroom is paused and requires your input to continue.",
        color: "#d97706",
        active: true
    },
    completed: {
        label: "Completed",
        description: "The trial has finished.",
        color: "#16a34a",
        active: false
    },
    failed: {
        label: "Failed",
        description: "The trial execution failed before reaching a verdict.",
        color: "#dc2626",
        active: false
    }
};

// Statuses offered in the Trial History filter.
export const STATUS_FILTER_OPTIONS = Object.entries(TRIAL_STATUSES).map(
    ([value, meta]) => ({ value, label: meta.label })
);

export function getStatusMeta(status) {
    return (
        TRIAL_STATUSES[status] || {
            label: status ? String(status).replace(/_/g, " ") : "Unknown",
            description: "",
            color: "#6b7280",
            active: false
        }
    );
}

// True while the trial may still change (not completed or failed).
export function isTrialActive(status) {
    return Boolean(TRIAL_STATUSES[status]?.active);
}

// Backend timestamps from SQLite are UTC but may lack a timezone suffix.
export function formatDateTime(value) {
    if (!value) return "—";

    const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(value);
    const date = new Date(hasZone ? value : `${value}Z`);

    if (Number.isNaN(date.getTime())) return String(value);

    return date.toLocaleString();
}
