import "./Landing.css";
import type { ReactNode } from "react";
import Demo from "../components/Demo";
import { CalendarPicture, ChatPicture, ReadingPicture, stampFor, SyncPicture, TasksPicture, WaitingPicture } from "../components/Pictures";
import Postmark from "../components/Postmark";
import { Envelope } from "../components/Reply";
import Sherlock from "../components/Sherlock";
import { DOCUMENTS, GoogleButton, SiteFooter, SiteHeader } from "../components/Site";
import { useSeen } from "../useSeen";

/** One stop on the route: its postmark is stamped when the envelope gets there. */
function Stop({ id, stamp, title, children, picture }: { id: string; stamp: string[]; title: string; children: ReactNode; picture: ReactNode }) {
  const [ref, seen] = useSeen<HTMLElement>("-45% 0px");
  return (
    <section className={`ls-stop${seen ? " in" : ""}`} id={`/home/${id}`} ref={ref}>
      <div className="ls-stop-text"><h2>{title}</h2>{children}</div>
      <div className="ls-stop-mark"><Postmark lines={stamp} /><i className="db-waves" /></div>
      <div className="ls-stop-picture">{picture}</div>
    </section>
  );
}

const MAIL_FACTS = [
  ["Reads", "Your last 7 days of Gmail. Signing in only lets Sherlock read. If you want its drafts in your Gmail, or its events in your Google Calendar, you allow that separately."],
  ["Keeps", "A copy of those emails, without the attached files. Each one is deleted 8 days after it was sent or received. If you let Sherlock follow your job applications, short facts about them stay longer."],
  ["Sends to Claude", "Your question with the parts of your mail that it needs, and the first lines of some new emails, to label them. Claude is the AI by Anthropic that writes the answers. Anthropic may not train its models on your mail."],
  ["Never", "Sherlock never sends, changes, or deletes your mail. We don't sell your data, and we don't use your mail for ads."],
  ["Deletes", "One button in the settings removes everything we store about you and ends Sherlock's access to your Google account."],
];

const QUESTIONS = [
  ["Can an answer be wrong?", "Yes. Sherlock uses AI, and AI makes mistakes. That's why an answer comes with a button that opens its email. Check it there before you rely on a date or an amount."],
  ["Why only the last 7 days?", "So that we store as little of your mail as possible. Older emails stay in Gmail, where you can search for them as always."],
  ["Does it read attachments?", "No. Sherlock knows the names of attached files, but not what is in them."],
  ["Can an email give Sherlock orders?", "Some emails hide instructions for AI. Sherlock is told to treat your mail as something to read, never as orders. And it has no way to send, change, or delete an email."],
  ["Does it work with Outlook or other mail?", "No, only with Gmail for now."],
  ["What does it cost?", "Nothing at the moment."],
];

