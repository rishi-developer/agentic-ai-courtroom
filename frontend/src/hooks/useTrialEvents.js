import { useEffect, useState } from "react";

const API_URL = "http://localhost:8000";

export function useTrialEvents(trialId) {

    const [events, setEvents] = useState([]);
    const [connected, setConnected] = useState(false);
    const [error, setError] = useState(null);
    const [userInteraction, setUserInteraction] = useState(null);

    useEffect(() => {

        if (!trialId) return;

        const eventSource = new EventSource(
            `${API_URL}/api/trials/${trialId}/events`
        );

        eventSource.onopen = () => {
            setConnected(true);
            setError(null);
        };

        eventSource.addEventListener("trial_update", (event) => {

            const data = JSON.parse(event.data);

            setEvents(previous => [
                ...previous,
                {
                    id: event.lastEventId,
                    ...data
                }
            ]);
        });

        // eventSource.addEventListener("trial_completed", (event) => {

        //     const data = JSON.parse(event.data);

        //     setEvents(previous => [
        //         ...previous,
        //         {
        //             id: event.lastEventId,
        //             ...data
        //         }
        //     ]);

        //     eventSource.close();
        //     setConnected(false);
        // });




        eventSource.addEventListener("trial_completed", (event) => {
            const data = JSON.parse(event.data);

            setEvents(previous => [
                ...previous,
                { id: event.lastEventId, ...data }
            ]);

            setUserInteraction(null);
            setConnected(false);
            setError(null);

            eventSource.close();
        });

        eventSource.addEventListener("trial_failed", (event) => {

            const data = JSON.parse(event.data);

            setEvents(previous => [
                ...previous,
                {
                    id: event.lastEventId,
                    ...data
                }
            ]);

            eventSource.close();
            setConnected(false);
            setError("Trial execution failed");
        });


        eventSource.addEventListener("user_interaction_required", (event) => {
            console.log("USER INTERACTION EVENT RECEIVED:", event.data);

            const data = JSON.parse(event.data);
            setUserInteraction(data);
        });

        eventSource.onerror = () => {
            setConnected(false);
            setError("Connection interrupted. Reconnecting...");
        };

        return () => {
            eventSource.close();
        };

    }, [trialId]);

    return {
        events,
        connected,
        error,
        userInteraction
    };
}