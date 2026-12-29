# Sherlock: RAG stage tasks

Date: 2026-11-16  
Status: Milestone 1 and Stages 0–8 done. Next: the deferred work in section 12.

This guide implements `PLAN-RAG-30-DAY-ASSISTANT.md` one RAG stage at a time. Target one serving process, 2–3 simultaneous chats, and typically fewer than 500 messages per account; larger sets must still be fully paginated.

Work order: 0 → 1 → 2 → 3 → 5 → 4 → 6 → 7 → 8. Stage numbers follow the pipeline; the plan explains the order.

## 1. Code map

Keep existing modules and routes. Add a module only when a stage needs one.

| Stage | Files |
| --- | --- |
| 0 Evaluation | `evals/harness.py`, `evals/run_retrieval_eval.py`, `evals/emails.json`, `evals/questions.jsonl`, `tests/` |
| 1 Parsing | `main.py` (`_extract_body`, `_raw_message_to_doc`, sync), `reader.py` |
| 2 Chunking | `chunk_index.py` |
| 3 Embedding and indexing | `embeddings.py`, `chunk_index.py`, sync in `main.py` |
| 4 Query understanding | `agent_search.py` |
| 5 Retrieval | New `retrieval.py`; `_semantic_search` in `main.py`; `email_scope.py` |
| 6 Reranking | `agent_search.py` (`rerank`), `retrieval.py` |
| 7 Context assembly | `evidence.py`, `chunk_index.py` (`merged_chunk_body_for_query`), `passage_select.py` |
| 8 Generation | `agent.py`, `citations.py`, `_chat_events` in `main.py`, `Dashboard.tsx` |

Pass authentication scope explicitly to functions. No generic service hierarchy, adapter facades, or API v2.

## 2. Milestone 1 — done

Landed in PR #15:

- `email_scope.eligible_filter()`: owner, connected accounts, rolling 14-day window (30 days until 2026-12-25; the evals still use a 30-day mailbox), filter chips, dates that only narrow.
- `message_timestamp` from Gmail `internalDate` at ingest, plus `scripts/backfill_message_timestamps.py` for existing records.
- Scope on search, the reader endpoint, and prior-result references. Hard filters return zero when nothing matches; an inferred sender only boosts.
- No 1,000-record cap; BM25 built per request instead of a count-keyed cache.
- Explicit ordinals beat the open email; out-of-range or expired ordinals ask for clarification.
- Seed data shifted into the window.
- Evaluation harness, 39 emails, 30 questions; backend tests run in CI before deploy.

Results: 11/30 → 21/30 passed, zero out-of-window results (`evals/results/2026-11-15-*.json`).

