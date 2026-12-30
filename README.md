<div align="center">

<img src="web/src/assets/sherlock.svg" width="96" alt="">

# Mail Sherlock

**Ask your Gmail a question in plain words, and get an answer that opens the email behind it.**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache_2.0-9b72cf)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11+-3d2a5c)
![Node 20+](https://img.shields.io/badge/node-20+-3d2a5c)

<a href=".github/media/demo.mp4"><img src=".github/media/demo.webp" width="860" alt="Demo: the daily message, questions about bills and unread emails, the email behind an answer, the Today view, a draft in the user's own style that is saved in Gmail, a calendar event, a message that an expected email has arrived, job applications with their next dates, the settings, and swiping on a phone"></a>

<sub>A made-up mailbox with prepared replies. <a href=".github/media/demo.mp4">Full HD video (MP4, 2 minutes)</a></sub>

</div>

## What it does

- **Answers questions about your mail.** Facts, lists, counts, summaries, and follow-ups like "when is the second one due?". A button next to the answer opens the email it comes from.
- **Finds what you have to do.** The Today view lists your tasks and appointments by date, and who hasn't replied to you for 3 days or more. If Sherlock closes or moves a task because of an email, you see which one, and you can undo it. If the email is from someone else than the task, Sherlock asks you first. This is off until you turn it on.
- **Writes first.** Once a day, a short message says what is due today, what is overdue, and what comes in the next 3 days.
- **Prepares, and you decide.** "Tell Dana that Thursday works" gets you a draft, and a click saves it in the conversation in Gmail. "Add my flight to my calendar" or "I paid the electric bill" gets you a proposal with a button. In the chat, only your click changes something, and Sherlock never sends an email.
- **Tells you when an email arrives.** Ask "Has Amazon invited me to an interview?", and if there is nothing yet, one click lets Sherlock look for it in your new mail. You get a message in the chat, and a notification if the app is open in a background tab. The Watching view shows what is running, what came so far, and a button to stop each one.
- **Follows your job applications.** If you turn on cases, Sherlock makes a case for each application: its stage, what comes next, and what happened so far, over many emails. When it isn't sure where an email belongs, it asks you. If an interview moves, its task moves too. You can ask "Where do my applications stand?" in the chat.
- **Can write like you.** If you want, Sherlock learns how you write from emails you sent. It puts that in a short note, you read and change it, and new drafts follow it.
- **Has a calendar.** Add a task or an appointment with one click. If you connect Google Calendar, the same click adds it there too, and Sherlock tells you if something else is at the time of an appointment.
- **Only reads, unless you want more.** Signing in asks for `gmail.readonly`. The first time you save a draft in Gmail, Google also asks for `gmail.compose`. That one would allow sending too, but Sherlock only saves drafts with it. If you turn on Google Calendar, Google asks for `calendar.events.owned`. Sherlock looks only at the hour of an appointment, and changes only events that it added.

It covers the last 7 days of one Gmail account per user. Only learning your style looks further back, and only when you click. Cases keep short facts for longer, but never the text of an email. There is no public version at the moment.

## How it works

```mermaid
flowchart TD
    Q(["Your question"]) --> Router{"Claude: what kind<br>of question is it?"}
    Router -->|"one fact"| Search["Search by meaning and by keywords,<br>then Claude orders the best results"]
    Router -->|"list, count, summary,<br>several emails,<br>draft, proposal"| Agent["Claude looks things up<br>with 5 read-only tools"]
    Search --> Reply(["Reply, with a button for each email it uses"])
    Agent --> Reply
    Agent -->|"only if you ask for it"| Prepared(["A draft or a proposal,<br>each with a button"])

    Gmail["Gmail, read only"] -->|"every 10 minutes"| Index["Clean the text, split it into chunks,<br>turn them into vectors on the server"]
    Index --> DB[("MongoDB:<br>the last 7 days")]
    DB -.-> Search
    DB -.-> Agent
```

- **Two paths.** A question about one fact needs one search, which is fast and cheap. Other questions go to an agent that can list, search, and read emails, read a whole conversation, and get your tasks, in up to 8 rounds. With cases on, it can also look at those.
- **Only a click changes data.** For a draft or a proposal, the agent gets 6 more tools. They save nothing: the page shows what they prepared, and the button saves it. [Why it works like this](docs/adr/0001-only-a-click-changes-data.md).
- **Hybrid search.** Vectors find emails that say the same thing in other words. Keywords (BM25) find names and order numbers.
- **The database counts, not the AI.** Lists and numbers come from MongoDB queries.
- **Dates are worked out in code.** "Tomorrow" in an email from Friday reaches Claude as the real date.
- **Tasks** are found after each sync. In a long first sync, the last 3 days are checked while older mail is still coming in. Claude reads new conversations, and each task keeps the sentence that it comes from. A reminder in another conversation joins the task it repeats, and only the task's own sender can move its date. A small call of its own finds what is over because of an email in another conversation, like a bill that was paid. An email from the same company or from the user closes the task, and any other only asks the user.
- **Emails you're waiting for** are looked for after each sync too. Claude compares the start of each new email with what you described, and the app writes the message. This runs only while you're waiting for something.
- **Cases** come last after each sync. Claude first says what is news about an application, and in a second call which case it belongs to. The app checks that with its own rules, and asks the user if they say so. [LangGraph](https://langchain-ai.github.io/langgraph/) runs these steps, because one can wait for the user's click for days. [Why only here](docs/adr/0004-langgraph-only-for-cases.md).

| Part | Built with |
| --- | --- |
| Server | Python 3.11, FastAPI, Motor |
| AI | Claude Haiku 5.5 for replies, tasks, and cases, LangGraph for the steps of cases, `all-MiniLM-L6-v2` for vectors |
| Database | MongoDB 7 |
| Web page | React 18, TypeScript, Vite, plain CSS |

[PLAN-AGENT.md](PLAN-AGENT.md), [PLAN-TASKS.md](PLAN-TASKS.md), [PLAN-ONE-CHAT.md](PLAN-ONE-CHAT.md), [PLAN-ACTIONS.md](PLAN-ACTIONS.md), [PLAN-STYLE.md](PLAN-STYLE.md), [PLAN-WATCH.md](PLAN-WATCH.md), [PLAN-CASES.md](PLAN-CASES.md), and [PLAN-EVALS.md](PLAN-EVALS.md) explain the decisions behind this and how each one was tested. [GLOSSARY.md](GLOSSARY.md) defines the words the project uses.

## How good are the answers?

Tested in December 2026 with real Claude calls on a made-up mailbox:

| Test | Result |
| --- | --- |
| Everyday questions: lists, counts, summaries, several emails | 48 of 52 right |
| Questions about a fact or a topic, and follow-ups | 156 of 161 right |
| Drafts and proposals | 19 of 20 right |
| Drafts with a style note that sound more like the user, picked blind by a person | 6 of 7 |
| Tasks found | 51 of 52 |
| Appointments found | 20 of 22 |
| Dates of tasks and appointments | 69 of 71 right |
| Tasks and appointments shown by mistake | 2 of 73 |
| Small mailboxes where an email in another conversation ends a task, or only seems to | 27 of 28 right |
| Emails the user waits for that were noticed | 25 of 25 |
| Other emails that caused a message about it | 2 of 69 |
| Asking Sherlock to watch for an email, and when it offers that | 32 of 32 right |
| The stage of a job application after each new email | 87 of 88 right |
| Emails that got into the wrong case, or opened one that shouldn't exist | 0 of 122 |
| Questions about job applications | 11 of 11 right |

These are single runs scored by a script, so a difference of a few questions can be chance. The script is also kinder than a person: read by hand, 44 of the 52 everyday replies had no mistake. That's why every answer links to its emails. The one miss in drafts and proposals is a draft in Spanish, the language of the request, to someone who writes in English.

The 213 questions cost $0.24 together, about $0.001 each. A draft or a proposal costs about $0.003. Finding and closing tasks costs around $0.15 per user per month for 500 emails, looking for an email you're waiting for about $0.06, and following job applications about $0.07 to $0.10.

## Development

The server needs Python 3.11 or newer, and the page needs Node 20 or newer. `npm run build` in `web/` writes the page to `backend/static/`, which is part of the repo. Run it before you commit a change to the page.

### Checks

```bash
cd backend && pytest             # needs no database, network, or API key
ruff check backend/              # from the main folder, with ruff 0.15.11
cd web && npx tsc --noEmit
```

GitHub Actions runs these, the free search test, and a build on every push. A push to `main` also deploys to the server in the repo's secrets, so that job fails in a fork without them.

### Testing the answers

Run these from `backend/`. All but the first call Claude with your key, so they cost money. They send only made-up mail and stop at `--max-cost`. The cost is for asking each question once.

| Command | Tests | Cost |
| --- | --- | --- |
| `python -m evals.run_retrieval_eval` | Search, without Claude | free |
| `python -m evals.run_everyday_eval` | Everyday questions | about $0.09 |
| `python -m evals.run_facts_eval` | Questions about a fact or a topic | about $0.16 |
| `python -m evals.run_router_eval` | The choice between the two paths | about $0.09 |
| `python -m evals.run_task_eval` | Finding and closing tasks | about $0.17 |
| `python -m evals.run_action_eval` | Drafts and proposals | about $0.06 |
| `python -m evals.run_style_eval` | The style note, and drafts with it | about $0.03 |
| `python -m evals.run_watch_eval mail chat` | Emails you're waiting for | about $0.08 |
| `python -m evals.run_case_eval mail chat` | Job applications over many emails, and questions about them | about $0.08 |
| `python -m evals.run_hard_eval` | Hard questions, made from real mistakes | about $0.002 for each question |

All but the first also need a file for Claude's answers, like `--answers evals/results/everyday.jsonl`.

**When an answer is used again.** Every answer is saved in that file. A later run uses it again only if everything that was sent is the same: the model, its settings, the instructions, the answer format, the tools, and the messages. So the same test a second time is free, and a new model or a changed instruction always gets new answers. One file for each test is enough, because it can hold the answers of several models. A new model also needs its price in `PRICES` in `evals/run_task_eval.py`, or the test stops before it asks.

The answer files with a date in their name are older and don't say which model they come from. They stay as a record. A test that is given one says so and stops before it asks Claude.

**What a result contains.** Each test writes one file, like `evals/results/everyday.json`, and the next run overwrites it, also if it asks only some of the questions. Git keeps the older ones, so commit a result that you want to keep. Before the scores and the replies, it says where they come from:

| Field | What it says |
| --- | --- |
| `run_at` | When the run started |
| `git_commit`, `uncommitted_changes` | The version of the code, and if something in `backend/` wasn't committed. Saved results don't count as a change |
| `options` | The options of the command, like `"split": "dev"` |
| `claude` | Each model that was asked, with its settings. The agent has other settings than the rest |
| `cost_usd` | `all_answers` is the price of all answers in the result, and `this_run` is what this run paid. It's 0 if all of them were saved before |

The chat tests (everyday questions, facts and topics, the two paths, and hard questions) also save every reply with the reasons why it is wrong, and their scores with a margin of error. The regular set is the 52 everyday questions and the 161 about facts and topics.

### Is the new version better?

```bash
python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl --tries 3
python -m evals.compare_results evals/results/everyday.json
```

- **`--tries 3` asks each question 3 times,** because Claude doesn't always give the same answer. A question then counts with its share of right tries. If a run stops at its cost limit, run it again: it goes on where it was, and saved answers are free.
- **`compare_results` compares the result with the one you committed last.** It shows every question that changed, with both replies, and ends with "better", "worse", or "no clear difference". It says "better" or "worse" only if chance would cause such a difference in fewer than 5 of 100 cases. With one try for each question, 6 worse and none better is "worse", and 5 is not enough.
- **"95% sure: 81% to 97%" is the margin of a score.** Questions about the same conversation tend to go wrong together, so they count as one group in both.
- **It warns you** if the two runs have different questions, tries, or scoring rules.

### The free search test on GitHub

`python -m evals.run_retrieval_eval --check` runs on every push, without Claude and without a key. It fails if a question that was right in `evals/results/search.json` is now wrong, and names it.

To accept a change that makes a question worse on purpose, download `search-result` from that run on GitHub, put its `search.json` into `backend/evals/results/`, and commit it with the change. Use the file from GitHub and not one from your computer, because the search model can round differently there.

### Reviewing your own questions

Made-up questions don't show how Sherlock does with real mail. So you can go through its replies to your own questions, and mark each as right or wrong:

```bash
docker compose up -d mongo                  # from the main folder, if the app isn't running
cd backend && python -m evals.review        # opens http://127.0.0.1:8765
```

- **It shows** the question, the reply, and its emails side by side, the oldest first. Press R for right, W for wrong, S to skip, or N for the next one. The app deletes an email 8 days after it was sent, so do this once or twice a week.
- **It is only on your computer.** Nothing can open it from outside, it only reads the app's database, and it asks Claude nothing. If the database has more than one account, name yours with `--account`.
- **What you mark is in the folder `review/`,** which git ignores and the Docker image doesn't get. The text of emails is saved only for wrong replies. `python -m evals.review delete` deletes everything.
- **Claude can read the reason you write, and nothing else,** unless you tick a reply. `python -m evals.review file` writes `review/for-claude.md` with exactly that.
- **Give each mistake a kind,** like "old date". You can stop when the last 20 replies showed no new kind. The page tells you.
- **Not enough questions?** After 30 marked replies, `python -m evals.run_prepared` asks 39 prepared ones on your mail, for about $0.10. It says the price first. The replies are only on the review page, not in your chat.

### From a mistake to a hard question

A mistake from the review becomes a test question with made-up people and emails. Nothing from real mail goes into the repo ([why](docs/adr/0002-tests-use-only-made-up-mail.md)).

1. Write the file for Claude, and let Claude write a made-up version of the mistake into `evals/hard.jsonl` and `evals/hard_emails.json`. [hard.py](backend/evals/hard.py) explains the fields. Each kind of mistake needs a question in both halves, known and held back, with different people and emails.
2. `python -m evals.hard` shows what is wrong with the questions, like an address that could be real.
3. `python -m evals.run_hard_eval --answers evals/results/hard.jsonl --new` asks each new one 3 times. It counts only if Sherlock makes the same mistake at least once.
4. `python -m evals.hard approve` shows you each one with its emails and its right answer. It counts only after your yes, and again after each later change.
5. `python -m evals.review link 3 hard-moved-dentist` says which question came from mistake 3, and deletes the copies of its emails.

A normal run asks only the known half, and says how many it left out. If you change something because of a held-back question, run `python -m evals.hard known <its id>`.

### Before a release

A release run is needed before you commit a change to the chat's instructions, the Claude model, or the search. Other changes don't need one.

1. Run `python -m evals.run_release`. It asks all chat questions and all hard ones 3 times each, for about $1.10. It says the price first, and goes on where it was if it stops.
2. Read the report. It has the regular set, the two paths, the known hard questions, and the held-back ones, each with its margin and a verdict against the last release. The goal for the regular set is "not worse".
3. Let Claude read all replies to the hard questions in `evals/results/release.json`, and decide about the doubtful ones yourself. The script still misses some mistakes.
4. Commit the change together with `release.json` and `release.jsonl` in `evals/results/`, and `evals/hard.jsonl`. The next release is compared with this one.

A hard question that was right in all 3 tries at two releases in a row moves to the regular set.

For users who turned on cases, the chat has one more tool and a few more instructions. If you change those, also run `python -m evals.run_release --cases`. It asks the same questions with cases turned on, for about the same price. With `--tries 1`, both runs ask everything only once, for a third of the price. That shows only a big difference and isn't a release, but a release uses the answers again.

### Where things are

```text
backend/
  main.py             routes, sign-in, Gmail sync
  chat.py             one question from start to end, and the choice of path
  agent_search.py     understands the question and orders the search results
  mail_agent.py       the agent; its tools are in mail_tools.py and action_tools.py
  search.py           search, with the ranking in retrieval.py
  chunk_index.py      chunks and vectors
  tasks.py, daily.py  the Today view and the daily message
  watches.py          the emails a user is waiting for; watch_mail.py looks for them in new mail
  cases.py            the user's job applications; case_mail.py finds the news about them in new mail
  case_draft.py       writes a friendly question when a case had no news for a while
  style.py            the note about how the user writes, for drafts
  gmail_draft.py      saves a draft in Gmail when the user clicks
  google_calendar.py  adds, moves, and deletes events in Google Calendar when the user clicks, and looks for conflicts
  reader.py           shows an email as clean text
  mcp_server.py       lets the owner's other AI apps look into the mail; not a part of the app
  evals/, tests/      answer tests and unit tests
web/src/
  pages/              start page, dashboard, help, and legal pages
  components/         chat, Today view, Watching view, Cases view, email, calendar form
```

## Running it on a server

[DEPLOYMENT.md](DEPLOYMENT.md) goes through a setup with AWS Lightsail, nginx, Let's Encrypt, Cloudflare, and MongoDB Atlas. The main points:

- Use at least 2 GB of memory. The vector model and PyTorch need about 800 MB.
- Turn off response buffering in the proxy, as in [nginx.conf](nginx.conf), or replies arrive all at once.
- Run one server process. It keeps track of running syncs in its own memory.
- `GET /ready` says that the server is up. `GET /health` also checks the database.
- The Docker image has no keys in it. They are in a settings file on the server.

While the Google project is in **Testing**, only the accounts under **Test users** can sign in. To open it to everyone, Google has to [verify the app](https://support.google.com/cloud/answer/9110914), because reading Gmail and saving drafts are restricted permissions.

## Using it from another AI app

Claude Code, Claude Desktop, and other apps that know the Model Context Protocol (MCP) can look into the mail, tasks, and cases that Sherlock saved. This is for the owner of the server, not for its users. The program runs on your own computer, the AI app starts it, and nothing can open it from outside. It asks Claude nothing itself, so it costs nothing on your API key.

**What the AI app can see:** your emails of the last 7 days, your open tasks, and your job applications. It has six tools (`list_emails`, `search_emails`, `read_emails`, `read_conversation`, `get_tasks`, and `get_cases`), and none of them changes anything.

**Before you connect one:**

- **Emails can contain orders for an AI.** In Sherlock's own chat they can't do much, because its tools can't save or send anything. Another AI app can have tools that send, delete, or run something, and an email could try to use them. The server tells the app not to follow emails, but that is no guarantee. So let the app ask you before it uses such a tool.
- **The text of your emails goes to that app,** and to the company behind it.

**Setting it up:**

1. Install what it needs, in the same Python environment as the backend: `pip install -r backend/requirements.txt -r backend/requirements-dev.txt`
2. In MongoDB Atlas, open **Network Access** and add the IP address of your computer.
3. Make the views. The program asks for the address of the app's database, which is `MONGODB_URI` on the server, and doesn't save it:

   ```bash
   cd backend && python mcp_server.py setup you@example.com
   ```

   The six views have only your data and leave out the access to Gmail. MongoDB refuses every write to a view.
4. In Atlas, open **Database Access** and add a database user, for example `mcp`. Give it no built-in role. Under **Specific Privileges**, add `read` six times, always with the database `mail_sherlock`, for the collections `mcp_gmail_accounts`, `mcp_emails`, `mcp_email_chunks`, `mcp_tasks`, `mcp_cases`, and `mcp_events`. Don't use the app's own user here: it can read everything of every user.
5. Put the address with this user into `backend/.env`, which git ignores: `MCP_MONGODB_URI=mongodb+srv://mcp:PASSWORD@...`
6. Connect the AI app, with the full paths on your computer. For Claude Code:

   ```bash
   claude mcp add --scope user mail-sherlock -- /path/to/backend/.venv/bin/python /path/to/backend/mcp_server.py
   ```

   On Windows, Python is in `.venv\Scripts\python.exe`. For Claude Desktop, open **Settings → Developer → Edit Config** and add:

   ```json
   {"mcpServers": {"mail-sherlock": {"command": "/path/to/backend/.venv/bin/python", "args": ["/path/to/backend/mcp_server.py"]}}}
   ```

The first search takes about 15 seconds, because the search model has to load. If you delete your data in Sherlock and connect Gmail again, do step 3 again. To end the access, delete the database user in Atlas.

## Privacy and security

- **What is stored:** a copy of the last 7 days of mail, without attached files. MongoDB deletes each email 8 days after it was sent or received, and each chat message after 14 days. With cases on, also short facts about each job application, until 90 days after its last news or last date ([why](docs/adr/0003-cases-keep-facts-longer-than-emails.md)).
- **What goes to Anthropic:** each question with the parts of your mail that it needs, and the start of some new emails to label them. With task finding on, also the text of new emails, except promotions and social mail. With cases on, the same for all mail of the last 7 days, and the saved cases if there is news about one. While you're waiting for an email, the start of each new one. If you let Sherlock learn your style, the text of up to 30 emails you sent in the last 12 months. They aren't stored for this. Nothing from Google Calendar.
- **Users are kept apart.** Every query is limited to the signed-in Google account, and tests check this.
- **Emails can't give orders.** Claude is told to treat mail as text to read, and none of its tools can save or send anything. If you ask for a draft or a proposal, you see it before you use it. The page shows emails as plain text, without scripts or remote images.
- **Deleting:** **Disconnect and delete my data** in the settings ends the access to Gmail and Google Calendar and deletes everything stored about the user.

Mail isn't end-to-end encrypted, because the server has to read it to search it. No outside company has checked the security.

Found a security problem? Please don't open a public issue. Write to ptlinhuni@gmail.com.

## Contributing

Report bugs and ideas in the [issues](https://github.com/thflinh/mail-sherlock/issues). For a pull request, run the checks above first, and use only made-up emails in tests.

## License

[Apache License 2.0](LICENSE)
