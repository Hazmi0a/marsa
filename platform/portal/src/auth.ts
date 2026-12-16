import { UserManager, WebStorageStateStore, type User } from "oidc-client-ts";

export type PortalConfig = { issuer: string; clientId: string; productName?: string };

let manager: UserManager | null = null;

export async function loadConfig(): Promise<PortalConfig> {
  const r = await fetch("/config.json", { cache: "no-store" });
  return r.json();
}

export function initAuth(cfg: PortalConfig): UserManager {
  manager = new UserManager({
    authority: cfg.issuer,
    client_id: cfg.clientId,
    redirect_uri: `${location.origin}/callback`,
    post_logout_redirect_uri: `${location.origin}/`,
    response_type: "code",
    scope: "openid profile email",
    automaticSilentRenew: true,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  return manager;
}

export function auth(): UserManager {
  if (!manager) throw new Error("auth not initialised");
  return manager;
}

export async function currentUser(): Promise<User | null> {
  const u = await auth().getUser();
  return u && !u.expired ? u : null;
}
