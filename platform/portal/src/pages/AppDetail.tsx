import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, download, fmtDate, fmtSize, json, type App, type Principal, type Version } from "../api";
import Findings from "../components/Findings";
import PrincipalPicker from "../components/PrincipalPicker";
import StateBadge from "../components/StateBadge";
import { useMe } from "../App";

type Req = { username: string; requested_at: string; state: string };
const BUSY = ["scanning", "approved"];

export default function AppDetail() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const { me } = useMe();
  const nav = useNavigate();
  const [app, setApp] = useState<App | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [tab, setTab] = useState<"versions" | "access" | "details" | "data">("versions");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState(params.get("new") ? "Uploaded. Your link is ready and will open once the version is published." : "");

  const load = useCallback(async () => {
    try {
      const a = await api<App>(`/apps/${id}`);
      setApp(a);
      if (a.can_manage || me.is_admin) setVersions(await api<Version[]>(`/apps/${id}/versions`));
    } catch (e) { setErr(String((e as Error).message)); }
  }, [id, me.is_admin]);
  useEffect(() => { load(); }, [load]);
  // Follow the scan and publish of the newest version.
  useEffect(() => {
    if (!app?.latest_version || !BUSY.includes(app.latest_version.state)) return;
    const h = setTimeout(load, 1000);
    return () => clearTimeout(h);
  }, [app, load]);

  if (err) return <p className="error">{err}</p>;
  if (!app) return <p className="muted">Loading…</p>;
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setErr(""); setMsg("");
    try { await fn(); setMsg(ok); await load(); } catch (e) { setErr(String((e as Error).message)); }
  };

  return (
    <div data-testid="app-detail" data-app-id={app.id}>
      <div className="row spread">
        <h1>{app.title} {app.status !== "active" && <StateBadge state={app.status} />}</h1>
        <a className="button" href={app.link} target="_blank" rel="noreferrer">Open app</a>
      </div>
      <div className="panel">
        <div className="row"><span className="muted">Link</span>
          <span className="link" data-testid="app-link">{app.link}</span>
          <button className="secondary small" onClick={() => navigator.clipboard.writeText(app.link).then(() => setMsg("Link copied"))}>Copy</button>
        </div>
        <p className="small muted" style={{ marginBottom: 0 }}>
          Live: {app.live_version ? <strong data-testid="live-version">v{app.live_version.number}</strong> : <span data-testid="live-version">none yet</span>}
          {" · "}Latest upload: {app.latest_version && <>v{app.latest_version.number} <StateBadge state={app.latest_version.state} /></>}
          {" · "}Owner: {app.owner} · {app.classification}{app.personal_data ? " · holds personal data" : ""}
          {app.expires_at && <> · {app.expired ? <span className="badge bad">expired {fmtDate(app.expires_at)}</span> : <>expires {fmtDate(app.expires_at)}</>}</>}
          {app.status_reason && <> · {app.status_reason}</>}
        </p>
      </div>
      {msg && <p className="notice" role="status">{msg}</p>}
      {err && <p className="error" role="alert">{err}</p>}
      {app.can_manage && (
        <>
          <div className="tabs">
            {(["versions", "access", "details", "data"] as const).map((k) => (
              <button key={k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>
                {{ versions: "Versions", access: `Access${app.open_requests ? ` (${app.open_requests})` : ""}`, details: "Details", data: "Data" }[k]}
              </button>
            ))}
          </div>
          {tab === "versions" && <Versions app={app} versions={versions} act={act} />}
          {tab === "access" && <Access app={app} act={act} />}
          {tab === "details" && <Details app={app} act={act} onDeleted={() => nav("/apps")} />}
          {tab === "data" && <Data app={app} act={act} />}
        </>
      )}
      {!app.can_manage && me.is_admin && <AdminActions app={app} act={act} />}
    </div>
  );
}

type Act = (fn: () => Promise<unknown>, ok: string) => Promise<void>;

