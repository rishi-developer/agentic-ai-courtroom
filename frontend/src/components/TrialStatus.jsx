
import { ErrorState, LoadingState } from "./Feedback";
import TrialStatusBadge from "./TrialStatusBadge";
import { getStatusMeta } from "../utils/trialStatus";

// Presents the status loaded by useTrialStatus (see App.jsx), so the status
// is fetched once per poll and shared with the activity and verdict views.
export default function TrialStatus({ trialId, trial, error, notFound, loading, onRetry }) {

  if (notFound) {
    return (
      <ErrorState
        message={`Trial #${trialId} was not found. It may have been deleted.`}
      >
        <p>
          <a href="#/">Start a new trial</a> or <a href="#/history">browse trial history</a>.
        </p>
      </ErrorState>
    );
  }

  if (loading) return <LoadingState message="Loading trial status..." />;

  if (!trial) {
    return (
      <ErrorState
        message={error?.message || "Unable to retrieve trial status."}
        requestId={error?.requestId}
        onRetry={onRetry}
      />
    );
  }

  const meta = getStatusMeta(trial.status);

  return (
    <div className="trial-status">
      <h2>Trial Status</h2>
      <p>Trial ID: {trial.id}</p>
      <p>Case ID: {trial.case_id}</p>
      <p>Status: <TrialStatusBadge status={trial.status} /></p>
      {meta.description && <p><small>{meta.description}</small></p>}

      {error && (
        <ErrorState
          message={`Unable to refresh the trial status: ${error.message} Showing the last known status.`}
          onRetry={onRetry}
          retryLabel="Retry now"
        />
      )}
    </div>
  );
}