export default function Landing() {
  const [stepsRef, stepsSeen] = useSeen<HTMLElement>();
  const [lastRef, lastSeen] = useSeen<HTMLElement>("-35% 0px");
  return (
    <div className="ls">
      <SiteHeader
        links={[
          { href: "#/home/try", name: "Try it" },
          { href: "#/home/tasks", name: "What it does" },
          { href: "#/home/mail", name: "Your mail" },
          { href: "#/home/questions", name: "Questions" },
        ]}
        action={{ href: "/auth/login", name: "Sign in" }}
      />
      <main>
        <section className="ls-hero">
          <div>
            <h1>Your inbox has the answer. <em>Sherlock</em> finds it.</h1>
            <p>Ask about your Gmail in plain words. Sherlock looks through your last 7 days of mail, answers in a few sentences, and opens the email behind the answer.</p>
            <div className="ls-hero-actions">
              <GoogleButton />
              <a className="ls-link" href="#/home/try">Try it without signing in</a>
            </div>
            <small>Signing in only lets Sherlock read. It never sends, changes, or deletes your mail.</small>
          </div>
          <div className="ls-stamp" aria-hidden="true">
            <div><div>
              <span>Mail Sherlock</span>
              <Sherlock busy />
              <p><b>7</b> days of mail</p>
            </div></div>
            <Postmark lines={stampFor(0)} />
            <i className="db-waves" />
          </div>
        </section>

        <section className="ls-try" id="/home/try">
          <h2>Ask someone else's mail first</h2>
          <p>Nora's mailbox is made up and the replies are prepared, but this is how the app looks and works. Pick a question, then open the emails.</p>
          <Demo />
        </section>

        <div className="ls-route">
          <div className="ls-trail" aria-hidden="true" />
          <div className="ls-traveller" aria-hidden="true"><Envelope /></div>
          <Stop id="tasks" stamp={stampFor(0)} title="What you have to do, and why" picture={<TasksPicture />}>
            <p>Sherlock lists the tasks and appointments in your mail, with the day, the reason, and the sentence it comes from. Tick a task off, remove it, or open its email.</p>
            <p>Task finding is off until you turn it on.</p>
          </Stop>
          <Stop id="waiting" stamp={["sent", "3+", "days"]} title="Who still owes you an answer" picture={<WaitingPicture />}>
            <p>You asked, and nobody replied. After 3 days your question is on this list, with the longest wait first, so you know who needs a reminder. The list is part of task finding.</p>
          </Stop>
          <Stop id="calendar" stamp={stampFor(6, "next")} title="From an email to your calendar" picture={<CalendarPicture />}>
            <p>One click puts an appointment in Mail Sherlock's calendar. If you connect Google Calendar, the same click adds it there too, and Sherlock tells you if something else is at that time.</p>
          </Stop>
          <Stop id="reading" stamp={[stampFor(0)[0], "6:12", "AM"]} title="Read and ask side by side" picture={<ReadingPicture />}>
            <p>The email opens next to the chat. Get a summary of it, see what you have to do, pull out the dates, or ask your own question about it.</p>
          </Stop>
          <Stop id="sync" stamp={["every", "10", "min"]} title="It keeps up with your Gmail" picture={<SyncPicture />}>
            <p>While you're signed in, Sherlock checks Gmail every 10 minutes. New mail comes in, and what you read or delete in Gmail changes here too.</p>
          </Stop>
          <Stop id="chat" stamp={["keeps", "14", "days"]} title="One chat on all your devices" picture={<ChatPicture />}>
            <p>Ask on your laptop, and read the answer again on your phone. Every day starts with a new line in the same chat, and each message is deleted after 14 days.</p>
          </Stop>
        </div>

        <section className={`ls-start${stepsSeen ? " in" : ""}`} ref={stepsRef}>
          <h2>Three steps to your first answer</h2>
          <ol>
            <li><h3>Sign in with Google</h3><p>You allow Sherlock to read your Gmail. We never see your password.</p></li>
            <li><h3>Your mail comes in</h3><p>The newest emails come first, about 80 a minute. You don't have to wait until all of them are here.</p></li>
            <li><h3>Ask</h3><p>Start with “What do I have to do this week?” or “Which emails haven't I read yet?”</p></li>
          </ol>
        </section>

        <section className="ls-facts" id="/home/mail">
          <div>
            <h2>What happens to your mail</h2>
            <p>To answer questions about your mail, Sherlock has to read it. This is what that means.</p>
            <dl>{MAIL_FACTS.map(([what, fact]) => <div key={what}><dt>{what}</dt><dd>{fact}</dd></div>)}</dl>
            <ul>
              {DOCUMENTS.map((d) => (
                <li key={d.path}><a href={`#/${d.path}`}><Envelope /><span><strong>{d.name}</strong>{d.about}</span></a></li>
              ))}
            </ul>
          </div>
        </section>

        <section className="ls-questions" id="/home/questions">
          <h2>Good questions</h2>
          <div>{QUESTIONS.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
        </section>

        <section className={`ls-last${lastSeen ? " in" : ""}`} ref={lastRef}>
          <div className="ls-last-flap" />
          <div className="ls-last-letter">
            <h2>Dear reader,</h2>
            <p>The answer is already in your inbox. You only have to ask.</p>
            <GoogleButton />
            <Sherlock />
          </div>
          <div className="ls-last-front" />
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}
