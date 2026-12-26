// The made-up mailbox on the landing page, with prepared replies. Days are counted from today, so it never looks old.
import type { EmailResult } from "./types";
import type { Message } from "./useChat";

function at(days: number, hour: number, minute: number): Date {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days, hour, minute);
}

/** "Tuesday, December 29", or "Tue, Dec 29". */
export function dayName(days: number, length: "long" | "short" = "long"): string {
  return at(days, 12, 0).toLocaleDateString("en-US", { weekday: length, month: length, day: "numeric" });
}

type DemoEmail = EmailResult & { text: string };

function email(id: string, from: string, subject: string, sent: Date, text: string, more: Partial<EmailResult> = {}): DemoEmail {
  return { id, from, subject, snippet: "", date: sent.toISOString(), text, ...more };
}

const NEW = { isUnread: true };
const NEW_WITH_FILE = { isUnread: true, hasAttachment: true };

export const DEMO_MAIL = {
  lease: email("lease", "Maya Lin <maya@brightrentals.example>", "Your lease is ready to sign", at(0, 6, 12),
    `Hi Nora,\n\nThe lease for 12 Elm Street is attached. Please sign it and send it back by ${dayName(3)}. After that, I have to offer the apartment to the next person on the list.\n\nBest,\nMaya`, NEW_WITH_FILE),
  flight: email("flight", "Kestrel Air <service@kestrelair.example>", "New departure time for your flight", at(0, 5, 5),
    `Dear Nora,\n\nYour flight on ${dayName(9)} now leaves at 2:20 PM instead of 1:05 PM. Your seat stays the same. You don't have to do anything.`, NEW),
  hike: email("hike", "Theo Park <theo@mail.example>", "Are you coming on the hike?", at(-1, 19, 40),
    `Hey Nora,\n\nWe're six people so far. Are you coming too? I'm booking the shuttle on ${dayName(2)}, so tell me before then.\n\nTheo`, NEW),
  bill: email("bill", "Riverside Electric <bills@riverside-electric.example>", "Your bill: $64.20", at(-1, 8, 30),
    `Hello Nora,\n\nYour new bill is $64.20. Please pay it by ${dayName(5)}. You can pay online or at the bank.`),
  bread: email("bread", "The Loaf Letter <hello@loafletter.example>", "Five breads for cold days", at(-1, 6, 0),
    "This week: a rye that needs no kneading, two quick loaves, and what to do with old crusts.", NEW),
  photos: email("photos", "Nadia Brooks <nadia@mail.example>", "Photos from the party", at(-2, 21, 15),
    "Here are the best ones! You're laughing in all of them.\n\nNadia", NEW_WITH_FILE),
  thanks: email("thanks", "Green Hands <team@greenhands.example>", "Thank you for helping on Sunday", at(-3, 16, 30),
    "Together we planted 40 trees. We're back in spring, and we'd love to see you again.", NEW),
  library: email("library", "City Library <notices@citylibrary.example>", "Two of your books are due soon", at(-3, 9, 0),
    `"The Night Train" and "Salt and Smoke" are due on ${dayName(6)}. You can renew them online once.`, NEW),
};

type Demo = { question: string; reply: Pick<Message, "content" | "mode" | "results" | "citations"> & { steps: NonNullable<Message["steps"]> } };

const { lease, flight, hike, bill, bread, photos, thanks, library } = DEMO_MAIL;
const cite = (...emails: DemoEmail[]) => emails.map((e, i) => ({ n: i + 1, id: e.id, quote: "" }));
const searching = (words: string) => ({ text: `Searching for “${words}”`, done: `Searched for “${words}”` });
const reading = (count: number) => ({ text: `Reading ${count} email${count > 1 ? "s" : ""}`, done: `Read ${count} email${count > 1 ? "s" : ""}` });
const LOOKING = { text: "Looking through your mail", done: "Looked through your mail" };

export const DEMOS: Demo[] = [
  {
    question: "Did Maya send the lease?",
    reply: {
      mode: "answer", results: [lease], citations: cite(lease), steps: [searching("lease"), reading(1)],
      content: `Yes, Maya sent the lease this morning.[^1]\n\nIt needs your signature by **${dayName(3)}**. After that, the apartment goes to the next person on the list.[^1]`,
    },
  },
  {
    question: "What do I have to do this week?",
    reply: {
      mode: "answer", results: [lease, bill, hike], citations: cite(lease, hike, bill), steps: [{ text: "Checking your tasks", done: "Checked your tasks" }, reading(3)],
      content: `You have three things to do.\n\n1. Tell Theo before ${dayName(2, "short")} if you're coming on the hike[^2]\n2. Sign the lease and send it to Maya by ${dayName(3, "short")}[^1]\n3. Pay the electricity bill of $64.20 by ${dayName(5, "short")}[^3]`,
    },
  },
  {
    question: "Which emails haven't I read yet?",
    reply: {
      mode: "find", results: [lease, flight, hike, bread, photos, thanks, library], steps: [LOOKING],
      content: "You have 7 unread emails.",
    },
  },
  {
    question: "What did I miss yesterday?",
    reply: {
      mode: "answer", results: [hike, bill, bread], citations: cite(hike, bill, bread), steps: [LOOKING, reading(3)],
      content: `Three emails came yesterday, and one needs an answer.\n\n**Needs an answer**\n- Theo wants to know if you're coming on the hike[^1]\n\n**Good to know**\n- Your electricity bill is $64.20, due by ${dayName(5, "short")}[^2]\n- The Loaf Letter has five bread recipes[^3]`,
    },
  },
];
