import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { initAuth, loadConfig } from "./auth";
import App from "./App";
import "./styles.css";

(async () => {
  const cfg = await loadConfig();
  const mgr = initAuth(cfg);
  if (location.pathname === "/callback") {
    const u = await mgr.signinRedirectCallback();
    history.replaceState(null, "", typeof u.state === "string" && u.state.startsWith("/") ? u.state : "/");
  } else if (!(await mgr.getUser()) || (await mgr.getUser())?.expired) {
    await mgr.signinRedirect({ state: location.pathname + location.search });
    return;
  }
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <BrowserRouter>
        <App productName={cfg.productName || "Marsa"} />
      </BrowserRouter>
    </StrictMode>,
  );
})();
