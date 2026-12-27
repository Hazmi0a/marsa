import { useState } from "react";
import { api } from "../api";
import { t } from "../strings";

/** FR-26: the platform rules, confirmed once before the first upload. */
export default function RulesDialog({ onDone }: { onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="panel" data-testid="rules">
      <h2>{t.rules.title}</h2>
      <p className="muted">{t.rules.intro}</p>
      <ol>{t.rules.items.map((r) => <li key={r}>{r}</li>)}</ol>
      <button disabled={busy} onClick={async () => { setBusy(true); await api("/me/rules-ack", { method: "POST" }); onDone(); }}>
        {t.rules.accept}
      </button>
    </div>
  );
}
