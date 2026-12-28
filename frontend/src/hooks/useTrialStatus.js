import { useCallback, useEffect, useState } from "react";
import { requestJson } from "../utils/api";
import { isTrialActive } from "../utils/trialStatus";

// Poll interval while the trial can still change.
const ACTIVE_POLL_MS = 3000;

// Loads a trial's status from GET /api/trials/:id and keeps it current while
// the trial is pending, running or waiting. Polling stops once the trial is
// completed or failed, or when the trial does not exist.
export function useTrialStatus(trialId) {
    const [state, setState] = useState({ key: null, trial: null, error: null });
    const [refreshCount, setRefreshCount] = useState(0);

    const refresh = useCallback(() => setRefreshCount((count) => count + 1), []);

    useEffect(() => {
        if (!trialId) return;

        const controller = new AbortController();
        let timeoutId;
        let lastStatus = null;

        const fetchStatus = async () => {
            try {
                const data = await requestJson(`/api/trials/${trialId}`, {
                    signal: controller.signal,
                    fallbackMessage: "Unable to retrieve trial status."
                });

                lastStatus = data.status;
                setState({ key: trialId, trial: data, error: null });

                if (isTrialActive(data.status)) {
                    timeoutId = setTimeout(fetchStatus, ACTIVE_POLL_MS);
                }
            } catch (err) {
                if (err.name === "AbortError") return;

                // Keep the last known status visible after a transient failure.
                setState((previous) => ({
                    key: trialId,
                    trial: previous.key === trialId ? previous.trial : null,
                    error: err
                }));

                // A missing trial will not appear later; anything else is retried
                // while the trial may still be changing.
                if (err.status !== 404 && (lastStatus === null || isTrialActive(lastStatus))) {
                    timeoutId = setTimeout(fetchStatus, ACTIVE_POLL_MS);
                }
            }
        };

        fetchStatus();

        return () => {
            controller.abort();
            clearTimeout(timeoutId);
        };
    }, [trialId, refreshCount]);

    const current = state.key === trialId ? state : { trial: null, error: null };

    return {
        trial: current.trial,
        status: current.trial?.status ?? null,
        error: current.error,
        notFound: current.error?.status === 404,
        loading: !current.trial && !current.error,
        refresh
    };
}
