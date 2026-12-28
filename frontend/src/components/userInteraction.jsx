
import { useRef, useState } from "react";
import { requestJson } from "../utils/api";

// `interactionId` identifies the courtroom pause being shown. The component
// stays mounted across pauses so a request in flight is never forgotten, even
// while a page refresh is still replaying earlier pauses.
//
// `status` (optional) is the trial status from the backend. The action is
// only offered while the trial is actually waiting for user input, which
// prevents duplicate responses after a refresh or from another tab.
export default function UserInteraction({ interaction, interactionId, trialId, status, onStatusRefresh }) {
    const [loading, setLoading] = useState(false);
    // The pause that was answered successfully, and an error tied to a pause.
    const [respondedId, setRespondedId] = useState(null);
    const [error, setError] = useState(null);
    // Synchronous guard: two clicks in the same tick both see stale state.
    const inFlight = useRef(false);

    if (!interaction) return null;

    const statusKnown = status !== undefined && status !== null;
    const waitingForUser = !statusKnown || status === "waiting_for_user";
    const submitted = loading || (respondedId !== null && respondedId === interactionId);
    const errorMessage = error && error.id === interactionId ? error.message : "";

    const handleContinue = async () => {
        if (inFlight.current || submitted) return;

        inFlight.current = true;
        const answeredId = interactionId;

        try {
            setLoading(true);
            setError(null);

            // The backend runs the next courtroom segment before replying, so
            // this request stays open until the next pause or the verdict.
            await requestJson(`/api/trials/${trialId}/resume`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    action: "continue"
                }),
                fallbackMessage: "Unable to resume trial"
            });

            setRespondedId(answeredId);

        } catch (err) {
            let message;

            if (err.network) {
                message =
                    "The connection was lost before the server confirmed your response. " +
                    "The trial may already be continuing; its status will update shortly.";
            } else if (err.status === 400 && /not waiting/i.test(err.message)) {
                message =
                    "The courtroom is no longer waiting for input. " +
                    "This response may already have been submitted.";
            } else if (err.status >= 500) {
                message = "The courtroom could not continue the trial. Check the trial status above.";
            } else {
                message = err.message;
            }

            setRespondedId(null);
            setError({ id: interactionId, message });
            onStatusRefresh?.();
        } finally {
            inFlight.current = false;
            setLoading(false);
        }
    };

    return (
        <div className="interaction-panel" role="region" aria-label="User interaction">
            <h2>User Interaction Required</h2>

            <p>{interaction.message}</p>

            {submitted ? (
                <p className="interaction-progress" role="status">
                    <span className="spinner" aria-hidden="true" />
                    {loading
                        ? "Resume request submitted. Waiting for courtroom updates..."
                        : "Continue request submitted. Waiting for the next courtroom interaction or verdict."}
                </p>
            ) : waitingForUser ? (
                <>
                    <h3>Available Actions</h3>

                    {interaction.available_actions?.includes("continue") && (
                        <button
                            type="button"
                            onClick={handleContinue}
                            disabled={loading}
                        >
                            Continue Trial
                        </button>
                    )}
                </>
            ) : (
                <p className="interaction-progress" role="status">
                    <span className="spinner" aria-hidden="true" />
                    A response has been received. The courtroom is continuing...
                </p>
            )}

            {errorMessage && <p className="text-error" role="alert">{errorMessage}</p>}
        </div>
    );
}
