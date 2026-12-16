import type { Finding } from "../api";

const LABELS: Record<string, string> = {
  personal_data: "Personal data", outside_call: "Outside calls", unsafe_code: "Code the sandbox blocks",
  storage: "Storage not redirected", link: "Links", not_scanned: "Not scanned", invalid: "Not accepted",
};

/** Scan findings grouped by category. Values are masked by the scan. */
export default function Findings({ items }: { items: Finding[] }) {
  if (!items.length) return <p className="notice">No findings.</p>;
  const groups = items.reduce<Record<string, Finding[]>>((acc, f) => ((acc[f.category] ||= []).push(f), acc), {});
  return (
    <div data-testid="findings">
      {Object.entries(groups).map(([cat, fs]) => (
        <div key={cat}>
          <h3 className="small" style={{ margin: ".75rem 0 .25rem" }}>{LABELS[cat] || cat} ({fs.length})</h3>
          <table><tbody>
            {fs.map((f, i) => (
              <tr key={i}>
                <td style={{ width: "1.5rem" }}>{f.passes === true ? "✓" : f.category === "not_scanned" ? "·" : "!"}</td>
                <td>{f.detail}</td>
                <td className="muted small" style={{ whiteSpace: "nowrap" }}>{f.file}{f.line ? `:${f.line}` : ""}</td>
              </tr>
            ))}
          </tbody></table>
        </div>
      ))}
    </div>
  );
}