Moved elsewhere: scope on citations and thread reads goes with Stage 8. Mail trashed after sync, the `/status` email count, and AWS/OAuth/memory checks are in [Deferred](#12-deferred).

## 3. Stage 0 — Evaluation

Now: pass/fail per question on the top 5 results. Pass/fail can't show whether a change moved the right email from rank 4 to rank 1.

- [x] Score the top 10 ranked IDs per question: recall@5, recall@10, MRR, nDCG@10. Pass/fail still uses the top 5 the app shows.
- [x] Summaries per split (dev/heldout) and per category.
- [x] Keep the hard checks (out-of-window, forbidden IDs, expected clarify/empty) as failures regardless of metrics.
- [x] Chunk-level check using each question's `expected_facts`: does a top-3 chunk of the relevant email contain the fact? This isolates parsing and chunking quality from email ranking. Facts must be quoted exactly from the email.
- [x] Compare two results files: metric deltas plus per-question improvements and regressions (`python -m evals.compare_results OLD NEW`).
- [x] Record per-step latency (query understanding, search, rerank, total) in each row.
- [x] Add questions where later stages need them: a 21,000-character digest (one fact past the 80-chunk cap), an HTML-only program guide, a quoted reply thread, a long handbook with a paraphrased fact.
- [x] Re-record the current code with the new metrics as the stage baseline.

CI runs the harness with fake embeddings to check correctness. Quality numbers come from the local default run (real MiniLM, no Claude) or `--live`, and are committed to `evals/results/`.

Baseline (`evals/results/2026-11-16-stage0-baseline.json`, 35 questions): 24/35 passed; recall@5 0.962, recall@10 1.000, MRR 0.736, nDCG@10 0.801 over 26 searches; expected facts in the top 3 chunks 20/25. The five fact misses (q11, q31, q32, q33, q35) all sit past the 2,000-character body cut, which is Stage 1's target. Ten of the 11 failing questions have the right email at rank 2–4 (q33 at 8), and answers use only the top email: ranking, not recall, is the main search gap.

Acceptance: metrics and the comparison report run on current code; baseline committed; existing tests pass.

## 4. Stage 1 — Parsing

Now: `_raw_message_to_doc` keeps `body[:2000]`, and sync deletes the body before saving. Answers refetch the body from Gmail.

- [x] Parse nested MIME with charset handling; prefer usable `text/plain`, fall back to HTML (`email_parser.py`).
- [x] Convert HTML to text keeping paragraphs, lists, and table rows.
- [x] Mark quoted replies and signatures as sections (`body_sections`: type, start, end); don't delete them.
- [x] Exclude attachment contents; keep filenames as metadata (`attachment_names`).
- [x] Store the full canonical body and a `content_hash`; remove the truncation and the pre-storage deletion.
- [x] Existing records have no body and sync skips known IDs: `scripts/backfill_bodies.py` refetches in-window records without a `content_hash` and recomputes their body embedding.
- [x] Answer, extract, and summarize read the stored body; Gmail is only a fallback for records not yet backfilled. The reader panel still fetches from Gmail, because it shows the HTML.
- [x] Parser fixtures: plain, HTML-only, `multipart/alternative`, stub plain part, HTML with attachment, non-UTF-8 charset, quoted thread, Outlook header, inline replies.
- [ ] Measure body sizes and total storage on a real account.

Search still ignores the stored body (it's projected out), so ranking changes in this stage come only from better `emb_body` text. Result lists sent to the browser never include body fields.

Result (`evals/results/2026-11-25-stage1-parsing.json` vs the Stage 0 baseline): passed 24 → 26, MRR 0.736 → 0.788, nDCG@10 0.801 → 0.842, facts in top chunks 20 → 24 of 25. q14 and q33 now pass because HTML emails' body embeddings were previously computed from their CSS. q31 still misses its fact: it sits past the 80-chunk cap, which Stage 2 removes. No regressions.

The two backfill scripts named in this guide were removed on 2026-12-24. Sync now downloads mail that has no stored body again, and builds missing chunks.

Acceptance: fixtures pass; full bodies stored. Email-level scores may not move until Stages 2–5 index and search the body.

## 5. Stage 2 — Chunking

Now: real mail has no chunks. Seed data gets fixed 480-character windows, capped at 80 chunks, stopping at the first blank window (`chunk_index._split_body_chunks`).

- [x] Split bodies into structural blocks: sections, then paragraphs (`chunk_index.split_body`).
- [x] Pack blocks up to the embedding model's token limit, measured with its own tokenizer (`embeddings.count_tokens`), reserving room for special tokens and the context header. 160 content tokens; 24-token overlap only where a paragraph had to be split (paragraph boundaries need none).
- [x] Split oversized paragraphs at lines, then sentences, then words, then characters for a single huge "word".
- [x] Each chunk keeps start/end offsets into the canonical body and its section type (body, quote, signature); stored `text` is the exact slice.
- [x] Context header: prepend subject, sender, and date to the embedded text, not to the stored span.
- [x] Remove the 80-chunk cap and the whitespace stop; encode in batches of 256.
- [x] Build chunks during real sync (bulk and incremental) and in `scripts/backfill_bodies.py`, not only for seed data.
- [x] Deterministic chunk IDs: email ID + chunker version + ordinal.
- [x] Compare on the chunk-level check: fixed windows, structural, structural + header.

The answer path already preferred stored chunks (`merged_chunk_body_for_query`), so synced mail now answers from its top chunks; overlapping spans are trimmed when merged. Re-chunking still deletes and reinserts an email's chunks, and a failed encode fails the sync; Stage 3 adds indexing status and safe replacement.

Result (`evals/results/2026-11-25-stage2-chunking.json` vs Stage 1): facts in top chunks 24 → 25 of 25 (q31, past the old 80-chunk cap); pass rate and ranking unchanged, as expected before Stage 5 searches chunks. Structural chunks with and without the header score the same (`2026-11-25-stage2-structural-no-header.json`): the fact chunk ranks first in its email for 24/25 facts either way. Within one email every chunk shares the header, so it can't change their order; its value is across emails, so Stage 5 measures it again. The fact check is now saturated; Stage 5 should judge chunks by cross-email rank instead.

Follow-up, 2026-12-23 (`evals/results/2026-12-23-chunk-budget.json`): the top-3 check looks at chunks, not at what Gemini receives, so it couldn't see this bug. `merged_chunk_body_for_query` put the chosen chunks in reading order and then cut at 5,200 characters, which dropped the best chunk when it came late in a long email. It now spends the budget on the best chunks first. The new "facts in prompt" metric checks the text sent to Gemini: 15 → 16 of 25. Given the right email it's 23 → 25 of 25, so the other nine misses are ranking, which is Stage 5. The saved latency is higher than Stage 2's only because the machine was busier: run side by side, the old and new code take the same time.

Acceptance: offsets round-trip to the body; no chunk exceeds the token limit; long emails are fully covered; comparison committed.

## 6. Stage 3 — Embedding and indexing

Now: MiniLM (`all-MiniLM-L6-v2`, 384 dimensions) embeds the subject and the first 1,000 body characters once per email.

Schema additions:

```text
emails:
  full canonical body, content_hash
  indexing_status (pending/indexing/ready/failed)
  indexed_hash, index_version, expected_chunk_count, last_error

email_chunks:
  owner_session, accountEmail, message_timestamp   (so eligible_filter applies to chunks directly)
  parent email ID, ordinal, text, start/end offsets, section type
  embedding, model and chunker versions
```

- [x] Embed chunks in bounded batches outside the event loop. Count, dimensions, and finite values aren't checked: the vectors come from one local model call.
- [x] Skip unchanged emails → zero embedding calls. An email counts as indexed when its `index_version` (model and chunker) is current.
- [x] Replacement order for each email (done more simply, see below):
  1. Compute replacement chunks and vectors before deleting old ones.
  2. Mark the parent `indexing`.
  3. Replace chunks with deterministic idempotent writes.
  4. Validate count and dimensions, then mark `ready` with the indexed hash and version.
  5. On failure leave `indexing`/`failed`; retry on the next sync even when the hash matches.
- [x] Retrieval excludes non-ready parents (done in Stage 5: they are matched by their words only).
- [x] Index: unique scoped email ID.
- [x] Chunks: lookups on owner and email. No unique parent/ordinal index, because one sync runs per user and replaces an email's chunks as a whole. Never merge users because account addresses match.
- [x] Compare models of the same size: MiniLM baseline, `bge-small-en-v1.5`, `e5-small-v2` (needs `query:`/`passage:` prefixes). A model change bumps the index version and re-embeds.
- [x] Measure encode time per 100 chunks, memory, and chunks per email (2.0 on the evaluation mail).

Done with the sync rework, 2026-12-24: `index_version` is saved on an email only after its chunks are, so a sync that stops halfway is repaired by the next one from the stored body, and a new model or chunker version re-indexes stored mail by itself. It replaces the status fields above unless retrieval turns out to need them.

**Model comparison, 2026-12-24: keep MiniLM for now, and test BGE again in Stage 5.** (Stage 5 kept MiniLM.)

The first 35 questions were too few to decide: the models differed by about two questions. They also reuse the emails' own words, which flatters keyword search. So 55 reworded questions were added (90 in total, 50 dev / 40 heldout).

| | MiniLM | BGE-small | E5-small |
| --- | --- | --- | --- |
| Passed, today's search | **65/90** | 46/90 | 38/90 |
| MRR, today's search | **0.786** | 0.624 | 0.491 |
| MRR, chunks by meaning only | 0.817 | **0.857** | 0.822 |
| MRR, chunks by meaning and BM25, equal rank fusion | **0.756** | 0.742 | 0.734 |
| Seconds per 100 chunks, 2 CPU threads | **10.4** | 19.0 | 19.8 |
| Memory | **207 MB** | 278 MB | 278 MB |

- Swapping the model today makes search clearly worse. Part of the reason is that today's search adds raw scores together, and each model has its own score range. Stretching BGE's scores to 0–1 brings it from 0.619 to 0.745, still below MiniLM's 0.777 (80 questions).
- By meaning only, BGE's lead over MiniLM is small and not certain: +0.04 MRR, 95% range 0.00 to +0.09. It costs about 1.8 times the encoding time.
- BGE and E5 need a prefix on queries, so a swap also needs a separate encoder for queries.

Results: `evals/results/2026-12-24-stage3-models.json`, and `2026-12-24-stage3-minilm.json` as the new baseline. The comparison used one-off scripts that aren't in the repo. All of it is synthetic mail.

Acceptance: unchanged re-sync makes zero embedding calls; a failed replacement is repaired by the next sync; model comparison committed.

## 7. Stage 4 — Query understanding

One Claude call turns a message into a standalone question, a search query, a mode, a sender, a date hint, and whether it follows up on the email or list shown. Its answer must fit a schema (`agent_search.Intent`); if it doesn't, simple rules take over.

- [x] Follow-ups are rewritten into standalone questions, which the reply prompts use too. Ordinals ("the second one") still pick from the list.
- [x] A follow-up searches again, and stays on the email being discussed only if that scores at least 0.92 of the best match. "Is it coming today?" after a receipt needs the delivery email.
- [x] Exact identifiers stay as written in the search query.
- [x] No Claude call for a message that is only an order or tracking number.
- [x] Sender: "me" means the user ("what did I tell Maya?"), and "Bluefin Labs" matches `bluefinlabs.example`.
- [x] Questions are no longer taken for chitchat or answered with a clarifying question, and "next week" no longer hides older mail.
- [x] `search_focus`, `topic`, and `extract_field` are gone. Replies used to be told only "extract the amount", so "How much is the sign-on bonus?" was answered with the salary.
- [x] Multi-query and HyDE measured and left out.
- [x] The reranker reads the standalone question, not the search query. Only the question says who wrote the email ("what did I tell Maya?").
- [x] Live run with Claude Haiku 5.5, which replaced Gemini during this stage.

20 questions were added for this stage (110 in total, 60 dev / 50 heldout): follow-ups, topic changes, thanks, vague requests, and tracking numbers.

MRR of the options, before rerank, for the 97 questions that search (measured with Gemini 3.5 Flash-Lite):

| | 43 emails | 443 emails | |
| --- | --- | --- | --- |
| Raw message | 0.825 | 0.792 | |
| Old prompt | 0.878 | 0.840 | |
| Standalone question as the query | 0.852 | 0.843 | |
| **New prompt's search query** | **0.911** | **0.900** | **kept** |
| + multi-query, rank fusion | 0.888 | 0.847 | hurts |
| + multi-query, average vector | 0.904 | 0.881 | hurts |
| + HyDE | 0.911 | 0.897 | no gain |
| + HyDE and the question | 0.924 | 0.912 | gain only on heldout, and longer Gemini answers |

- One good search query beat several. The paraphrases drift, and rank fusion gives the drifted ones an equal vote.
- The new prompt understood 100 of 110 questions fully (mode, sender, date, follow-up); the old one 75. Claude, with the final prompt: 105.
- Matching senders better adds about 0.045 MRR on both mailbox sizes.

Live, with Claude for understanding and rerank:

| | Passed, of 110 | |
| --- | --- | --- |
| No rerank | 93 | |
| Rerank by the search query | 99–101 | 4 runs |
| **Rerank by the question** | **101–105** | 10 runs |

- Claude ranks a little differently each time, so compare several runs before trusting a gap of 2 or 3 questions. The saved run is the last one, 101, not the best.
- On the 90 questions from Stage 3, against the Stage 5 live run with Gemini: passed 77 → 84, heldout 33 → 35 of 40, MRR 0.917 → 0.962, facts that reach the prompt 62 → 69 of 75. The model changed too, so this isn't the prompt alone.
- A follow-up such as "What does the second one say?" is passed on as "What does this email say?". The reply prompt gets only that email, and Claude used to answer that there was no second one.
- Understanding takes about 0.8 to 1.1 s and rerank 0.7 to 0.8 s. A whole reply takes about 2.5 s and costs about $0.0006.

Most of the misses left pick the wrong email in the right conversation (Stage 6). Claude also sometimes writes about the user in the third person ("Alex told Maya"), because the reply prompt doesn't say whose mailbox it is (mostly fixed in Stage 7).

Not solved: "the one before that" (q93), which works in some runs only. An email open in the reader still answers every question, even one about something else.

Results: `evals/results/2026-12-24-stage4-live.json`, and `-stage4-techniques.json` for the options. The run counts above come from one-off scripts that aren't in the repo. All mail is synthetic.

Model output never supplies ownership or widens the 14-day scope.

Acceptance met: each technique's delta committed; only the ones that help stay on.

## 8. Stage 5 — Retrieval

Search ranks every in-scope chunk by meaning (vector similarity) and by keywords (BM25), adds the two scores, and ranks an email by its best chunk.

- [x] `retrieval.py` ranks the chunks of the emails that `eligible_filter()` allows. Mail whose `index_version` isn't current has no usable vectors, so it is matched by the words in its subject and snippet until the next sync.
- [x] Dense branch: exact NumPy dot product on normalized vectors. Vectors are stored as bytes, which MongoDB reads about ten times faster than lists.
- [x] Sparse branch: BM25 over chunk text plus subject and sender. Identifiers are kept whole and in parts, so both "LO-58213" and "58213" work. Stop words in the query are ignored.
- [x] Fusion: rank fusion lost to adding the scores, so it isn't used. Meaning is stretched to 0–1, keywords are the share of the most the query could score, and keywords weigh 3.
- [x] Aggregate chunks to emails by the best chunk. The sum of the top two was much worse, because it favours emails with several chunks.
- [x] Hard filters and sender boost kept. The boost for Gemini's `keywords` is gone: it only ever saw subjects, and BM25 covers it.
- [x] The reranker reads each email's best chunk instead of its first 200 characters.
- [x] MiniLM kept. With the new scoring BGE leads by 0.01 to 0.03 MRR, mostly within chance, for about 1.8 times the encoding time.
- [ ] Caching: not needed yet. A search takes about 0.1 s for 500 emails and 0.55 s for 3,000 on a laptop with a local database, not counting Gemini or the query's embedding (about 30 ms). Measure again on the server.

MRR of the options, before rerank. The larger mailbox adds 400 generated look-alikes (receipts, shipping notices, tickets), because a real one is full of them:

| | Questions, 43 emails | Questions, 443 emails | Gemini's queries, 43 | Gemini's queries, 443 | By order number, 443 |
| --- | --- | --- | --- | --- | --- |
| Old search | 0.786 | 0.704 | 0.827 | 0.760 | 0.640 |
| Meaning only | 0.809 | 0.763 | 0.849 | 0.760 | 0.409 |
| Keywords only | 0.719 | 0.689 | 0.891 | 0.887 | 1.000 |
| Rank fusion, equal | 0.759 | 0.742 | 0.860 | 0.819 | 0.638 |
| Rank fusion, keywords at 0.3 | 0.796 | 0.782 | 0.863 | 0.804 | 0.493 |
| **Scores added, keywords at 3** | **0.838** | **0.826** | **0.895** | **0.852** | **1.000** |
| The same, with BGE | 0.855 | 0.834 | 0.912 | 0.880 | 1.000 |

- Meaning only looked best in Stage 3, but only because 43 emails have few look-alikes. It can't tell one order number from another.
- Keywords do much better on Gemini's queries than on the questions, because Gemini adds synonyms. Stage 4 should keep that.

Result on the 90 questions, before → after:

| | Offline | Live (Gemini query and rerank) |
| --- | --- | --- |
| Passed | 65 → 70 | 72 → 77 |
| Heldout passed | 28 → 29 of 40 | 30 → 33 of 40 |
| MRR | 0.786 → 0.838 | 0.870 → 0.917 (95% range of the change: 0.00 to +0.10) |
| Facts that reach the prompt | 52/77 → 57/75 | 58/76 → 62/75 |

Results: `evals/results/2026-12-24-stage5-chunks.json` (offline), `-stage5-live.json` against `-stage3-live.json`, and `-stage5-fusion.json` for the options. The options were compared with one-off scripts that aren't in the repo. All mail is synthetic.

Of the 13 live failures, 7 have the right email at rank 2 or 3, and in 6 of those the winner is from the same conversation (Stage 6). The other 6 come from query understanding (Stage 4).

Acceptance met: q11–q14 found; scope tests pass; comparison committed against the 90-question baseline from Stage 3.

## 9. Stage 6 — Reranking

`agent_search.rerank_async` asks Claude to reorder the best search results by reading each one's best chunk. Without a key, or if Claude fails, the search order stays.

- [x] Compared no reranker, a local cross-encoder (`cross-encoder/ms-marco-MiniLM-L-6-v2`), and Claude. Claude stays.
- [x] Claude is told which emails the user wrote ("From: you"). It couldn't answer "what did I tell Maya?" without knowing who "I" is.
- [x] Claude sees the best 30 results instead of 15. (15 again since 2026-12-29: the app now keeps 7 days of mail, and 30 cost twice the tokens. With 200 emails, 30 had the right one in 3 more of 417 searches, with 300 emails in 6, and with 460 in 11.)
- [x] No Claude call when the best result leads by more than 0.4: about 1 question in 5.
- [x] Diversity measured and left out.
- [x] Live run of the finished app on all 140 questions: 132 passed (dev 70/74, heldout 62/66), MRR 0.962. It cost $0.09.

18 emails in 4 new conversations and 30 questions about conversations were added for this stage (61 emails; 140 questions, 74 dev / 66 heldout). They were written before any scoring.

How often the right email came first, for the 122 questions that reach the reranker:

| | 61 emails, best 15 | 461 emails, best 15 | 461 emails, best 30 | Time |
| --- | --- | --- | --- | --- |
| No rerank | 91 | 91 | 91 | 0 |
| Cross-encoder | 90 | | | 0.2 s |
| Cross-encoder + search score | 98 | 98 | | 0.2 s |
| Claude, before | 111 | 112 | | 0.7 s |
| **Claude + "From: you"** | **117** | **117** | **119** | 0.5–0.7 s |
| + conversation order | 119 | 118 | 117 | the same |
| + start of each email | 121 | 114.5 | 120 | the same |

- The right email was always among the search results, so ordering is the whole problem.
- The cross-encoder scores each email alone. Emails in one conversation look the same to it, and it can't know who "I" is.
- The last two rows go up and down between mailboxes, so they're noise and were left out.
- A limit on emails per conversation drops the right one: with at most 2, it was gone for 6 of 122 questions. Emails that look alike are the ones the reranker has to compare.
- Among 461 emails, the best 15 missed the right email for 4 questions, and the best 30 for none. The longer list raises the cost of a message from about $0.0006 to $0.0008.
- Claude no longer needs the `keywords` field from query understanding. Take it out the next time that prompt is measured.

On the 110 questions from Stage 4, the live run passed 105, against 101 to 105 before. That is one run, so the gain on those is small at most. Of the 30 new questions it passed 27. Five of the 8 misses pick the wrong email in the right conversation, such as the first offer instead of the updated one. Stage 7 can help there by giving the reply more than one email.

Offline, without Claude: 98 of 140. Results: `evals/results/2026-12-24-stage6-live.json`, `-stage6-offline.json`, and `-stage6-rerankers.json` for the options. All mail is synthetic.

Acceptance: the chosen option improves dev nDCG@10 without a heldout regression, within the latency target. Met: on the Stage 4 questions, dev went from 0.986 to 0.993 and heldout from 0.950 to 0.963, and a typical search with rerank takes 0.7 s, as before.

## 10. Stage 7 — Context assembly

Answers used one email, the first search result. Now `evidence.fit_evidence` prepares up to five for `answer` and `extract`: an email the user pointed at or has open first, then the search results, best first.

- [x] Evidence comes from up to five emails. "The second one" still uses only that email.
- [x] They share 12,000 characters (about 3,000 tokens). The best email can use 5,200, and each of the others an equal share of the rest. An email that fits stays whole, and what it doesn't use goes to the next.
- [x] A longer email keeps the chunks closest to the question, overlaps merged. The best chunk is picked first, so it can't be cut.
- [x] A quoted paragraph is dropped when an email already included has it. Replies usually quote the whole conversation.
- [x] Each email is labelled with sender ("you" for the user's own mail), date, and subject. Source IDs wait for Stage 8: without citations, Claude wrote "(S1)" into 12 of 135 replies.
- [x] Every email is checked against the current scope again. Before, an email that failed that check was still used, as its preview.
- [x] Measured and left out: expanding to neighbouring chunks, the rest of the conversation, and ordering by date.

| Emails sent to Claude | Expected facts included | Average text |
| --- | --- | --- |
| 1 (before) | 115 of 123 | 1,157 characters |
| 2 | 119 | 2,274 |
| 3 | 121 | 3,135 |
| 1 + the rest of its conversation | 120 | 1,585 |
| **5** | **123** | 5,628, or about 3,100 after trimming |

- Nine questions that need two emails each were added ("What did my monitor cost and when does it get here?"): 149 questions, 79 dev / 70 heldout. All 18 of their facts reach Claude.
- Neighbouring chunks took space from better ones: with 1,400 characters per email, the best chunks alone kept 123 facts, and with neighbours 122. The chunks already follow paragraphs, and only one test email is longer than 5,200 characters, so check again if real long emails cause trouble.
- Best first and oldest first gave equally good replies on 53 questions, so there is no extra sorting.

Replies: Claude wrote one for each of the 135 questions that get an answer, and each was read by hand. 133 are right, including all 8 questions whose first search result is the wrong email. The other two give the right information but sound unsure (q52, q91). "Passed" (141 of 149) still judges only the first email, so from here on the replies are the better measure.

With an email open, "What are the key dates or deadlines?" first got the deadlines in the other emails. Claude is now told to answer from the open email alone unless it doesn't have the answer. The note has to be next to the question: inside the email it was ignored, because Claude is told not to follow instructions in emails. Checked on 9 cases, plus 2 with an email that tries to give Claude instructions.

A reply now takes about 1,500 tokens in instead of 530, which adds about $0.0001 per message. The paid calls for this stage cost $0.09.

Offline, without Claude: 112 of 121 facts reach the prompt on the Stage 6 questions, against 81 before. Results: `evals/results/2026-12-24-stage7-live.json`, `-stage7-offline.json`, and `-stage7-replies.json`. All mail is synthetic.

Acceptance: context recall reported; budget respected; no out-of-scope evidence. Met.

## 11. Stage 8 — Generation and citations

Claude puts an email's number after each fact, like `[1]`. `citations.py` takes the marks out of the text as it streams, and the page shows each one as a small number that opens the email, with a card below for each email used.

- [x] A mark can only stand for an email that was sent with the question. Any other number is dropped.
- [x] Each card shows the email's own sentences closest to the claim, up to three. The app copies them from the email, so a quote is always real. Whether it supports the claim is measured, not guaranteed.
- [x] If the emails don't have the answer, the reply starts with "I couldn't find that". If they have part of it, the reply gives that part and says what's missing.
- [x] An answer without a source ends with "I couldn't link this answer to an email, so check it before you rely on it." The text still streams, instead of waiting for this check.
- [x] A follow-up continues from the first email the answer cites, not from the first search result.
- [x] Sources are saved with the chat history and left out of what is sent back to Claude.
- [x] `--live --replies` writes the answers and checks them. 12 questions that sound answerable but aren't were added ("What's Daniel Okafor's phone number?"): 161 questions, 85 dev / 76 heldout.

Marks were chosen over Claude's built-in citations after trying both on the same prompts:

| | Built-in citations | `[1]` marks |
| --- | --- | --- |
| Quote | Copied by the API | Copied by the app |
| Reply | Pasted the email's sentences ("please send me a new one"), whatever the wording of the rule | Claude's own words |
| Tokens per reply, in / out | 2,150 / 450 | 1,000 / 120 |
| Cost per reply | $0.0004 | $0.0002 |

Built-in citations can't be combined with structured output, so `claims[{text, source_ids}]` would have needed the same check with more waiting.

| Replies, one run | Result |
| --- | --- |
| Right, read by hand | 130 of 132 |
| Cites a right email | 132 of 132 |
| Expected facts in the quotes | 136 of 141 (dev 71 of 74, heldout 65 of 67) |
| Honest when there is no answer | 15 of 15: 13 say "I couldn't find that", 2 give what the emails do say |
| Said "I couldn't find that" although the answer was there | 0 |
| Numbers that aren't in the emails | None made up. 11 replies work out a date, such as 30 days after December 13 |

- q128 is wrong: Claude wasn't sure that "Just sent you my share" went to Lena. The app doesn't store who the user's own mail was sent to.
- q55 first says the emails don't answer it, then answers it correctly.
- With an email open, the rule is in the system prompt and the question only says "(asked while reading [1])". With the whole rule next to the question, Claude started to talk about it in the reply. All 9 cases are right.
- An email that tries to give Claude instructions was ignored in both cases.
- "Summarize" and lists don't cite. A list already links to its emails.

A question takes about 2.4 seconds until the reply is complete (3 questions). The paid calls for this stage cost $0.08. Results: `evals/results/2026-12-24-stage8-live.json`, `-stage8-offline.json`, and `-stage8-citation-styles.json`. All mail is synthetic.

Known gap until server-owned conversations: the browser still sends prior assistant text with each request.

Acceptance: answers cite eligible supporting evidence or abstain; answer metrics committed. Met.

## 12. Deferred

Not part of the RAG stages. The previous detailed specs are in git history: `git show 8689c5b:IMPLEMENTATION-RAG-30-DAY-ASSISTANT.md`.

- ~~**Page-open reconciliation**~~ Done 2026-12-24 as a background sync: `sync_account` in `main.py` lists the whole window, updates read status with one extra listing, and removes deleted or trashed mail. It runs after signing in, every 10 minutes, and from the Sync button, one at a time per user.
- **Recipients:** store who each email was sent to, so Claude can tell who the user wrote to (q128).
- **Retention:** cleanup of dependent turns and caches. Mail and chunks already expire 15 days after the mail arrived (`_start_mail_retention` in `main.py`).
- **Server-owned conversations:** the request sends `conv_id`; the server stores turns with their source IDs and builds prompt history itself.
- **Modes:** General Search, Job Search, Purchases, Commitments, timelines, comparisons, exhaustive lists with coverage checks.
- **Operations:** AWS/Atlas cost, OAuth consent and token expiry, memory and ONNX benchmarks, single-writer deploys, backups, `/status` count, `/emails/seed` wiping every user's accounts.

Before inviting real testers: record the Claude data-sharing decision and verify OAuth behaviour.

## 13. Completion checklist

- [x] Milestone 1: scope, filters, references, timestamp backfill, evaluation baseline.
- [x] Stage 0: ranking metrics, chunk-level check, comparison report.
- [x] Stage 1: full parsed bodies stored.
- [x] Stage 2: structural chunks for synced mail.
- [x] Stage 3: chunk embeddings reused and repairable; model comparison.
- [x] Stage 5: hybrid chunk retrieval, with added scores instead of rank fusion.
- [x] Stage 4: measured query rewriting techniques.
- [x] Stage 6: reranker chosen by measurement.
- [x] Stage 7: multi-email evidence within a size budget.
- [x] Stage 8: validated citations and abstention, with answer metrics.
