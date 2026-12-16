import { createContext, useContext, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, type Me } from "./api";
import { auth } from "./auth";
import { t } from "./strings";
import MyApps from "./pages/MyApps";
import SharedApps from "./pages/SharedApps";
import NewApp from "./pages/NewApp";
import AppDetail from "./pages/AppDetail";
import Reviews from "./pages/Reviews";
import Admin from "./pages/Admin";
import Audit from "./pages/Audit";
import Gallery from "./pages/Gallery";

const MeContext = createContext<{ me: Me; refresh: () => void } | null>(null);
export const useMe = () => useContext(MeContext)!;

export default function App({ productName }: { productName: string }) {
  const [me, setMe] = useState<Me | null>(null);
  const [err, setErr] = useState("");
  const [unread, setUnread] = useState(0);
  const refresh = () => api<Me>("/me").then(setMe).catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    refresh();
    api<{ read_at: string | null }[]>("/notifications").then((n) => setUnread(n.filter((x) => !x.read_at).length)).catch(() => {});
  }, []);
  if (err) return <main><p className="error">{err}</p></main>;
  if (!me) return <main><p className="muted">{t.loading}</p></main>;
  return (
    <MeContext.Provider value={{ me, refresh }}>
      <header className="top">
        <span className="brand">{productName}</span>
        <nav>
          <NavLink to="/apps">{t.nav.mine}</NavLink>
          <NavLink to="/shared">{t.nav.shared}</NavLink>
          {me.can_publish && <NavLink to="/new">{t.nav.create}</NavLink>}
          <NavLink to="/gallery">{t.nav.gallery}</NavLink>
          {(me.is_data_owner || me.is_admin) && <NavLink to="/reviews">{t.nav.reviews}</NavLink>}
          {me.is_admin && <NavLink to="/admin">{t.nav.admin}</NavLink>}
          {(me.is_admin || me.is_auditor) && <NavLink to="/audit">{t.nav.audit}</NavLink>}
        </nav>
        {unread > 0 && <NavLink to="/apps" className="badge warn" title="Notifications">{unread} new</NavLink>}
        <span className="muted small" data-testid="whoami">{me.name}</span>
        <button className="secondary" onClick={() => auth().signoutRedirect()}>{t.signOut}</button>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/apps" replace />} />
          <Route path="/apps" element={<MyApps />} />
          <Route path="/apps/:id" element={<AppDetail />} />
          <Route path="/shared" element={<SharedApps />} />
          <Route path="/new" element={<NewApp />} />
          <Route path="/gallery" element={<Gallery />} />
          <Route path="/reviews" element={<Reviews />} />
          <Route path="/admin" element={<Admin />} />
          <Route path="/audit" element={<Audit />} />
          <Route path="*" element={<Navigate to="/apps" replace />} />
        </Routes>
      </main>
    </MeContext.Provider>
  );
}
