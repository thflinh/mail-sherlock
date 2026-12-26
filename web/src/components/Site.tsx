import "../pages/Site.css";
import Sherlock from "./Sherlock";

export const CONTACT = "ptlinhuni@gmail.com";

export const DOCUMENTS = [
  { path: "help", name: "How to use it", about: "What to ask, and what each part of the app does" },
  { path: "privacy", name: "Privacy", about: "What we store, who gets it, and when it's deleted" },
  { path: "security", name: "Security", about: "How your mail is protected, and how to report a problem" },
  { path: "terms", name: "Terms", about: "The rules for you and for us" },
  { path: "cookies", name: "Cookies", about: "What is saved in your browser" },
];

export function MailLink() {
  return <a href={`mailto:${CONTACT}`}>{CONTACT}</a>;
}

export function GoogleButton() {
  return (
    <a className="ls-google" href="/auth/login">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
        <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
        <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l3.66-2.84z" fill="#FBBC05" />
        <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
      </svg>
      Continue with Google
    </a>
  );
}

/** The brand loads the page anew, so people who are signed in come back to their mail. */
const Brand = () => (
  <a className="ls-brand" href="/" aria-label="Mail Sherlock">
    <Sherlock />
    <span>Mail <em>Sherlock</em></span>
  </a>
);

type Link = { href: string; name: string; current?: boolean };

export function SiteHeader({ links, action }: { links: Link[]; action: Link }) {
  return (
    <header className="ls-header">
      <Brand />
      <nav aria-label="Pages">
        {links.map((l) => <a key={l.href} href={l.href} aria-current={l.current ? "page" : undefined}>{l.name}</a>)}
      </nav>
      <a className="ls-header-action" href={action.href}>{action.name}</a>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="ls-footer">
      <div>
        <Brand />
        <p>Answers from your own Gmail, with the email behind them.</p>
      </div>
      <nav aria-label="Documents">
        {DOCUMENTS.map((d) => <a key={d.path} href={`#/${d.path}`}>{d.name}</a>)}
        <a href={`mailto:${CONTACT}`}>Contact</a>
      </nav>
      <small>CS4800 class project · Mail Sherlock</small>
    </footer>
  );
}
