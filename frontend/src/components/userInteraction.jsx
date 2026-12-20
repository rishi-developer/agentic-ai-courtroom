
import { useEffect, useState } from "react";

const API_URL = "http://localhost:8000";

export default function UserInteraction({ interaction, trialId }) {
    const [loading, setLoading] = useState(false);
    const [submitted, setSubmitted] = useState(false);
    const [error, setError] = useState("");

    useEffect(() => {
        setSubmitted(false);
        setError("");
    }, [interaction]);

    if (!interaction) return null;

    const handleContinue = async () => {
        try {
            setLoading(true);
            setSubmitted(true);
            setError("");

            const response = await fetch(
                `${API_URL}/api/trials/${trialId}/resume`,
                {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json"
                    },
                    body: JSON.stringify({
                        action: "continue"
                    })
                }
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail || "Unable to resume trial"
                );
            }

        } catch (err) {
            setSubmitted(false);
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    return (
        <div>
            <h2>User Interaction Required</h2>

            <p>{interaction.message}</p>

            {submitted ? (
                <p>
                    {loading
                        ? "Resume request submitted. Waiting for courtroom updates..."
                        : "Continue request submitted. Waiting for the next courtroom interaction or verdict."}
                </p>
            ) : (
                <>
                    <h3>Available Actions</h3>

                    {interaction.available_actions?.includes("continue") && (
                        <button
                            onClick={handleContinue}
                            disabled={loading}
                        >
                            Continue Trial
                        </button>
                    )}
                </>
            )}

            {error && <p style={{ color: "red" }}>{error}</p>}
        </div>
    );
}
