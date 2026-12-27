import { useSyncExternalStore } from "react";

// Minimal hash-based routing so routes survive browser refresh and
// direct navigation without adding a routing library.
//   ""                 -> existing Start Trial screen
//   #/history?page=... -> Trial History
//   #/trials/:id       -> Trial Details

function subscribe(callback) {
    window.addEventListener("hashchange", callback);
    return () => window.removeEventListener("hashchange", callback);
}

function getSnapshot() {
    return window.location.hash;
}

export function parseHash(hash) {
    const raw = (hash || "").replace(/^#/, "");
    const [path, query = ""] = raw.split("?");

    return {
        path: path || "/",
        query: new URLSearchParams(query)
    };
}

export function useHashRoute() {
    const hash = useSyncExternalStore(subscribe, getSnapshot);
    return parseHash(hash);
}

export function navigate(path, params) {
    const query = params ? new URLSearchParams(params).toString() : "";
    window.location.hash = query ? `${path}?${query}` : path;
}