function Versions({ app, versions, act }: { app: App; versions: Version[]; act: Act }) {
  const [file, setFile] = useState<File | null>(null);
  const [open, setOpen] = useState<string | null>(versions[0]?.id ?? null);
  const [detail, setDetail] = useState<Version | null>(null);
  useEffect(() => { if (!open && versions[0]) setOpen(versions[0].id); }, [versions, open]);
  useEffect(() => { if (open) api<Version>(`/apps/${app.id}/versions/${open}`).then(setDetail); }, [open, app.id, versions]);
  return (
    <>
      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Upload a new version</h2>
        <p className="muted small">Same link. The current version stays live until the new one is published.</p>
        <div className="row">
          <input type="file" name="reupload" accept=".html,.htm,.zip" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <button disabled={!file} onClick={() => act(async () => {
            const fd = new FormData(); fd.append("file", file!);
            await api(`/apps/${app.id}/versions`, { method: "POST", body: fd });
          }, "New version uploaded; scanning now.")}>Upload</button>
        </div>
      </div>
      <div className="panel">
        <table data-testid="versions">
          <thead><tr><th>Version</th><th>State</th><th>Uploaded</th><th>Size</th><th>Findings</th><th></th></tr></thead>
          <tbody>
            {versions.map((v) => (
              <tr key={v.id} data-version={v.number}>
                <td>v{v.number} {v.live && <span className="badge ok">live</span>}</td>
                <td><StateBadge state={v.state} />{v.decision_reason && <div className="small muted">{v.decided_by}: {v.decision_reason}</div>}</td>
                <td>{v.uploaded_by}<div className="small muted">{fmtDate(v.uploaded_at)}</div></td>
                <td>{fmtSize(v.size_bytes)}</td>
                <td><button className="secondary small" onClick={() => setOpen(v.id)}>
                  {Object.values(v.summary?.counts || {}).reduce((a, b) => a + b, 0)} findings</button></td>
                <td>{v.state === "published" && !v.live &&
                  <button className="secondary small" onClick={() => act(() => api(`/apps/${app.id}/versions/${v.id}/rollback`, { method: "POST" }),
                    `v${v.number} is live again.`)}>Make live</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {detail && (
        <div className="panel">
          <h2 style={{ marginTop: 0 }}>Scan findings, v{detail.number}</h2>
          {detail.summary?.review_reasons?.length ? <p className="small">Sent to the data owner because {detail.summary.review_reasons.join(" and ")}.</p> : null}
          <Findings items={detail.findings || []} />
        </div>
      )}
    </>
  );
}

function Access({ app, act }: { app: App; act: Act }) {
  const [viewers, setViewers] = useState<Principal[]>(app.viewers);
  const [editors, setEditors] = useState<Principal[]>(app.editors);
  const [coowners, setCoowners] = useState<Principal[]>(app.coowners);
  const [writeRule, setWriteRule] = useState(app.write_rule);
  const [reqs, setReqs] = useState<Req[]>([]);
  useEffect(() => { api<Req[]>(`/apps/${app.id}/access-requests`).then(setReqs); }, [app]);
  const open = reqs.filter((r) => r.state === "open");
  return (
    <>
      {open.length > 0 && (
        <div className="panel" data-testid="access-requests">
          <h2 style={{ marginTop: 0 }}>Access requests</h2>
          <table><tbody>{open.map((r) => (
            <tr key={r.username}><td>{r.username}</td><td className="muted small">{fmtDate(r.requested_at)}</td>
              <td className="row">
                <button onClick={() => act(() => api(`/apps/${app.id}/access-requests/${r.username}`, { method: "POST", ...json({ decision: "grant" }) }), `${r.username} can now open the app.`)}>Grant</button>
                <button className="secondary" onClick={() => act(() => api(`/apps/${app.id}/access-requests/${r.username}`, { method: "POST", ...json({ decision: "refuse" }) }), "Request refused.")}>Refuse</button>
              </td></tr>
          ))}</tbody></table>
        </div>
      )}
      <div className="panel">
        <PrincipalPicker testid="viewers" label="Viewers" value={viewers} onChange={setViewers} />
        <div className="field"><span style={{ fontWeight: 600 }}>Who can change shared data</span>
          <label><input type="radio" checked={writeRule === "all"} onChange={() => setWriteRule("all")} /> All viewers</label>{" "}
          <label><input type="radio" checked={writeRule === "editors"} onChange={() => setWriteRule("editors")} /> Only named editors</label>
        </div>
        {writeRule === "editors" && <PrincipalPicker testid="editors" label="Editors" value={editors} onChange={setEditors} />}
        <PrincipalPicker testid="coowners" label="Co-owners" value={coowners} onChange={setCoowners} />
        <p className="muted small">Changes apply on the next open; no re-upload needed.</p>
        <button disabled={!viewers.length} onClick={() => act(() => api(`/apps/${app.id}`, { method: "PATCH", ...json({ viewers, editors, coowners, write_rule: writeRule }) }), "Access saved.")}>Save access</button>
      </div>
    </>
  );
}

function Details({ app, act, onDeleted }: { app: App; act: Act; onDeleted: () => void }) {
  const { me } = useMe();
  const [title, setTitle] = useState(app.title);
  const [purpose, setPurpose] = useState(app.purpose);
  const [classification, setClassification] = useState(app.classification);
  const [personal, setPersonal] = useState(app.personal_data);
  const [expires, setExpires] = useState(app.expires_at ? app.expires_at.slice(0, 10) : "");
  return (
    <>
      <div className="panel">
        <label className="field"><span>Title</span><input type="text" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <div className="grid2">
          <label className="field"><span>Data classification</span>
            <select value={classification} onChange={(e) => setClassification(e.target.value)}>
              {me.limits.classifications.map((c) => <option key={c}>{c}</option>)}</select></label>
          <label className="field"><span>Holds personal data</span>
            <select value={personal ? "yes" : "no"} onChange={(e) => setPersonal(e.target.value === "yes")}><option value="yes">Yes</option><option value="no">No</option></select></label>
        </div>
        <label className="field"><span>Processing purpose</span><textarea value={purpose} onChange={(e) => setPurpose(e.target.value)} /></label>
        <label className="field"><span>Expiry date</span>
          <div className="row"><input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} style={{ maxWidth: "14rem" }} />
            {expires && <button className="secondary small" onClick={() => setExpires("")}>No expiry</button>}</div></label>
        <button onClick={() => act(() => api(`/apps/${app.id}`, { method: "PATCH", ...json({ title, purpose, classification, personal_data: personal,
          ...(expires ? { expires_on: expires } : { clear_expiry: true }) }) }), "Details saved.")}>Save details</button>
      </div>
      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Delete app</h2>
        <p className="muted small">Deletes every version and all app data. The link stops working. This cannot be undone.</p>
        <button className="danger" onClick={() => { if (confirm(`Delete "${app.title}" and all its data?`)) act(async () => { await api(`/apps/${app.id}`, { method: "DELETE" }); onDeleted(); }, "Deleted."); }}>Delete app</button>
      </div>
    </>
  );
}

function Data({ app, act }: { app: App; act: Act }) {
  const [file, setFile] = useState<File | null>(null);
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>App data</h2>
      <p className="muted small">{app.scope === "shared" ? "Shared by all viewers." : "Private per viewer: export gives one file per viewer."}</p>
      <button className="secondary" onClick={() => download(`/apps/${app.id}/data/export`, `${app.id}-data.json`)}>Export JSON</button>
      {app.scope === "shared" && (
        <div className="row" style={{ marginTop: "1rem" }}>
          <input type="file" accept=".json" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <button disabled={!file} onClick={() => act(async () => api(`/apps/${app.id}/data/import`, { method: "POST", body: await file!.text() }), "Data imported.")}>Seed from JSON</button>
        </div>
      )}
    </div>
  );
}

function AdminActions({ app, act }: { app: App; act: Act }) {
  const [reason, setReason] = useState("");
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Platform admin</h2>
      <label className="field"><span>Reason</span><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      {app.status === "active"
        ? <button className="danger" disabled={!reason} onClick={() => act(() => api(`/apps/${app.id}/takedown`, { method: "POST", ...json({ reason }) }), "Taken down.")}>Take down</button>
        : <button disabled={!reason} onClick={() => act(() => api(`/apps/${app.id}/restore`, { method: "POST", ...json({ reason }) }), "Restored.")}>Restore</button>}
    </div>
  );
}
