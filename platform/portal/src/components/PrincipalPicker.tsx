import { useEffect, useState } from "react";
import { api, type Principal } from "../api";

/** People or directory groups for viewer, editor and co-owner lists (FR-03, FR-05, FR-12). */
export default function PrincipalPicker({ value, onChange, label, testid }: {
  value: Principal[]; onChange: (v: Principal[]) => void; label: string; testid: string;
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Principal[]>([]);
  const [type, setType] = useState<"user" | "group">("user");
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const h = setTimeout(() => api<Principal[]>(`/directory?q=${encodeURIComponent(q.trim())}`).then(setHits).catch(() => setHits([])), 250);
    return () => clearTimeout(h);
  }, [q]);
  const add = (p: Principal) => {
    if (!p.name.trim() || value.some((v) => v.type === p.type && v.name === p.name)) return;
    onChange([...value, { type: p.type, name: p.name.trim() }]);
    setQ(""); setHits([]);
  };
  return (
    <div className="field" data-testid={testid}>
      <span style={{ fontWeight: 600 }}>{label}</span>
      <div className="chips">
        {value.map((p) => (
          <span className="chip" key={p.type + p.name}>
            {p.type === "group" ? "👥" : "👤"} {p.name}
            <button type="button" aria-label={`Remove ${p.name}`} onClick={() => onChange(value.filter((v) => v !== p))}>×</button>
          </span>
        ))}
      </div>
      <div className="row">
        <select value={type} onChange={(e) => setType(e.target.value as "user" | "group")} style={{ width: "8rem" }} aria-label="Type">
          <option value="user">Person</option><option value="group">Group</option>
        </select>
        <input type="search" value={q} placeholder="Name, username or group" onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add({ type, name: q }); } }} style={{ flex: 1 }} />
        <button type="button" className="secondary" onClick={() => add({ type, name: q })}>Add</button>
      </div>
      {hits.length > 0 && (
        <div className="chips">
          {hits.map((h) => (
            <button type="button" className="secondary small" key={h.type + h.name} onClick={() => add(h)}>
              {h.type === "group" ? "👥" : "👤"} {h.label || h.name}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
