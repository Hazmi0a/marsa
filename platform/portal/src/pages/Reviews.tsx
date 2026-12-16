import { useEffect, useState } from "react";
import { api, fmtDate, json, type Finding } from "../api";
import Findings from "../components/Findings";

type Item = { id: string; app_id: string; title: string; owner: string; number: number; classification: string; purpose: string;
  personal_data: boolean; uploaded_at: string; summary: { review_reasons?: string[] }; findings: Finding[] };

/** FR-09, FR-10: the data owner approves or rejects flagged uploads with a reason. */
export default function Reviews() {
  const [items, setItems] = useState<Item[] | null>(null);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const load = () => api<Item[]>("/reviews").then(setItems);
  useEffect(() => { load(); }, []);
  const decide = async (id: string, decision: "approve" | "reject") => {
    await api(`/reviews/${id}`, { method: "POST", ...json({ decision, reason: reasons[id] }) });
    setMsg(decision === "approve" ? "Approved; it will be live in a moment." : "Rejected; the owner has been told.");
    load();
  };
  return (
    <>
      <h1>Reviews</h1>
      {msg && <p className="notice">{msg}</p>}
      {!items ? <p className="muted">Loading…</p> : items.length === 0 ? <p className="muted">Nothing is waiting for a review.</p> :
        items.map((v) => (
          <div className="panel" key={v.id} data-testid="review">
            <div className="row spread"><h2 style={{ margin: 0 }}>{v.title} · v{v.number}</h2><span className="muted small">{v.owner} · {fmtDate(v.uploaded_at)}</span></div>
            <p className="small">{v.classification} · {v.personal_data ? "owner says it holds personal data" : "owner says no personal data"} · Purpose: {v.purpose}</p>
            {v.summary.review_reasons?.length ? <p className="small">Flagged because {v.summary.review_reasons.join(" and ")}.</p> : null}
            <Findings items={v.findings} />
            <label className="field" style={{ marginTop: "1rem" }}><span>Reason (shown to the owner and logged)</span>
              <input type="text" name="reason" value={reasons[v.id] || ""} onChange={(e) => setReasons({ ...reasons, [v.id]: e.target.value })} /></label>
            <div className="row">
              <button disabled={!reasons[v.id]} onClick={() => decide(v.id, "approve")}>Approve</button>
              <button className="danger" disabled={!reasons[v.id]} onClick={() => decide(v.id, "reject")}>Reject</button>
            </div>
          </div>
        ))}
    </>
  );
}
