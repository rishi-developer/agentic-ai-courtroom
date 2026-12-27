import { useEffect, useState } from "react";
import TrialStatusBadge from "../components/TrialStatusBadge";
import { navigate } from "../hooks/useHashRoute";
import {
    STATUS_FILTER_OPTIONS,
    TRIAL_STATUSES,
    formatDateTime,
    isTrialActive
} from "../utils/trialStatus";

const API_URL = "http://localhost:8000";

const PAGE_SIZE_OPTIONS = [5, 10, 20, 50];
const DEFAULT_LIMIT = 10;
const SEARCH_DEBOUNCE_MS = 400;

const cellStyle = {
    padding: "10px 12px",
    borderBottom: "1px solid var(--border)",
    verticalAlign: "top"
};

const headerCellStyle = {
    ...cellStyle,
    color: "var(--text-h)",
    fontWeight: 600,
    whiteSpace: "nowrap"
};

// Read and sanitise the history criteria from the URL hash query.
function readCriteria(query) {
    const page = Number.parseInt(query.get("page"), 10);
    const limit = Number.parseInt(query.get("limit"), 10);
    const status = query.get("status") || "";

    return {
        page: page > 0 ? page : 1,
        limit: PAGE_SIZE_OPTIONS.includes(limit) ? limit : DEFAULT_LIMIT,
        status: TRIAL_STATUSES[status] ? status : "",
        search: (query.get("search") || "").trim()
    };
}

function buildParams({ page, limit, status, search }) {
    const params = { page: String(page), limit: String(limit) };

    if (status) params.status = status;
    if (search) params.search = search;

    return params;
}

