import { useEffect, useMemo, useState } from "react";
import { api } from "../api";

type Template = { id: string; title: string; output: string; summary: string; version: string; prompt: string };

/** FR-24: starter prompts that follow the platform rules ("shape, not data"). Fill the blanks, preview, copy. */
export default function Gallery() {
  const [items, setItems] = useState<Template[]>([]);
  const [sel, setSel] = useState<Template | null>(null);
  useEffect(() => { api<Template[]>("/gallery").then((x) => { setItems(x); setSel(x[0] || null); }); }, []);
  return (
    <>
      <h1>Prompt gallery</h1>
      <p className="muted">Give your AI tool the shape of your data (column names), never the data itself. Load the real file on the platform.</p>
      <div className="row" style={{ alignItems: "stretch" }}>
        {items.map((t) => (
          <button key={t.id} className={sel?.id === t.id ? "" : "secondary"} onClick={() => setSel(t)} style={{ textAlign: "left", maxWidth: "16rem" }}>
            <strong>{t.id} · {t.title}</strong><br /><span className="small">{t.summary}</span>
          </button>))}
      </div>
      {sel && <Filler key={sel.id} t={sel} />}
    </>
  );
}

function Filler({ t }: { t: Template }) {
  const blanks = useMemo(() => Array.from(new Set(Array.from(t.prompt.matchAll(/\[\[([^\]]+)\]\]/g), (m) => m[1]))), [t]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [copied, setCopied] = useState(false);
  const text = t.prompt.replace(/\[\[([^\]]+)\]\]/g, (_, k: string) => vals[k] || `[${k}]`);
  const copy = () => {
    const done = () => { setCopied(true); setTimeout(() => setCopied(false), 1500); };
    navigator.clipboard.writeText(text).then(done).catch(() => {
      const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); done();
    });
  };
  return (
    <div className="grid2" style={{ marginTop: "1rem" }}>
      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Fill in</h2>
        {blanks.map((b) => (
          <label className="field" key={b}><span className="small">{b}</span>
            <textarea rows={2} value={vals[b] || ""} onChange={(e) => setVals({ ...vals, [b]: e.target.value })} /></label>))}
      </div>
      <div className="panel">
        <div className="row spread"><h2 style={{ margin: 0 }}>Preview</h2><button onClick={copy}>{copied ? "Copied" : "Copy prompt"}</button></div>
        <pre className="prompt" data-testid="prompt">{text}</pre>
        <p className="muted small">Template {t.id}, version {t.version}. Output: {t.output}.</p>
      </div>
    </div>
  );
}
