# Sherlock: 30-day email RAG, stage by stage

Date: 2026-11-16  
Status: Milestone 1 (PR #15) and Stages 0–8 done. Next: the [deferred work](#deferred-non-rag-work).

## Purpose

**Ask about your last 14 days of email** (30 days until 2026-12-25).

Sherlock has two goals: learn advanced RAG by building it, and ship it as a product. The work goes through the RAG pipeline one stage at a time. Each stage is upgraded, measured against the evaluation set, and kept only if the numbers hold or improve. Work that isn't part of the RAG pipeline (refresh UI, retention, conversation storage, extra modes, hosting checks) is deferred; see [Deferred](#deferred-non-rag-work).

Concrete tasks are in `IMPLEMENTATION-RAG-30-DAY-ASSISTANT.md`. This plan supersedes the full-history assumptions in `PLAN-RAG.md`.

## Rules every stage keeps

- **Scope:** every email read goes through `eligible_filter()`: owner, connected accounts, and the rolling 30 × 24-hour window on Gmail `internalDate`. Model output can never widen it. (Done in Milestone 1.)
- **Hard filters stay hard:** filter chips and explicit dates; an inferred sender only boosts ranking.
- **Measure before and after:** every stage records eval results in `backend/evals/results/`. Tune on the `dev` split only; `heldout` is for reporting.
- **No silent truncation:** no caps that drop mail, chunks, or evidence without saying so.
- **Reuse embeddings:** re-embed only new or changed content, or a deliberate model/chunker version change.
- **Cite or abstain:** factual claims cite eligible emails; missing evidence produces a clarification or "not found", never a guess.
- **Keep it simple:** one process, MongoDB, NumPy scoring. A vector database or new service needs a measured reason.

## The pipeline

```text
Gmail sync
  -> 1 parse (MIME/HTML -> clean text)
  -> 2 chunk
  -> 3 embed + index (MongoDB emails + email_chunks)

Question (+ conversation context)
  -> 4 query understanding (intent, filters, rewrite)
  -> 5 retrieve (dense + BM25 -> rank fusion)
  -> 6 rerank
  -> 7 assemble context
  -> 8 generate + cite

0 evaluation measures every stage
```

## Stages

| # | Stage | Now | Target |
| --- | --- | --- | --- |
| 0 | Evaluation | Pass/fail per question on 30 questions | Recall@k, MRR, nDCG; per-stage diagnostics; answer and citation scores at Stage 8 |
| 1 | Parsing | First 2,000 characters of the body, deleted before storage | Full body from nested MIME and HTML, structure and reply attribution kept |
| 2 | Chunking | None for synced mail; fixed 480-character windows for seed data only | Structural, token-limited chunks with offsets and a context header |
| 3 | Embedding and indexing | MiniLM; one vector for the subject, one for the first 1,000 characters | One vector per chunk, reused when unchanged; model comparison |
| 4 | Query understanding | Claude extracts intent, filters, sender, date hint | Standalone rewrite for follow-ups, multi-query, HyDE, each measured |
| 5 | Retrieval | Vector + BM25 over email previews, keyword and sender boosts | Hybrid search over all in-scope chunks with reciprocal-rank fusion |
| 6 | Reranking | Claude rerank, with a fallback when there's no key | Local cross-encoder compared with Claude and with no reranker; diversity |
| 7 | Context assembly | One email only: body fetched live from Gmail, trimmed by a sliding-window passage picker to 8,000 characters | Evidence from several emails, neighbour expansion, merged spans, deduplicated quotes, token budget |
| 8 | Generation | Claude answer, no citations | Structured answer with validated `S1`-style citations, abstention |

## Order

0 → 1 → 2 → 3 → 5 → 4 → 6 → 7 → 8.

- **Stage 0 first:** pass/fail can't show small gains, so every later stage needs ranking metrics to be judged.
- **Stages 1–3 next:** they're the biggest gap. Search can't find what was never stored or embedded (eval questions q11–q14).
- **Stage 5 before 4:** query tricks are easier to judge once retrieval runs over full chunks.
- **Stage 8 last:** citations need stable source spans from Stages 2 and 7.

Each stage is one or more small PRs. A stage is done when its tasks are complete, the scope tests still pass, and before/after eval results are committed.

## Evaluation

The evaluation set is synthetic: `backend/evals/emails.json` (61 emails, 2 accounts; 43 until Stage 6) and `backend/evals/questions.jsonl` (161 questions, 85 dev / 76 heldout; 149 until Stage 8, 140 until Stage 7, 110 until Stage 6, 90 until Stage 4, 35 until Stage 3). The harness runs the real sync and chat code against fake Gmail and an in-memory MongoDB. `evals.run_retrieval_eval` uses real MiniLM and simulated intent with no Claude calls. `evals.run_facts_eval` asks real Claude, which also writes the answers, and checks their sources (until December 2026 this was `--live --replies` of the first one).

Each run reports pass/fail on the top 5, recall@5/@10, MRR and nDCG@10 on the top 10, whether expected facts reach the top 3 chunks of the right email and the prompt sent to Claude, and latency. `evals.compare_results` diffs two runs.

Results so far: 11/30 passed before Milestone 1, 21/30 after it, with zero out-of-window results. Stage 0 baseline on 35 questions: 24/35 passed, MRR 0.736, nDCG@10 0.801, facts 20/25. The fact misses are all past the 2,000-character body cut; the failing searches mostly have the right email at rank 2–4. After Stage 1 (full parsed bodies): 26/35, MRR 0.788, nDCG@10 0.842, facts 24/25. After Stage 2 (structural chunks): facts 25/25, the rest unchanged until Stage 5 searches chunks. Facts that reach the prompt, measured since 2026-12-23: 16/25. The nine misses are the nine questions that pick the wrong email. Stage 3 added 55 reworded questions, which made the baseline 65/90, MRR 0.786, nDCG@10 0.825, facts that reach the prompt 52/77. After Stage 5 (search over chunks): 70/90, MRR 0.838, nDCG@10 0.866, facts 57/75. With Gemini, Stage 5 went from 72/90 to 77/90. After Stage 4, with Claude Haiku 5.5: 84/90, and 101 to 105 of all 110 across runs. After Stage 6: 132 of 140. After Stage 7, facts that reach the prompt went from 115 to all 123, and 133 of 135 written replies are right. After Stage 8: 130 of 132 answers are right and all 132 cite a right email, and all 15 replies to questions without an answer say so.

The set grows with each stage: HTML-only and deep-body facts for Stages 1–2, paraphrased questions for Stage 3 (55 added), follow-ups for Stage 4 (20 added), longer conversations for Stage 6 (30 added), questions that need two emails for Stage 7 (9 added), and questions that sound answerable but aren't for Stage 8 (12 added). Even 161 questions can't settle small gaps, so check the uncertainty before picking a winner.

## Open decisions

- **LangChain:** use it for embeddings and structured calls, or call `sentence-transformers` and Claude directly. Direct calls show each step more clearly and add no dependency.
- ~~**Embedding model**~~ MiniLM, decided in Stage 5: BGE-small's lead was mostly within chance, and it takes about 1.8 times as long to encode.
- ~~**Reranker**~~ Claude, decided 2026-12-24 by Stage 6 measurements. The local cross-encoder put the right email first for 90 of 122 questions, or 98 with the search score added; Claude for 117.
- **Storage:** full bodies plus one vector per chunk need more Atlas space; check the tier before Stage 1 ships.

## Deferred non-RAG work

Picked up after the RAG stages, or sooner if a stage depends on it:

- ~~**Page-open reconciliation**~~ Done 2026-12-24 as a background sync, every 10 minutes while the user is signed in.
- **Retention:** cleanup of dependent turns. Mail and chunks already expire after 15 days.
- **Server-owned conversations:** the server stores turns and builds prompt history; client text never enters a prompt.
- **Modes:** General Search, Job Search, Purchases, Commitments, timelines, comparisons, exhaustive lists.
- **Operations:** AWS and Atlas cost check, OAuth consent and token expiry, memory and ONNX benchmarks, single-writer deploys, backups.

**Before inviting real testers:** record the Claude data-sharing decision (the app sends email content to Claude) and verify OAuth behaviour.

## References

- [Google OAuth expiration](https://developers.google.com/identity/protocols/oauth2)
- [Restricted-scope verification and exceptions](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification)
- [Anthropic Commercial Terms](https://www.anthropic.com/legal/commercial-terms)
