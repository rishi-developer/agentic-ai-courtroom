// Shared fetch helper: turns network failures and the backend's error
// envelope ({ detail, error: { code, message, request_id } }) into a
// readable message, so screens never show raw "Failed to fetch" text.

export const API_URL = "http://localhost:8000";

export const NETWORK_ERROR_MESSAGE =
    "Unable to reach the courtroom server. Check your connection and that the backend is running.";

export class ApiError extends Error {
    constructor(message, { status = 0, code = "", requestId = "", network = false } = {}) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
        this.requestId = requestId;
        this.network = network;
    }
}

function messageFromBody(body, fallback) {
    if (typeof body?.detail === "string" && body.detail) return body.detail;

    // Request validation errors (422) carry a list of problems.
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
        return body.detail
            .map((item) => item?.msg)
            .filter(Boolean)
            .join("; ") || fallback;
    }

    if (typeof body?.error?.message === "string" && body.error.message) {
        return body.error.message;
    }

    return fallback;
}

// Fetch JSON from the backend. Resolves with the parsed body; rejects with
// an ApiError (or the AbortError when the request was cancelled).
export async function requestJson(path, { fallbackMessage = "Request failed.", ...options } = {}) {
    let response;

    try {
        response = await fetch(`${API_URL}${path}`, options);
    } catch (err) {
        if (err?.name === "AbortError") throw err;
        throw new ApiError(NETWORK_ERROR_MESSAGE, { network: true });
    }

    const body = await response.json().catch(() => ({}));

    if (!response.ok) {
        throw new ApiError(messageFromBody(body, fallbackMessage), {
            status: response.status,
            code: body?.error?.code || "",
            requestId: body?.error?.request_id || response.headers.get("x-request-id") || ""
        });
    }

    return body;
}
