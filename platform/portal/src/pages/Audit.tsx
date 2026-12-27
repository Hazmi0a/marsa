import { useEffect, useState } from "react";
import { api, download, fmtDate } from "../api";

type Entry = { id: number; at: string; actor: string; action: string; result: string; app_id: string | null; version_id: string | null; detail: Record<string, unknown> };

/** FR-22: search and export the audit log. */
export default function Audit() {
  const [f, setF] = useState({ from: "", to: "", app: "", user: "", action: "" });
  const [rows, setRows] = useState<Entry[] | null>(null);
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  useEffect(() => { api<Entry[]>(`/audit?${q}`).then(setRows); }, [q]);
  const inp = (k: keyof typeof f, label: string, type = "text") => (
    <label className="field" style={{ marginBottom: 0 }}><span className="small">{label}</span>
      <input type={type} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>);
  return (
    <>
      <h1>Audit log</h1>
      <div className="panel">
        <div className="grid2">{inp("from", "From", "date")}{inp("to", "To", "date")}{inp("app", "App id")}{inp("user", "User")}{inp("action", "Action (e.g. app.*)")}</div>
        <button className="secondary" style={{ marginTop: "1rem" }} onClick={() => download(`/audit?${q}&format=csv&limit=50000`, "audit-log.csv")}>Export CSV</button>
      </div>
      <div className="panel">
        <table data-testid="audit"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Result</th><th>App</th><th>Detail</th></tr></thead>
          <tbody>{(rows || []).map((r) => (
            <tr key={r.id}><td className="small">{fmtDate(r.at)}</td><td>{r.actor}</td><td>{r.action}</td><td>{r.result}</td>
              <td className="small">{r.app_id}</td><td className="small muted">{JSON.stringify(r.detail)}</td></tr>))}</tbody></table>
      </div>
    </>
  );
}
