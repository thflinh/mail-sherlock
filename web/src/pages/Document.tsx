import type { ReactNode } from "react";
import Postmark from "../components/Postmark";
import { DOCUMENTS, SiteFooter, SiteHeader } from "../components/Site";

export type Section = { id: string; title: string; body: ReactNode };

/** A table whose rows start with a heading. On a phone, each row becomes a block, with the names of its columns. */
export function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <table>
      <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i}>{row.map((cell, j) => (j ? <td key={j} data-name={head[j]}>{cell}</td> : <th key={j} scope="row">{cell}</th>))}</tr>
        ))}
      </tbody>
    </table>
  );
}

/** The layout of every document. `path` is its place in the address: "privacy" is at "#/privacy". */
export default function Document({ path, title, date, short, sections }: {
  path: string;
  title: string;
  date?: string; // since when it applies, like "December 26, 2026"
  short: ReactNode[];
  sections: Section[];
}) {
  const [month, day, year] = date?.split(/,? /) ?? [];
  return (
    <div className="ls">
      <SiteHeader links={DOCUMENTS.map((d) => ({ href: `#/${d.path}`, name: d.name, current: d.path === path }))} action={{ href: "/", name: "Open the app" }} />
      <main className="ls-doc" id={`/${path}`}>
        <div className="ls-doc-head">
          <h1>{title}</h1>
          {date && <Postmark lines={[month.slice(0, 3), day, year]} />}
          {date && <p>In effect since {date}</p>}
        </div>
        <nav aria-label="On this page">
          <ol>{sections.map((s) => <li key={s.id}><a href={`#/${path}/${s.id}`}>{s.title}</a></li>)}</ol>
        </nav>
        <article>
          <div className="ls-doc-short">
            <h2>In short</h2>
            <ul>{short.map((line, i) => <li key={i}>{line}</li>)}</ul>
          </div>
          {sections.map((s) => (
            <section key={s.id} id={`/${path}/${s.id}`}>
              <h2>{s.title}</h2>
              {s.body}
            </section>
          ))}
        </article>
      </main>
      <SiteFooter />
    </div>
  );
}
