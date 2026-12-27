
import { useState } from "react";
import TrialActivity from "./components/TrialActivity";
import TrialStatus from "./components/TrialStatus";
import TrialVerdict from "./components/TrialVerdict";
import TrialHistory from "./pages/TrialHistory";
import TrialDetails from "./pages/TrialDetails";
import { useHashRoute } from "./hooks/useHashRoute";

const API_URL = "http://localhost:8000";

function App() {
  const [caseId, setCaseId] = useState("");
  const [trialId, setTrialId] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const route = useHashRoute();
  const detailsMatch = route.path.match(/^\/trials\/([^/]+)$/);
  const currentView =
    route.path === "/history" ? "history" : detailsMatch ? "details" : "start";

  const startTrial = async () => {
    if (!caseId || Number(caseId) <= 0) {
      setError("Please enter a valid Case ID");
      return;
    }

    try {
      setLoading(true);
      setError("");
      setTrialId(null);

      const response = await fetch(`${API_URL}/api/trials/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          case_id: Number(caseId),
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Failed to start trial");
      }

      setTrialId(data.id);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ padding: "30px" }}>
      <h1>AI Courtroom</h1>

      <nav
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "center",
          gap: "20px",
          marginBottom: "24px"
        }}
      >
        <a
          href="#/"
          style={{ fontWeight: currentView === "start" ? 600 : 400 }}
        >
          New Trial
        </a>
        <a
          href="#/history"
          style={{
            fontWeight: currentView !== "start" ? 600 : 400
          }}
        >
          Trial History
        </a>
      </nav>

      {currentView === "history" && <TrialHistory query={route.query} />}

      {currentView === "details" && (
        <TrialDetails
          trialId={decodeURIComponent(detailsMatch[1])}
          backQuery={route.query.get("from") || ""}
        />
      )}

      {currentView === "start" && (
      <>
      <h2>Start a New Trial</h2>

      <input
        type="number"
        placeholder="Enter Case ID"
        value={caseId}
        onChange={(e) => setCaseId(e.target.value)}
      />

      <button onClick={startTrial} disabled={loading}>
        {loading ? "Starting..." : "Start Trial"}
      </button>

      {error && <p style={{ color: "red" }}>{error}</p>}
      {trialId && (
        <>
          <h3>Trial Started Successfully!</h3>

          <p>
            <a href={`#/trials/${trialId}`}>View trial details</a>
          </p>

          <TrialStatus trialId={trialId} />

          <TrialActivity trialId={trialId} />

          <TrialVerdict trialId={trialId} />
        </>
      )}
      </>
      )}
    </div>
  );
}

export default App;
