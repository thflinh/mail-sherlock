import { useEffect, useRef, useState } from "react";
import "./App.css";
import Landing from "./pages/Landing";
import Dashboard from "./pages/Dashboard";
import Cookies from "./pages/Cookies";
import Help from "./pages/Help";
import Privacy from "./pages/Privacy";
import Security from "./pages/Security";
import Terms from "./pages/Terms";

const GA_ID = "G-997MB7GN9C";

function sendGtagPageView() {
  if (typeof window.gtag !== "function") return;
  const pagePath =
    window.location.pathname + window.location.search + window.location.hash;
  window.gtag("config", GA_ID, { page_path: pagePath });
}

const PAGES = { landing: Landing, dashboard: Dashboard, help: Help, privacy: Privacy, terms: Terms, security: Security, cookies: Cookies };

export type Page = keyof typeof PAGES;

/** "#/privacy" and "#/privacy/deleting" are both the privacy page. The second one is the ID of a part of it. */
function pageFromHash(hash: string): Page {
  const name = hash.split("/")[1];
  return name in PAGES ? (name as Page) : "landing";
}

export default function App() {
  const [page, setPage] = useState<Page>("landing");
  const [ready, setReady] = useState(false);
  const landingScroll = useRef(0);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const hashPage = pageFromHash(window.location.hash);
        if (hashPage !== "landing" && hashPage !== "dashboard") {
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
      setPage((old) => {
        const next = pageFromHash(window.location.hash);
        if (old === "landing" && next !== old) landingScroll.current = window.scrollY;
        return next;
      });
    }
    window.addEventListener("hashchange", onHashChange);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
    };
  }, []);

  // The browser can only scroll to a place on the page that is already open. "Back" returns to where the landing page was.
  useEffect(() => {
    if (!ready) return;
    const place = document.getElementById(window.location.hash.slice(1));
    if (place) place.scrollIntoView({ behavior: "instant" });
    else window.scrollTo({ top: page === "landing" ? landingScroll.current : 0, behavior: "instant" });
  }, [ready, page]);

  useEffect(() => {
    if (!ready) return;
    sendGtagPageView();
  }, [ready, page]);

  if (!ready) return null;
  const Shown = PAGES[page];
  return <Shown />;
}
