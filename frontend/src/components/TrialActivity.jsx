import { useTrialEvents } from "../hooks/useTrialEvents";
import UserInteraction from "./userInteraction";

export default function TrialActivity({ trialId }) {

    const { events, connected, error, userInteraction } =
        useTrialEvents(trialId);

    return (
        <div>
            <h2>Courtroom Activity</h2>

            <p>
                Connection: {connected ? "Connected" : "Disconnected"}
            </p>

            {error && <p>{error}</p>}

            {events.map((event, index) => (
                <div key={event.id || index}>
                    <strong>{event.stage}</strong>
                    <p>{event.message}</p>
                </div>
            ))}


            <UserInteraction
                interaction={userInteraction}
                trialId={trialId}
            />
        </div>
    );
}