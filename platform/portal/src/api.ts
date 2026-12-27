import { auth } from "./auth";

export type Principal = { type: "user" | "group"; name: string; label?: string };
export type Version = {
  id: string; number: number; state: string; filename: string; size_bytes: number; uploaded_by: string;
  uploaded_at: string; published_at?: string | null; summary: { counts?: Record<string, number>; review_reasons?: string[]; outside_calls_failing?: number };
  decided_by?: string | null; decision_reason?: string | null; live?: boolean; findings?: Finding[];
};
export type Finding = { category: string; rule: string; file: string | null; line: number | null; detail: string; passes?: boolean };
export type App = {
  id: string; title: string; owner: string; link: string; status: string; status_reason: string | null;
  expires_at: string | null; expired: boolean; scope: "shared" | "viewer"; write_rule: "all" | "editors";
  classification: string; purpose: string; personal_data: boolean; created_at: string; updated_at: string;
  viewers: Principal[]; editors: Principal[]; coowners: Principal[]; can_manage: boolean;
  live_version?: Version | null; latest_version?: Version | null; open_requests?: number;
};
export type Me = {
  username: string; name: string; email: string; roles: string[]; groups: string[];
  is_admin: boolean; is_auditor: boolean; is_data_owner: boolean; is_power_user: boolean; can_publish: boolean;
  rules_acked: boolean; limits: { upload_limit_mb: number; classifications: string[] }; apps_origin: string;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function token(): Promise<string> {
  const u = await auth().getUser();
  if (!u || u.expired) {
    await auth().signinRedirect({ state: location.pathname + location.search });
    throw new ApiError(401, "Signing in");
  }
  return u.access_token;
}

export async function api<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${await token()}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const r = await fetch(`/api/v1${path}`, { ...init, headers });
  if (r.status === 401) {
    await auth().signinRedirect({ state: location.pathname + location.search });
    throw new ApiError(401, "Signing in");
  }
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* not JSON */ }
    throw new ApiError(r.status, msg);
  }
  const ct = r.headers.get("content-type") || "";
  return (ct.includes("application/json") ? r.json() : r.blob()) as Promise<T>;
}

export async function download(path: string, fallbackName: string): Promise<void> {
  const headers = new Headers({ Authorization: `Bearer ${await token()}` });
  const r = await fetch(`/api/v1${path}`, { headers });
  if (!r.ok) throw new ApiError(r.status, r.statusText);
  const cd = r.headers.get("content-disposition") || "";
  const name = /filename="([^"]+)"/.exec(cd)?.[1] || fallbackName;
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

export function fmtDate(s?: string | null): string {
  if (!s) return "—";
  return new Date(s).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}
export function fmtSize(n: number): string {
  return n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}
