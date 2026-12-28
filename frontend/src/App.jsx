
import { useRef, useState } from "react";
import { ErrorState } from "./components/Feedback";
import TrialActivity from "./components/TrialActivity";
import TrialStatus from "./components/TrialStatus";
import TrialVerdict from "./components/TrialVerdict";
import TrialHistory from "./pages/TrialHistory";
import TrialDetails from "./pages/TrialDetails";
import { navigate, useHashRoute } from "./hooks/useHashRoute";
import { useTrialStatus } from "./hooks/useTrialStatus";
import { requestJson } from "./utils/api";
import { isTrialActive } from "./utils/trialStatus";

function newIdempotencyKey() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function App() {
  const [caseId, setCaseId] = useState("");
  const [createdTrialId, setCreatedTrialId] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Reused when a creation request may have reached the server but its reply
  // was lost, so retrying cannot start a second trial for the same request.
  const pendingCreation = useRef(null);
  // Synchronous guard against a second submit before the re-render.
  const creating = useRef(false);

  const route = useHashRoute();
  const detailsMatch = route.path.match(/^\/trials\/([^/]+)$/);
  const currentView =
    route.path === "/history" ? "history" : detailsMatch ? "details" : "start";

  // The trial shown on the start screen lives in the URL (#/?trial=ID), so a
  // browser refresh restores it instead of losing it.
  const trialParam = currentView === "start" ? route.query.get("trial") : null;
  const trialId =
    /^\d+$/.test(trialParam || "") && Number(trialParam) > 0
      ? Number(trialParam)
      : null;
  const invalidTrialParam = trialParam !== null && trialId === null;

  const trialStatus = useTrialStatus(trialId);

  const startTrial = async (event) => {
    event?.preventDefault();

    if (loading || creating.current) return;

    const parsedCaseId = Number(caseId);

    if (!caseId || !Number.isInteger(parsedCaseId) || parsedCaseId <= 0) {
      setError("Please enter a valid Case ID");
      return;
    }

    if (
      trialId &&
      isTrialActive(trialStatus.status) &&
      !window.confirm(
        `Trial #${trialId} is still in progress. Start another trial anyway?`
      )
    ) {
      return;
    }

    if (pendingCreation.current?.caseId !== parsedCaseId) {
      pendingCreation.current = { caseId: parsedCaseId, key: newIdempotencyKey() };
    }

    creating.current = true;

    try {
      setLoading(true);
      setError("");

      const data = await requestJson("/api/trials/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": pendingCreation.current.key
        },
        body: JSON.stringify({
          case_id: parsedCaseId,
        }),
        fallbackMessage: "Failed to start trial"
      });

      pendingCreation.current = null;
      setCreatedTrialId(data.id);
      navigate("/", { trial: String(data.id) });
    } catch (err) {
      // After a network failure the request may have been processed: keep
      // the key so a retry returns that trial instead of creating another.
      if (!err.network) pendingCreation.current = null;

      setError(
        err.network
          ? `${err.message} If the trial was created, retrying will not create a duplicate.`
          : err.message
      );
    } finally {
      creating.current = false;
      setLoading(false);
    }
  };

  return (
    <div className="app-shell">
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

      <form className="start-form" onSubmit={startTrial} noValidate>
        <input
          type="number"
          min="1"
          step="1"
          placeholder="Enter Case ID"
          aria-label="Case ID"
          value={caseId}
          onChange={(e) => setCaseId(e.target.value)}
          disabled={loading}
        />

        <button type="submit" disabled={loading}>
          {loading ? "Starting..." : "Start Trial"}
        </button>
      </form>

      {error && <p className="text-error" role="alert">{error}</p>}

      {invalidTrialParam && (
        <ErrorState message="The trial ID in the address is not valid.">
          <p><a href="#/">Start a new trial</a></p>
        </ErrorState>
      )}

      {trialId && (
        <div className="live-trial" key={trialId}>
          {createdTrialId === trialId ? (
            <h3>Trial Started Successfully!</h3>
          ) : (
            <h3>Trial #{trialId}</h3>
          )}

          <p>
            <a href={`#/trials/${trialId}`}>View trial details</a>
          </p>

          <TrialStatus
            trialId={trialId}
            trial={trialStatus.trial}
            error={trialStatus.error}
            notFound={trialStatus.notFound}
            loading={trialStatus.loading}
            onRetry={trialStatus.refresh}
          />

          {!trialStatus.notFound && (
            <>
              <TrialActivity
                trialId={trialId}
                status={trialStatus.status}
                onStatusRefresh={trialStatus.refresh}
              />

              <TrialVerdict trialId={trialId} status={trialStatus.status} />
            </>
          )}
        </div>
      )}
      </>
      )}
    </div>
  );
}

export default App;
