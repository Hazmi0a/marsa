import { useEffect, useState } from "react";
import { api, type App } from "../api";
import { t } from "../strings";

export default function SharedApps() {
  const [apps, setApps] = useState<App[] | null>(null);
  useEffect(() => { api<App[]>("/apps?view=shared").then(setApps); }, []);
  return (
    <>
      <h1>{t.nav.shared}</h1>
      {!apps ? <p className="muted">{t.loading}</p> : apps.length === 0 ? <p className="muted">{t.empty.shared}</p> : (
        <div className="panel"><table>
          <thead><tr><th>App</th><th>Owner</th><th>Classification</th><th></th></tr></thead>
          <tbody>{apps.map((a) => (
            <tr key={a.id}><td>{a.title}</td><td>{a.owner}</td><td>{a.classification}</td>
              <td><a href={a.link} target="_blank" rel="noreferrer">Open</a></td></tr>
          ))}</tbody>
        </table></div>
      )}
    </>
  );
}
