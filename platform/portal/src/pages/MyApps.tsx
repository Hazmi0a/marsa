import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate, type App } from "../api";
import StateBadge from "../components/StateBadge";
import { t } from "../strings";
import { useMe } from "../App";

type Note = { id: number; app_id: string | null; message: string; created_at: string; read_at: string | null };

export default function MyApps() {
  const { me } = useMe();
  const [apps, setApps] = useState<App[] | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  useEffect(() => {
    api<App[]>("/apps?view=mine").then(setApps);
    api<Note[]>("/notifications").then(setNotes);
  }, []);
  const unread = notes.filter((n) => !n.read_at);
  return (
    <>
      <div className="row spread">
        <h1>{t.nav.mine}</h1>
        {me.can_publish && <Link className="button" to="/new">{t.nav.create}</Link>}
      </div>
      {unread.length > 0 && (
        <div className="panel" data-testid="notifications">
          <div className="row spread"><strong>Notifications</strong>
            <button className="secondary small" onClick={() => api("/notifications/read", { method: "POST" }).then(() => setNotes(notes.map((n) => ({ ...n, read_at: "now" }))))}>Mark all read</button>
          </div>
          <ul>{unread.slice(0, 10).map((n) => <li key={n.id}>{n.app_id ? <Link to={`/apps/${n.app_id}`}>{n.message}</Link> : n.message} <span className="muted small">{fmtDate(n.created_at)}</span></li>)}</ul>
        </div>
      )}
      {!apps ? <p className="muted">{t.loading}</p> : apps.length === 0 ? <p className="muted">{t.empty.mine}</p> : (
        <div className="panel">
          <table data-testid="my-apps">
            <thead><tr><th>App</th><th>Live version</th><th>Latest upload</th><th>Viewers</th><th>Expiry</th><th></th></tr></thead>
            <tbody>
              {apps.map((a) => (
                <tr key={a.id}>
                  <td><Link to={`/apps/${a.id}`}>{a.title}</Link>{a.status !== "active" && <> <StateBadge state={a.status} /></>}
                    {a.open_requests ? <> <span className="badge warn">{a.open_requests} access request(s)</span></> : null}</td>
                  <td>{a.live_version ? `v${a.live_version.number}` : <span className="muted">none yet</span>}</td>
                  <td>{a.latest_version && <>v{a.latest_version.number} <StateBadge state={a.latest_version.state} /></>}</td>
                  <td>{a.viewers.length}</td>
                  <td>{a.expires_at ? (a.expired ? <span className="badge bad">expired</span> : fmtDate(a.expires_at)) : <span className="muted">none</span>}</td>
                  <td><a href={a.link} target="_blank" rel="noreferrer">Open</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
