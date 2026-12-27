
import { useEffect, useState } from "react";

const API_URL = "http://localhost:8000";

export default function TrialVerdict({ trialId }) {
    const [verdict, setVerdict] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    useEffect(() => {
        if (!trialId) return;

        let cancelled = false;
        let intervalId;

        const fetchVerdict = async () => {
            try {
                const response = await fetch(
                    `${API_URL}/api/trials/${trialId}/verdict`
                );

                if (response.status === 404) {
                    if (!cancelled) {
                        setVerdict(null);
                        setLoading(false);
                    }
                    return;
                }

                if (!response.ok) {
                    throw new Error("Failed to fetch verdict.");
                }

                const data = await response.json();

                if (!cancelled) {
                    setVerdict(data);
                    setLoading(false);

                    // Verdict received. Stop polling.
                    clearInterval(intervalId);
                }
            } catch (err) {
                if (!cancelled) {
                    setError(err.message);
                    setLoading(false);
                }
            }
        };

        setVerdict(null);
        setLoading(true);
        setError("");

        fetchVerdict();

        intervalId = setInterval(fetchVerdict, 3000);

        return () => {
            cancelled = true;
            clearInterval(intervalId);
        };
    }, [trialId]);

    if (loading) return <p>Loading verdict...</p>;

    if (error) return <p>{error}</p>;

    if (!verdict) {
        return (
            <p>
                Verdict is not available yet.
                Waiting for trial completion...
            </p>
        );
    }

    return <VerdictContent verdict={verdict} />;
}

// Presentational verdict view, shared with the Trial Details screen.
export function VerdictContent({ verdict }) {
    return (
        <div>
            <h2>Final Verdict</h2>

            <h3>Outcome: {verdict.outcome.toUpperCase()}</h3>

            <p><strong>Accused:</strong> {verdict.accused}</p>

            <h3>Prosecution Assessment</h3>
            <p>{verdict.prosecution_assessment}</p>

            <h3>Defense Assessment</h3>
            <p>{verdict.defense_assessment}</p>

            <h3>Evidence Considered</h3>
            <ul>
                {verdict.evidence_considered?.map((item, index) => (
                    <li key={index}>{item}</li>
                ))}
            </ul>

            <h3>Judge's Reasoning</h3>
            <p>{verdict.reasoning}</p>

            <h3>Unresolved Questions</h3>
            <ul>
                {verdict.unresolved_questions?.map((item, index) => (
                    <li key={index}>{item}</li>
                ))}
            </ul>

            <h3>Limitations</h3>
            <ul>
                {verdict.limitations?.map((item, index) => (
                    <li key={index}>{item}</li>
                ))}
            </ul>
        </div>
    );
}