export default function TrialHistory({ query }) {
    const criteria = readCriteria(query);
    const { page, limit, status, search } = criteria;

    const [reloadCount, setReloadCount] = useState(0);
    const [result, setResult] = useState(null);

    // Local search input, kept in step with the URL (e.g. browser back).
    const [searchInput, setSearchInput] = useState(search);
    const [syncedSearch, setSyncedSearch] = useState(search);

    if (search !== syncedSearch) {
        setSyncedSearch(search);
        setSearchInput(search);
    }

    const params = buildParams(criteria);
    const requestKey = `${new URLSearchParams(params)}#${reloadCount}`;

    const updateCriteria = (changes) => {
        navigate("/history", buildParams({ ...criteria, ...changes }));
    };

    // Debounced search: push to the URL and reset to the first page.
    useEffect(() => {
        const trimmed = searchInput.trim();

        if (trimmed === search) return;

        const timeoutId = setTimeout(() => {
            navigate(
                "/history",
                buildParams({ page: 1, limit, status, search: trimmed })
            );
        }, SEARCH_DEBOUNCE_MS);

        return () => clearTimeout(timeoutId);
    }, [searchInput, search, limit, status]);

    // Fetch one page of trial history from the backend.
    useEffect(() => {
        const controller = new AbortController();
        const queryString = requestKey.split("#")[0];

        const fetchHistory = async () => {
            try {
                const response = await fetch(
                    `${API_URL}/api/trials/?${queryString}`,
                    { signal: controller.signal }
                );

                const data = await response.json().catch(() => ({}));

                if (!response.ok) {
                    throw new Error(
                        typeof data.detail === "string"
                            ? data.detail
                            : "Failed to load trial history"
                    );
                }

                setResult({ key: requestKey, data, error: "" });
            } catch (err) {
                if (err.name === "AbortError") return;

                setResult({
                    key: requestKey,
                    data: null,
                    error: err.message || "Failed to load trial history"
                });
            }
        };

        fetchHistory();

        return () => controller.abort();
    }, [requestKey]);

    const loading = !result || result.key !== requestKey;
    const data = loading ? null : result.data;
    const error = loading ? "" : result.error;

    const trials = data?.trials || [];
    const total = data?.total ?? 0;
    const totalPages = data?.total_pages ?? 0;
    const firstItem = total === 0 ? 0 : (page - 1) * limit + 1;
    const lastItem = Math.min(page * limit, total);
    const hasFilters = Boolean(status || search);

    // Passed to the details page so "Back" restores these filters.
    const fromQuery = new URLSearchParams(params).toString();

    return (
        <div style={{ textAlign: "left" }}>
            <h2>Trial History</h2>

            <div
                style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "12px",
                    alignItems: "center",
                    margin: "16px 0"
                }}
            >
                <input
                    type="search"
                    placeholder="Search by case name"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    aria-label="Search trials by case name"
                    style={{ flex: "1 1 220px", minWidth: 0 }}
                />

                <label>
                    Status:{" "}
                    <select
                        value={status}
                        onChange={(e) =>
                            updateCriteria({ status: e.target.value, page: 1 })
                        }
                    >
                        <option value="">All statuses</option>
                        {STATUS_FILTER_OPTIONS.map((option) => (
                            <option key={option.value} value={option.value}>
                                {option.label}
                            </option>
                        ))}
                    </select>
                </label>

                <label>
                    Per page:{" "}
                    <select
                        value={limit}
                        onChange={(e) =>
                            updateCriteria({
                                limit: Number(e.target.value),
                                page: 1
                            })
                        }
                    >
                        {PAGE_SIZE_OPTIONS.map((size) => (
                            <option key={size} value={size}>
                                {size}
                            </option>
                        ))}
                    </select>
                </label>

                {hasFilters && (
                    <button
                        onClick={() => {
                            setSearchInput("");
                            updateCriteria({ status: "", search: "", page: 1 });
                        }}
                    >
                        Clear filters
                    </button>
                )}
            </div>

            {loading && <p>Loading trial history...</p>}

            {!loading && error && (
                <div>
                    <p style={{ color: "red" }}>{error}</p>
                    <button onClick={() => setReloadCount((c) => c + 1)}>
                        Retry
                    </button>
                </div>
            )}

            {!loading && !error && trials.length === 0 && (
                <div>
                    <p>
                        {page > 1 && total > 0
                            ? "There are no trials on this page."
                            : hasFilters
                                ? "No trials match the current search or filter."
                                : "No trials have been created yet."}
                    </p>

                    {page > 1 && total > 0 && (
                        <button onClick={() => updateCriteria({ page: 1 })}>
                            Go to first page
                        </button>
                    )}
                </div>
            )}

            {!loading && !error && trials.length > 0 && (
                <>
                    <p style={{ marginBottom: "8px" }}>
                        Showing {firstItem}–{lastItem} of {total} trial
                        {total === 1 ? "" : "s"}
                    </p>

                    <div style={{ overflowX: "auto" }}>
                        <table
                            style={{
                                width: "100%",
                                borderCollapse: "collapse",
                                fontSize: "16px"
                            }}
                        >
                            <thead>
                                <tr>
                                    <th style={headerCellStyle}>Trial ID</th>
                                    <th style={headerCellStyle}>Case</th>
                                    <th style={headerCellStyle}>Status</th>
                                    <th style={headerCellStyle}>Created</th>
                                    <th style={headerCellStyle}>Completed</th>
                                    <th style={headerCellStyle}>Verdict</th>
                                    <th style={headerCellStyle}>Actions</th>
                                </tr>
                            </thead>

                            <tbody>
                                {trials.map((trial) => (
                                    <tr key={trial.id}>
                                        <td style={cellStyle}>#{trial.id}</td>
                                        <td style={cellStyle}>
                                            <div style={{ color: "var(--text-h)" }}>
                                                {trial.case_name}
                                            </div>
                                            <small>Case ID: {trial.case_id}</small>
                                        </td>
                                        <td style={cellStyle}>
                                            <TrialStatusBadge status={trial.status} />
                                        </td>
                                        <td style={cellStyle}>
                                            {formatDateTime(trial.created_at)}
                                        </td>
                                        <td style={cellStyle}>
                                            {formatDateTime(trial.completed_at)}
                                        </td>
                                        <td style={cellStyle}>
                                            {trial.verdict
                                                ? trial.verdict.replace(/_/g, " ").toUpperCase()
                                                : isTrialActive(trial.status)
                                                    ? "Pending"
                                                    : "Not available"}
                                        </td>
                                        <td style={cellStyle}>
                                            <a
                                                href={`#/trials/${trial.id}?${new URLSearchParams({ from: fromQuery })}`}
                                                style={{ whiteSpace: "nowrap" }}
                                            >
                                                View Details
                                            </a>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </>
            )}

            {!loading && !error && totalPages > 0 && (
                <div
                    style={{
                        display: "flex",
                        flexWrap: "wrap",
                        gap: "12px",
                        alignItems: "center",
                        marginTop: "16px"
                    }}
                >
                    <button
                        onClick={() => updateCriteria({ page: page - 1 })}
                        disabled={page <= 1}
                    >
                        Previous
                    </button>

                    <span>
                        Page {page} of {totalPages}
                    </span>

                    <button
                        onClick={() => updateCriteria({ page: page + 1 })}
                        disabled={page >= totalPages}
                    >
                        Next
                    </button>
                </div>
            )}
        </div>
    );
}
