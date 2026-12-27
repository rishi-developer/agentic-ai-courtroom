
import { useEffect, useState } from "react";
import TrialStatusBadge from "./TrialStatusBadge";

const API_URL = "http://localhost:8000";

export default function TrialStatus({ trialId }) {
  const [trial, setTrial] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!trialId) return;

    let cancelled = false;

    const fetchTrial = async () => {
      try {
        const response = await fetch(
          `${API_URL}/api/trials/${trialId}`
        );

        if (!response.ok) {
          throw new Error("Unable to retrieve trial status");
        }

        const data = await response.json();

        if (!cancelled) {
          setTrial(data);
          setError("");
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    };

    fetchTrial();

    const interval = setInterval(fetchTrial, 3000);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [trialId]);

  if (error) return <p>{error}</p>;
  if (!trial) return <p>Loading trial status...</p>;

  return (
    <div>
      <h2>Trial Status</h2>
      <p>Trial ID: {trial.id}</p>
      <p>Case ID: {trial.case_id}</p>
      <p>Status: <TrialStatusBadge status={trial.status} /></p>
    </div>
  );
}
