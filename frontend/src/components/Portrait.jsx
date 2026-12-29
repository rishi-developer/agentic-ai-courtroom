import { useState } from "react";

// Character portrait with a monogram fallback if the image cannot load.
// The person's name is always shown next to it, so the image is decorative.
export default function Portrait({ person, size = "md", speaking = false }) {
    const [failed, setFailed] = useState(false);

    return (
        <span className={`portrait portrait-${size}${speaking ? " is-speaking" : ""}`}>
            {failed || !person?.portrait ? (
                <span className="portrait-fallback" aria-hidden="true">
                    {person?.initials || "?"}
                </span>
            ) : (
                <img
                    src={person.portrait}
                    alt=""
                    width="240"
                    height="240"
                    decoding="async"
                    onError={() => setFailed(true)}
                />
            )}
        </span>
    );
}
