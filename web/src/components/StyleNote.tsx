import { useEffect, useRef, useState } from "react";
import { learnStyleNote, saveStyleNote, type LearnProblem } from "../api/style";

const MOST = 1000; // characters, as on the server
const RETRY = "Please try again.";
const PROBLEMS: Record<LearnProblem, string> = {
  few: "There are too few emails to learn from. Sherlock needs at least 5 that you wrote yourself in the last 12 months. You can also write the note yourself.",
  reconnect: "Sherlock can't open your Gmail anymore. Sign out and in again, and then try it again.",
  gmail: `Gmail didn't answer. ${RETRY}`,
  claude: `Claude didn't answer. ${RETRY}`,
  limit: "You have used all of today's 100 questions that take several look-ups. Try it again tomorrow, or write the note yourself.",
};

/** How the user writes, for drafts. Only "Save" changes something: until then, what is in the box is only here. */
export default function StyleNote({ saved, reload, scrollHere }: { saved: string; reload: () => Promise<unknown>; scrollHere: boolean }) {
  const [changed, setChanged] = useState<string | null>(null); // null: the box shows the saved note
  const [busy, setBusy] = useState<"" | "learning" | "saving">("");
  const [problem, setProblem] = useState("");
  const section = useRef<HTMLElement>(null);

  useEffect(() => {
    if (scrollHere) section.current?.scrollIntoView();
  }, []);

  const text = changed ?? saved;
  const length = [...text.trim()].length; // counts an emoji once, like the server
  const unsaved = text.trim() !== saved;

  async function learn() {
    setBusy("learning");
    setProblem("");
    const learned = await learnStyleNote().catch(() => null);
    if (learned?.note) setChanged(learned.note);
    else setProblem(learned?.problem ? PROBLEMS[learned.problem] : `Something went wrong. ${RETRY}`);
    setBusy("");
  }

  async function save(note: string) {
    setBusy("saving");
    setProblem("");
    try {
      await saveStyleNote(note);
      await reload();
      setChanged(null);
    } catch {
      setProblem(`Couldn't save that. ${RETRY}`);
    }
    setBusy("");
  }

  function remove() {
    if (window.confirm("Delete your style note?\n\nNew drafts will sound as they did without it.")) save("");
  }

  return (
    <section ref={section} aria-busy={!!busy}>
      <h3 id="writing-style">Your writing style</h3>
      <p>Drafts can sound like you. Let Sherlock learn how you write, or say it yourself. Every new draft follows this note.</p>
      <p>
        To learn it, Sherlock reads up to 60 of the newest emails you sent in the last 12 months. Up to 30 of them go to Anthropic's Claude, with their
        recipients and without the text you quoted. Learning doesn't save them, and nothing changes until you save the note.
      </p>
      <button type="button" disabled={!!busy} onClick={learn}>{busy === "learning" ? "Learning…" : "Learn from my sent emails"}</button>
      <textarea aria-labelledby="writing-style" rows={6} value={text} readOnly={!!busy} onChange={(e) => setChanged(e.target.value)}
        placeholder={'For example: Starts with "Hey" and the first name. Two or three short sentences. Signs with "A."'} />
      <div className="db-style-state">
        <span role="status">
          {busy === "learning" ? "Reading your sent emails. This can take a minute…" : length > MOST ? `Too long by ${length - MOST}` : unsaved ? "Not saved yet" : saved ? "Saved" : ""}
        </span>
        <span>{length} of {MOST}</span>
      </div>
      {problem && <div className="db-event-error" role="alert">{problem}</div>}
      <div className="db-style-buttons">
        <button type="button" className="main" disabled={!!busy || !unsaved || length > MOST} onClick={() => save(text.trim())}>Save</button>
        {unsaved && <button type="button" disabled={!!busy} onClick={() => { setChanged(null); setProblem(""); }}>Cancel</button>}
        {saved && !unsaved && <button type="button" disabled={!!busy} onClick={remove}>Delete note</button>}
      </div>
    </section>
  );
}
