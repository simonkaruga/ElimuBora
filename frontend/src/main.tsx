import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { reportError, session } from "./api";
import { captureSource } from "./attribution";
import { AuthProvider } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import "./styles.css";

if ("serviceWorker" in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register("/sw.js").catch(() => undefined);
}

window.addEventListener("error", (e) => e.error && reportError(e.error));
window.addEventListener("unhandledrejection", (e) => {
  if (!(e.reason instanceof TypeError && /fetch|network|load failed/i.test(e.reason.message))) reportError(e.reason); // a dropped connection is not a fault
});

// An Avinaya support view opens as /support#<token> from the partner portal: keep it in this tab only and take it
// out of the address bar and history at once.
if (location.pathname === "/support" && location.hash.length > 20) {
  session.startSupport(location.hash.slice(1));
  history.replaceState(null, "", "/");
}

captureSource();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  </React.StrictMode>
);
