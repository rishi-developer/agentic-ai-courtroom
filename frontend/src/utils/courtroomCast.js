// Courtroom participants. Each one is an AI agent of the backend
// (backend/app/agents); names are role titles, not invented people.
// Portraits are original illustrations stored in src/assets/courtroom.
import judgePortrait from "../assets/courtroom/judge.svg";
import prosecutorPortrait from "../assets/courtroom/prosecutor.svg";
import defensePortrait from "../assets/courtroom/defense.svg";
import witnessPortrait from "../assets/courtroom/witness.svg";
import analystPortrait from "../assets/courtroom/analyst.svg";

export const CAST = {
    judge: {
        key: "judge",
        name: "The Presiding Judge",
        role: "Judge · AI agent",
        side: "Bench",
        portrait: judgePortrait,
        initials: "J"
    },
    prosecutor: {
        key: "prosecutor",
        name: "Prosecuting Counsel",
        role: "Prosecution · AI agent",
        side: "Prosecution",
        portrait: prosecutorPortrait,
        initials: "P"
    },
    defense: {
        key: "defense",
        name: "Defense Counsel",
        role: "Defense · AI agent",
        side: "Defense",
        portrait: defensePortrait,
        initials: "D"
    },
    witness: {
        key: "witness",
        name: "Witness",
        role: "Witness · AI agent",
        side: "Witness Testimony",
        portrait: witnessPortrait,
        initials: "W"
    },
    evidence_analyst: {
        key: "evidence_analyst",
        name: "Evidence Analyst",
        role: "Court analyst · AI agent",
        side: "Evidence",
        portrait: analystPortrait,
        initials: "E"
    }
};

// Cast entry for a statement, using the witness name/role the backend
// reported (from the case record) when there is one.
export function castFor(speaker, details = {}) {
    const base = CAST[speaker];
    if (!base) return null;

    if (speaker === "witness" && details.witness_name) {
        return {
            ...base,
            name: details.witness_name,
            role: details.witness_role ? `Witness · ${details.witness_role}` : base.role
        };
    }

    return base;
}
