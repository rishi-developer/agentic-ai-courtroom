// Consistent loading, error and empty-state presentation used across the
// courtroom screens.

export function LoadingState({ message = "Loading...", inline = false }) {
    return (
        <div
            className={`feedback feedback-loading${inline ? " feedback-inline" : ""}`}
            role="status"
            aria-live="polite"
        >
            <span className="spinner" aria-hidden="true" />
            <span>{message}</span>
        </div>
    );
}

export function ErrorState({ message, requestId, onRetry, retryLabel = "Retry", retrying = false, children }) {
    return (
        <div className="feedback feedback-error" role="alert">
            <p>{message}</p>
            {requestId && (
                <p>
                    <small>Reference: {requestId}</small>
                </p>
            )}
            {children}
            {onRetry && (
                <button type="button" onClick={onRetry} disabled={retrying}>
                    {retrying ? "Retrying..." : retryLabel}
                </button>
            )}
        </div>
    );
}

export function EmptyState({ children }) {
    return <p className="feedback-empty">{children}</p>;
}

export function Notice({ tone = "info", children, role = "status" }) {
    return (
        <div className={`notice notice-${tone}`} role={role}>
            {children}
        </div>
    );
}
