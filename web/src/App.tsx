import { useEffect, useState } from "react";
import "./App.css";
import Landing from "./pages/Landing";
import Dashboard from "./pages/Dashboard";
import Privacy from "./pages/Privacy";
import Terms from "./pages/Terms";

const GA_ID = "G-997MB7GN9C";

function sendGtagPageView() {
  if (typeof window.gtag !== "function") return;
  const pagePath =
    window.location.pathname + window.location.search + window.location.hash;
  window.gtag("config", GA_ID, { page_path: pagePath });
}

export type Page = "landing" | "dashboard" | "privacy" | "terms";

function pageFromHash(hash: string): Page {
  if (hash === "#/dashboard") return "dashboard";
  if (hash === "#/privacy") return "privacy";
  if (hash === "#/terms") return "terms";
  return "landing";
}

export default function App() {
  const [page, setPage] = useState<Page>("landing");
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const hashPage = pageFromHash(window.location.hash);
        if (hashPage === "privacy" || hashPage === "terms") {
          if (!cancelled) setPage(hashPage);
          return;
        }
        const status = await fetch("/status", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
        // Without an answer from the server, stay where the address bar says.
        const shouldUseDashboard = status ? !!status.gmailAuthEmail : window.location.hash === "#/dashboard";
        if (!cancelled) {
          setPage(shouldUseDashboard ? "dashboard" : "landing");
          if (shouldUseDashboard) window.location.hash = "#/dashboard";
        }
      } finally {
        if (!cancelled) setReady(true);
      }
    }
    bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    function onHashChange() {
      setPage(pageFromHash(window.location.hash));
    }
    window.addEventListener("hashchange", onHashChange);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
    };
  }, []);

  useEffect(() => {
    if (!ready) return;
    sendGtagPageView();
  }, [ready, page]);

  if (!ready) return null;
  if (page === "dashboard") return <Dashboard />;
  if (page === "privacy") return <Privacy />;
  if (page === "terms") return <Terms />;
  return <Landing />;
}
