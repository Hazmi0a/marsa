import { t } from "../strings";

const TONE: Record<string, string> = { published: "ok", approved: "ok", scanning: "", pending_review: "warn", rejected: "bad", invalid: "bad",
  active: "ok", takendown: "bad", deleted: "bad" };

export default function StateBadge({ state }: { state: string }) {
  return <span className={`badge ${TONE[state] ?? ""}`} data-state={state}>{t.states[state] || state}</span>;
}
