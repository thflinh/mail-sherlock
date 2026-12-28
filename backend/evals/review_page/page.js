// The review page. All text of replies and emails is added as text and never as HTML, so nothing in an email can run or load.

const $ = (id) => document.getElementById(id);
let state = null; // the list of replies with the counts
let reply = null; // the one that is open
let found = []; // the emails of the last search
let saving = Promise.resolve();

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

async function api(path, method = "GET", body = undefined) {
  const response = await fetch(`/api/${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : `This didn't work (error ${response.status}).`);
  return answer;
}

/** One thing after the other, so that a quick second change can't overtake the first. Problems show at the top of the page. */
function run(work) {
  saving = saving.then(async () => {
    try {
      await work();
      $("problem").hidden = true;
    } catch (problem) {
      $("problem").textContent = problem instanceof TypeError ? "The review program doesn't answer. Is it still running?" : problem.message;
      $("problem").hidden = false;
    }
  });
  return saving;
}

function when(date) {
  const day = new Date(date);
  return Number.isNaN(day.getTime()) ? date || ""
    : day.toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The text of a reply, with its bold words, and a button for each [^2] that goes to email 2. */
function formatted(text) {
  return text.split(/(\[\^\d+\]|\*\*[^*]+\*\*)/).map((part) => {
    const mark = /^\[\^(\d+)\]$/.exec(part);
    if (mark) return el("button", { type: "button", className: "cite", textContent: `[${mark[1]}]`, title: `Go to email ${mark[1]}`, onclick: () => goToEmail(mark[1]) });
    return part.startsWith("**") && part.endsWith("**") && part.length > 4 ? el("strong", {}, part.slice(2, -2)) : part;
  });
}

function goToEmail(n) {
  const card = $(`email-${n}`);
  if (!card) return;
  card.open = true;
  card.scrollIntoView({ block: "nearest" });
  card.querySelector("summary").focus();
}

// ── The list and the counts ──────────────────────────────────

function many(count, one, more = `${one}s`) {
  return `${count} ${count === 1 ? one : more}`;
}

function showProgress() {
  const s = state;
  const parts = [`${s.marked} of ${many(s.replies.length, "reply", "replies")} marked, ${s.wrong} wrong.`];
  parts.push(s.kinds.length ? `${s.since_new_kind} marked since the last new kind of mistake.` : "No kinds of mistakes yet.");
  if (s.without_kind) parts.push(`${many(s.without_kind, "mistake has", "mistakes have")} no kind yet.`);
  if (s.finished) parts.push(`You can stop: the last ${s.enough} marked replies showed no new kind.`);
  $("progress").textContent = parts.join(" ");
}

function showList() {
  const filter = $("filter").value;
  const fits = { open: (r) => !r.mark, marked: (r) => r.mark && r.mark !== "skip", wrong: (r) => r.mark === "wrong", skip: (r) => r.mark === "skip" }[filter];
  const some = state.replies.filter(fits);
  $("replies").replaceChildren(...some.map((r) => {
    const button = el("button", { type: "button", onclick: () => run(() => open(r.id)) },
      el("span", {}, r.question),
      el("span", { className: "muted" }, when(r.at), r.prepared && " · prepared question",
        r.mark && r.mark !== "skip" && el("span", { className: r.mark }, r.mark === "wrong" ? `wrong · mistake ${r.number}` : "right")));
    button.setAttribute("aria-current", String(r.id === reply?.id));
    return el("li", {}, button);
  }));
  if (!some.length) $("replies").append(el("li", { className: "muted" }, "None."));
}

function showCounts() {
  showProgress();
  showList();
  if (!$("kinds").hidden) showKinds();
}

// ── One reply ────────────────────────────────────────────────

async function open(id) {
  reply = await api(`replies/${encodeURIComponent(id)}`);
  found = [];
  showList();
  showReply();
  showEmails();
  for (const part of [$("reply"), $("emails")]) part.scrollTop = 0;
}

/** The next one that isn't marked, the oldest first. */
async function next() {
  const at = state.replies.findIndex((r) => r.id === reply?.id);
  const after = [...state.replies.slice(at + 1), ...state.replies.slice(0, at + 1)].find((r) => !r.mark && r.id !== reply?.id);
  if (after) return open(after.id);
  reply = null;
  showList();
  $("reply").replaceChildren(el("p", {}, state.replies.length ? "No reply is left to mark." : "There is no reply to mark yet. Ask Sherlock something first."));
  $("emails").replaceChildren();
}

async function change(fields) {
  state = await api(`replies/${encodeURIComponent(reply.id)}`, "PATCH", fields);
  Object.assign(reply, fields);
  showCounts();
}

function mark(value) {
  if (!reply) return;
  const { id } = reply;
  run(async () => {
    if (reply?.id !== id) return; // a second click or key, after the page went on
    const first = !reply.mark || reply.mark === "skip";
    await saveReason();
    await change({ mark: value, ...(first && reply.reason ? { reason: reply.reason } : {}) });
    if (first && value !== "wrong") return next();
    await open(reply.id);
    if (value === "wrong") $("reason").focus();
  });
}

/** A note can be typed before the mark. Then it is saved with it. */
async function saveReason() {
  const typed = $("reason")?.value.trim() ?? "";
  if (typed === (reply.reason || "")) return;
  if (reply.mark && reply.mark !== "skip") await change({ reason: typed });
  else reply.reason = typed;
}

function markButton(value, text, key) {
  const button = el("button", { type: "button", onclick: () => mark(value) }, text, el("kbd", {}, key));
  button.setAttribute("aria-pressed", String(reply.mark === value));
  button.setAttribute("aria-keyshortcuts", key);
  return button;
}

function kindSelect(kind, onchange) {
  const select = el("select", { onchange: () => onchange(select.value || null) },
    el("option", { value: "" }, "no kind yet"), ...state.kinds.map((k) => el("option", { value: k.name }, k.name)));
  select.value = kind || "";
  return select;
}

function newKind(label, added) {
  const name = el("input", { type: "text", maxLength: 80, className: "grow" });
  name.setAttribute("aria-label", label);
  name.placeholder = label;
  const add = () => name.value.trim() && run(async () => {
    const kind = name.value.trim();
    state = await api("kinds", "POST", { name: kind });
    name.value = "";
    await added(kind);
  });
  name.onkeydown = (e) => { if (e.key === "Enter") add(); };
  return el("div", { className: "row" }, name, el("button", { type: "button", onclick: add }, "Add"));
}

function showReply() {
  const r = reply;
  const wrong = r.mark === "wrong";
  const isMarked = r.mark && r.mark !== "skip";
  const reason = el("input", { type: "text", id: "reason", maxLength: 2000, value: r.reason || "", onchange: () => run(saveReason) });
  reason.onkeydown = (e) => {
    if (e.key === "Enter" && isMarked) run(async () => { await saveReason(); await next(); });
  };
  const tick = el("input", { type: "checkbox", checked: Boolean(r.claude), onchange: () => run(() => change({ claude: tick.checked })) });

  $("reply").replaceChildren(...[
    r.before.length > 0 && el("section", {}, el("h2", {}, "Before this"),
      ...r.before.map((b) => el("div", { className: "said text muted" }, `${b.role === "user" ? "You" : "Sherlock"}: `, ...formatted(b.text)))),
    el("section", {}, el("h2", {}, `Question, ${when(r.at)}${r.prepared ? ", prepared" : ""}`), el("h3", { className: "text" }, r.question)),
    el("section", {}, el("h2", {}, "Reply"), el("div", { className: "text" }, ...formatted(r.reply))),
    el("section", {},
      el("div", { className: "marks" }, markButton("right", "Right", "R"), markButton("wrong", "Wrong", "W"),
        !isMarked && markButton("skip", "Skip", "S"), el("button", { type: "button", onclick: () => run(next) }, "Next", el("kbd", {}, "N"))),
      wrong && el("p", { className: "muted" }, `This is mistake ${r.number ?? state.replies.find((x) => x.id === r.id).number}.`),
      el("label", { className: "field" }, el("span", {}, wrong ? "What is wrong?" : "Note, if you want"), reason,
        el("span", { className: "muted" }, wrong
          ? "Claude can always read this, so write nothing private: “wrong day”, not which day. Enter goes on."
          : "For a reply that is right but too long or odd.")),
      wrong && el("label", { className: "field" }, tick, "Claude may read this reply and its emails"),
      wrong && el("div", { className: "field" }, el("span", {}, "Kind of mistake"),
        kindSelect(r.kind, (kind) => run(() => change({ kind }))),
        newKind("Or a new kind", async (kind) => { await change({ kind }); showReply(); })),
      r.question_id && el("p", { className: "muted" }, `Its made-up version is ${r.question_id}, so the copies of its emails are deleted.`)),
  ].filter(Boolean));
}

// ── The emails ───────────────────────────────────────────────

function emailCard(e, label, button) {
  const card = el("details", { className: "card" },
    el("summary", {}, el("strong", {}, e.from || "Unknown sender"), ` · ${when(e.date)}`, el("div", {}, e.subject || ""), el("div", { className: "muted" }, label)),
    ...(e.quotes || []).map((q) => el("p", { className: "said text" }, `“${q}”`)),
    e.text === null ? el("p", { className: "gone" }, "This email is no longer stored.") : el("div", { className: "text", tabIndex: 0 }, e.text),
    button);
  if (e.n) card.id = `email-${e.n}`;
  return card;
}

function setAdded(ids) {
  run(async () => {
    await change({ added: ids });
    reply.emails = (await api(`replies/${encodeURIComponent(reply.id)}`)).emails;
    showEmails();
  });
}

function showEmails() {
  const emails = reply.emails;
  const added = emails.filter((e) => e.added).map((e) => e.id);
  const cards = emails.map((e) => {
    const label = e.added ? "added by you" : e.n ? `cited as [${e.n}]` : reply.emails.some((x) => x.n) ? "found, but not cited" : "in the list";
    const card = emailCard(e, label, e.added && el("button", { type: "button", onclick: () => setAdded(added.filter((id) => id !== e.id)) }, "Remove"));
    card.open = emails.length <= 5 || Boolean(e.n);
    return card;
  });
  $("emails").replaceChildren(
    el("section", {}, el("h2", {}, emails.length ? many(emails.length, "email") : "This reply shows no emails"), ...cards),
    ...(reply.mark === "wrong" && !reply.question_id ? [searchBox(added)] : []));
}

function searchBox(added) {
  const words = el("input", { type: "search", id: "words", placeholder: "Sender, subject, or words in it" });
  words.setAttribute("aria-label", "Find an email that the reply should have used");
  const results = el("div");
  const show = () => results.replaceChildren(...found.map((e) => {
    const isThere = reply.emails.some((x) => x.id === e.id);
    return emailCard(e, isThere ? "already here" : "", !isThere && el("button", { type: "button", onclick: () => setAdded([...added, e.id]) }, "The reply should have used this"));
  }));
  words.onkeydown = (e) => {
    if (e.key === "Enter") run(async () => {
      found = (await api(`emails?words=${encodeURIComponent(words.value)}`)).emails;
      show();
      if (!found.length) results.replaceChildren(el("p", { className: "muted" }, "No email has all of these words."));
    });
  };
  show();
  return el("section", {}, el("h2", {}, "Is an email missing? Find it and add it"), words, results);
}

// ── Mistakes and their kinds ─────────────────────────────────

function showKinds() {
  const rename = (old, name) => run(async () => {
    state = await api("kinds", "PATCH", { old, name });
    if (reply?.kind === old) reply.kind = name;
    showCounts();
    if (reply) showReply();
  });
  const kinds = state.kinds.map((k) => {
    const name = el("input", { type: "text", value: k.name, maxLength: 80, className: "grow", onchange: () => name.value.trim() && rename(k.name, name.value.trim()) });
    name.setAttribute("aria-label", `Name of the kind ${k.name}`);
    const join = el("select", { onchange: () => join.value && rename(k.name, join.value) }, el("option", { value: "" }, "Join with…"),
      ...state.kinds.filter((x) => x.name !== k.name).map((x) => el("option", { value: x.name }, x.name)));
    join.setAttribute("aria-label", `Join ${k.name} with another kind`);
    return el("div", { className: "row" }, el("strong", {}, String(k.count)), name, state.kinds.length > 1 && join);
  });
  const wrong = state.replies.filter((r) => r.mark === "wrong").sort((a, b) => a.number - b.number).map((r) => {
    const select = kindSelect(r.kind, (kind) => run(async () => {
      state = await api(`replies/${encodeURIComponent(r.id)}`, "PATCH", { kind });
      if (reply?.id === r.id) reply.kind = kind;
      showCounts();
      if (reply?.id === r.id) showReply();
    }));
    select.setAttribute("aria-label", `Kind of mistake ${r.number}`);
    return el("div", { className: "row" }, el("strong", {}, String(r.number)),
      el("span", { className: "grow" }, r.reason || "no reason", el("span", { className: "muted" }, ` · ${r.question}`)), select);
  });
  $("kinds").replaceChildren(
    el("div", {}, el("h2", {}, "Kinds, and how many mistakes each has"), ...kinds, newKind("New kind", async () => { showCounts(); if (reply) showReply(); })),
    el("div", {}, el("h2", {}, "Mistakes"), ...(wrong.length ? wrong : [el("p", { className: "muted" }, "None yet.")])));
}

$("show-kinds").onclick = () => {
  $("kinds").hidden = !$("kinds").hidden;
  $("show-kinds").setAttribute("aria-expanded", String(!$("kinds").hidden));
  if (!$("kinds").hidden) showKinds();
};
$("filter").onchange = showList;

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") return document.activeElement?.blur();
  if (e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input:not([type=checkbox]), select, textarea")) return;
  const key = e.key.toLowerCase();
  if (key === "n") run(next);
  if (key === "s" && reply?.mark && reply.mark !== "skip") return; // a mark isn't lost by a wrong key
  const value = { r: "right", w: "wrong", s: "skip" }[key];
  if (!value) return;
  e.preventDefault(); // the letter would land in the reason, which gets the focus
  mark(value);
});

run(async () => {
  state = await api("replies");
  showCounts();
  await next();
});
