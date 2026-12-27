import { getStatusMeta } from "../utils/trialStatus";

export default function TrialStatusBadge({ status }) {
    const meta = getStatusMeta(status);

    return (
        <span
            title={meta.description}
            style={{
                display: "inline-block",
                padding: "2px 10px",
                borderRadius: "999px",
                fontSize: "14px",
                fontWeight: 500,
                whiteSpace: "nowrap",
                color: meta.color,
                border: `1px solid ${meta.color}`,
                background: `${meta.color}1a`
            }}
        >
            {meta.label}
        </span>
    );
}
