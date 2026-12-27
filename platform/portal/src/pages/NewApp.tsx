import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type App, type Principal } from "../api";
import PrincipalPicker from "../components/PrincipalPicker";
import RulesDialog from "../components/RulesDialog";
import { t } from "../strings";
import { useMe } from "../App";

/** S1: upload → fixed link. Title, viewer list and the three privacy fields are required (FR-03, FR-36). */
export default function NewApp() {
  const { me, refresh } = useMe();
  const nav = useNavigate();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [viewers, setViewers] = useState<Principal[]>([]);
  const [editors, setEditors] = useState<Principal[]>([]);
  const [coowners, setCoowners] = useState<Principal[]>([]);
  const [expires, setExpires] = useState("");
  const [classification, setClassification] = useState("");
  const [purpose, setPurpose] = useState("");
  const [personal, setPersonal] = useState<"" | "yes" | "no">("");
  const [scope, setScope] = useState<"shared" | "viewer">("shared");
  const [writeRule, setWriteRule] = useState<"all" | "editors">("all");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  if (!me.rules_acked) return <RulesDialog onDone={refresh} />;
  const ready = file && title.trim() && viewers.length && classification && purpose.trim() && personal;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!ready || !file) return;
    if (file.size > me.limits.upload_limit_mb * 1048576) { setErr(`The file is larger than ${me.limits.upload_limit_mb} MB.`); return; }
    setBusy(true); setErr("");
    const fd = new FormData();
    fd.append("file", file);
    fd.append("meta", JSON.stringify({ title, viewers, editors, coowners, expires_on: expires || null, classification,
      purpose, personal_data: personal === "yes", scope, write_rule: writeRule }));
    try {
      const app = await api<App>("/apps", { method: "POST", body: fd });
      nav(`/apps/${app.id}?new=1`);
    } catch (e) { setErr(String((e as Error).message)); setBusy(false); }
  }

  return (
    <form onSubmit={submit} data-testid="new-app">
      <h1>{t.nav.create}</h1>
      <div className="panel">
        <label className="field"><span>{t.form.file}</span>
          <input type="file" name="file" accept=".html,.htm,.zip" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <small className="muted">Up to {me.limits.upload_limit_mb} MB.</small></label>
        <label className="field"><span>{t.form.title}</span>
          <input type="text" name="title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} /></label>
        <PrincipalPicker testid="viewers" label={t.form.viewers} value={viewers} onChange={setViewers} />
        <label className="field"><span>{t.form.expiry}</span>
          <input type="date" name="expires" value={expires} onChange={(e) => setExpires(e.target.value)} style={{ maxWidth: "14rem" }} /></label>
      </div>
      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Privacy</h2>
        <div className="grid2">
          <label className="field"><span>{t.form.classification}</span>
            <select name="classification" value={classification} onChange={(e) => setClassification(e.target.value)}>
              <option value="">Choose…</option>
              {me.limits.classifications.map((c) => <option key={c}>{c}</option>)}
            </select></label>
          <div className="field"><span style={{ fontWeight: 600 }}>{t.form.personal}</span>
            <div className="row">
              <label><input type="radio" name="personal" value="yes" checked={personal === "yes"} onChange={() => setPersonal("yes")} /> {t.form.yes}</label>
              <label><input type="radio" name="personal" value="no" checked={personal === "no"} onChange={() => setPersonal("no")} /> {t.form.no}</label>
            </div>
            {personal === "yes" && <small className="muted">A data owner reviews the upload before it goes live.</small>}
          </div>
        </div>
        <label className="field"><span>{t.form.purpose}</span>
          <textarea name="purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} maxLength={1000}
            placeholder="What the app is used for, and why it needs this data" /></label>
      </div>
      <details className="panel">
        <summary><strong>Data and sharing options</strong> <span className="muted small">(optional)</span></summary>
        <div className="grid2" style={{ marginTop: "1rem" }}>
          <div className="field"><span style={{ fontWeight: 600 }}>{t.form.scope}</span>
            <label><input type="radio" name="scope" checked={scope === "shared"} onChange={() => setScope("shared")} /> {t.form.scopeShared}</label><br />
            <label><input type="radio" name="scope" checked={scope === "viewer"} onChange={() => setScope("viewer")} /> {t.form.scopeViewer}</label>
          </div>
          <div className="field"><span style={{ fontWeight: 600 }}>{t.form.writeRule}</span>
            <label><input type="radio" name="write" checked={writeRule === "all"} onChange={() => setWriteRule("all")} /> {t.form.writeAll}</label><br />
            <label><input type="radio" name="write" checked={writeRule === "editors"} onChange={() => setWriteRule("editors")} /> {t.form.writeEditors}</label>
          </div>
        </div>
        {writeRule === "editors" && <PrincipalPicker testid="editors" label={t.form.editors} value={editors} onChange={setEditors} />}
        <PrincipalPicker testid="coowners" label={t.form.coowners} value={coowners} onChange={setCoowners} />
      </details>
      {err && <p className="error" role="alert">{err}</p>}
      <button type="submit" disabled={!ready || busy}>{busy ? "Uploading…" : t.form.publish}</button>
      {!ready && <span className="muted small"> File, title, at least one viewer and the privacy fields are required.</span>}
    </form>
  );
}
