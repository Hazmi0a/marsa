import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, download, fmtDate, json } from "../api";

type Settings = Record<string, unknown> & { allowlist: string[]; review_categories: string[] };
type Row = { id: string; title: string; owner: string; status: string; expires_at: string | null; classification: string; personal_data: boolean; viewers: string };
const CATS = ["personal_data", "unsafe_code", "outside_call", "storage", "link"];

export default function Admin() {
  const [tab, setTab] = useState<"register" | "settings" | "dsr">("register");
  return (
    <>
      <h1>Admin</h1>
      <div className="tabs">
        {(["register", "settings", "dsr"] as const).map((k) => <button key={k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>
          {{ register: "App register", settings: "Settings", dsr: "Data-subject requests" }[k]}</button>)}
      </div>
      {tab === "register" && <Register />}
      {tab === "settings" && <SettingsForm />}
      {tab === "dsr" && <Dsr />}
    </>
  );
}

/** FR-23 register; FR-38 no-expiry filter, export and review record. */
function Register() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [noExpiry, setNoExpiry] = useState(false);
  const [status, setStatus] = useState("");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState("");
  const q = `?no_expiry=${noExpiry}${status ? `&status=${status}` : ""}`;
  useEffect(() => { api<Row[]>(`/admin/register${q}`).then(setRows); }, [q]);
  return (
    <div className="panel">
      <div className="row">
        <select value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: "12rem" }}>
          <option value="">All statuses</option><option value="active">Active</option><option value="takendown">Taken down</option><option value="deleted">Deleted</option>
        </select>
        <label><input type="checkbox" checked={noExpiry} onChange={(e) => setNoExpiry(e.target.checked)} /> No expiry date only</label>
        <button className="secondary" onClick={() => download(`/admin/register${q}&format=csv`, "app-register.csv")}>Export CSV</button>
      </div>
      {noExpiry && <div className="row" style={{ marginTop: ".75rem" }}>
        <input type="text" placeholder="Review note (e.g. sent to owners for confirmation)" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1 }} />
        <button disabled={!note} onClick={() => api<{ apps: number }>("/admin/register/review", { method: "POST", ...json({ reason: note }) }).then((r) => setMsg(`Review recorded for ${r.apps} apps.`))}>Record review</button>
      </div>}
      {msg && <p className="notice">{msg}</p>}
      <table data-testid="register" style={{ marginTop: "1rem" }}>
        <thead><tr><th>App</th><th>Owner</th><th>Status</th><th>Classification</th><th>Expiry</th><th>Viewers</th></tr></thead>
        <tbody>{(rows || []).map((r) => (
          <tr key={r.id}><td>{r.status === "deleted" ? r.title : <Link to={`/apps/${r.id}`}>{r.title}</Link>}</td><td>{r.owner}</td><td>{r.status}</td>
            <td>{r.classification}{r.personal_data ? " · personal data" : ""}</td><td>{r.expires_at ? fmtDate(r.expires_at) : "none"}</td>
            <td className="small">{r.viewers}</td></tr>))}</tbody>
      </table>
    </div>
  );
}

function SettingsForm() {
  const [s, setS] = useState<Settings | null>(null);
  const [allow, setAllow] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { api<Settings>("/admin/settings").then((x) => { setS(x); setAllow(x.allowlist.join("\n")); }); }, []);
  if (!s) return <p className="muted">Loading…</p>;
  const num = (k: string, label: string) => (
    <label className="field"><span>{label}</span><input type="number" min={1} value={String(s[k])} onChange={(e) => setS({ ...s, [k]: Number(e.target.value) })} /></label>);
  const save = async () => {
    setErr(""); setMsg("");
    const { notice_version, ...rest } = s;
    void notice_version;
    try {
      const out = await api<Settings>("/admin/settings", { method: "PUT", ...json({ ...rest, allowlist: allow.split(/\s+/).filter(Boolean) }) });
      setS(out); setMsg("Settings saved. Allowlist changes apply at the next app open.");
    } catch (e) { setErr(String((e as Error).message)); }
  };
  return (
    <div className="panel" data-testid="settings">
      <label className="field"><span>Outside hosts apps may call (one per line, e.g. https://fonts.googleapis.com)</span>
        <textarea name="allowlist" value={allow} onChange={(e) => setAllow(e.target.value)} rows={5} /></label>
      <div className="grid2">
        {num("upload_limit_mb", "Upload limit (MB)")}
        {num("store_quota_mb", "App data quota per app (MB)")}
        {num("ticket_idle_minutes", "App session idle limit (minutes)")}
        {num("ticket_max_hours", "App session maximum (hours)")}
      </div>
      <div className="field"><span style={{ fontWeight: 600 }}>Scan findings that send an upload to the data owner</span>
        <div className="row">{CATS.map((c) => (
          <label key={c}><input type="checkbox" checked={s.review_categories.includes(c)} onChange={(e) =>
            setS({ ...s, review_categories: e.target.checked ? [...s.review_categories, c] : s.review_categories.filter((x) => x !== c) })} /> {c.replace("_", " ")}</label>))}
        </div></div>
      <label className="field"><span>Privacy notice (English)</span><textarea value={String(s.notice_en)} onChange={(e) => setS({ ...s, notice_en: e.target.value })} /></label>
      <label className="field"><span>Privacy notice (Arabic)</span><textarea dir="rtl" value={String(s.notice_ar)} onChange={(e) => setS({ ...s, notice_ar: e.target.value })} /></label>
      <p className="muted small">Changing the notice text shows it again to every viewer (version {String(s.notice_version)}).</p>
      <div className="grid2">
        {num("retention_audit_days", "Keep audit log (days, 0 = forever)")}
        {num("retention_versions_days", "Keep old versions (days, 0 = forever)")}
      </div>
      {err && <p className="error">{err}</p>}{msg && <p className="notice">{msg}</p>}
      <button onClick={save}>Save settings</button>
    </div>
  );
}

/** FR-39: manual data-subject request procedure. */
function Dsr() {
  const [person, setPerson] = useState("");
  const [res, setRes] = useState<Record<string, unknown> | null>(null);
  const [msg, setMsg] = useState("");
  return (
    <div className="panel">
      <div className="row"><input type="text" placeholder="Username" value={person} onChange={(e) => setPerson(e.target.value)} style={{ maxWidth: "20rem" }} />
        <button disabled={!person} onClick={() => api<Record<string, unknown>>(`/admin/dsr?person=${encodeURIComponent(person)}`).then(setRes)}>Search</button>
        <button className="secondary" disabled={!person} onClick={() => download(`/audit?user=${encodeURIComponent(person)}&format=csv&limit=50000`, "audit.csv")}>Export their audit entries</button>
      </div>
      {res && <><pre className="prompt">{JSON.stringify(res, null, 2)}</pre>
        <button className="danger" onClick={() => { if (confirm(`Delete ${person}'s private app data and remove them from viewer lists?`))
          api<Record<string, number>>("/admin/dsr/delete", { method: "POST", ...json({ person }) }).then((r) => setMsg(`Deleted: ${JSON.stringify(r)}`)); }}>Delete their data</button></>}
      {msg && <p className="notice">{msg}</p>}
    </div>
  );
}
