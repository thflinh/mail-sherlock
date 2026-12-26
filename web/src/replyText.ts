// Splits the text of a reply into what the page shows: a title, headings, paragraphs and list items.
// A mark like [^2] says that the words before it come from email 2. The page shows buttons instead of the marks.

export type Block = { kind: "heading" | "text" | "item"; number?: string; text: string; cites: number[] };

const LONGEST_TITLE = 110;
const NOT_THE_END = /(?:^|[\s(])(?:Dr|Mr|Mrs|Ms|Prof|St|vs|Inc|Jr|Sr|e\.g|i\.e|[ap]\.m|[A-Z])\.$/; // "Dr. Kim"
const ITEM = /^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/;

function withoutMarks(text: string): string {
  return text.replace(/(?: *\[\^\d+\])+ *(?=[.,;:!?)]|$)/g, "").replace(/\[\^\d+\]/g, "").trim();
}

function block(kind: Block["kind"], text: string, number?: string): Block {
  return { kind, number, text: withoutMarks(text), cites: [...text.matchAll(/\[\^(\d+)\]/g)].map((m) => Number(m[1])) };
}

/** Where the first sentence ends, or 0 if it's too long for a title. Null if more of the text has to come first. */
function titleEnd(text: string, complete: boolean): number | null {
  const fits = (end: number) => (withoutMarks(text.slice(0, end)).length <= LONGEST_TITLE ? end : 0);
  const line = text.indexOf("\n");
  for (const m of text.matchAll(/[.!?]["”)]*(?:\[\^\d+\])*(?=\s)/g)) {
    if (line >= 0 && m.index! > line) break;
    if (!NOT_THE_END.test(text.slice(0, m.index! + 1))) return fits(m.index! + m[0].length);
  }
  if (line >= 0) return fits(line);
  return complete ? fits(text.length) : fits(text.length) && null;
}

/** Null if the text is too short to tell its title yet. */
export function readReply(content: string, complete: boolean): { title: Block | null; blocks: Block[] } | null {
  const text = content.trim();
  const end = ITEM.test(text.split("\n")[0]) ? 0 : titleEnd(text, complete);
  if (end === null) return null;
  const title = block("heading", text.slice(0, end).replace(/^#+ +/, "").replace(/\*\*/g, ""));
  const blocks = text.slice(end).split("\n").filter((line) => line.trim()).map((line) => {
    const item = ITEM.exec(line);
    if (item) return block("item", item[2], item[1]);
    const heading = /^#+ +(.*)$/.exec(line) ?? /^\*\*([^*]+)\*\*:?$/.exec(line.trim());
    return heading ? block("heading", heading[1]) : block("text", line);
  });
  return { title: end ? { ...title, text: title.text.replace(/[.:]$/, "") } : null, blocks };
}
