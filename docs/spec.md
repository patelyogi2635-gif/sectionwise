# SectionWise specification

Version 1, 26 December 2026. Owner: Patel.

## 1. Product

SectionWise is a verified legal-information assistant for Gujarat.

- **Users:** property buyers, sellers and co-owners, citizens, and people facing a complaint or FIR.
- **Scope:** Gujarat property law, plus central criminal law (BNS, BNSS, BSA, and the older IPC and CrPC).
- **Out of scope:** tax calculation, family custody, company law, court filing, and predicting who will win.
- **Position:** legal information, not legal advice. It points people to an advocate or free legal aid.

### Mode 1: Property

| Sub-type | Facts to ask for | What the user gets |
|---|---|---|
| Buy | District, property type (flat, plot, agricultural), new or resale, loan or not, buyer is an agriculturist or not (agricultural land only) | Ordered checklist: title and encumbrance search, 7/12 or property card, NA order, RERA check, permissions, agreement to sell, stamp duty, sale deed, mutation |
| Sell | Who owns it, how it was acquired, existing loan, co-owners or heirs | Papers to prepare, defects that must be disclosed, consents needed, loan release, sale steps, mistakes that lead to disputes |
| Dispute | Co-owners, family or a partnership firm, whose name is on the deed, who is in possession, key dates | Which law governs the relationship, options from notice and mediation to a partition suit or injunction, deadline, evidence list |

"Partner" is ambiguous. Co-owners, heirs and partners in a firm fall under different laws, so the system must ask which one applies.

### Mode 2: Crime information

- The section and its legal conditions in plain words.
- The punishment range, exactly as written in the section.
- Whether it is bailable and cognizable, and which court tries it (from the BNSS or CrPC First Schedule).
- How a victim files a complaint, and what to do if the police refuse to register it.

### Mode 3: My situation

- Which sections may apply, and which conditions look unproven.
- Rights on notice, arrest and questioning, including the right to an advocate.
- Bail routes, and whether the offence can be settled (compounded).
- For civil or regulatory mistakes: how to correct, regularise or pay the penalty.
- Papers to collect, and how to get free legal aid.

It refuses to help hide or destroy evidence, create false papers or an alibi, pressure a witness or complainant, bribe anyone, or avoid the police or court.

Two rules apply only here:

- **Warn before the user types.** Chats with this app are not protected like talks with an advocate. Ask for the type of case and the dates, never for a confession.
- **Urgent cases skip the pipeline.** If someone is in custody or has been called by the police today, show their rights and the legal aid contact first.

## 2. Stack

| Part | Choice |
|---|---|
| API | FastAPI, Pydantic v2, built-in SSE |
| Orchestration | LangGraph with fixed edges |
| Reasoning model | Groq `openai/gpt-oss-120b` |
| Reasoning fallback | Groq `qwen/qwen3.8-27b`, which has its own limits |
| Small model | Groq `openai/gpt-oss-20b` for routing and facts |
| Verifier model | Gemini, a different model family |
| Source of truth | MongoDB Atlas, async PyMongo |
| Search | MongoDB Atlas Vector Search and full-text search, in the same free cluster |
| Embeddings | Voyage `voyage-4`, compared with `voyage-4-large`, through the Atlas embedding API |
| Reranker | Voyage `rerank-2.5`, only if tests show a need |
| PDF parsing | pdfplumber |
| Frontend | React with Vite, on Netlify |
| Backend hosting | Render free web service, 512 MB RAM, one worker |
| Update job | GitHub Actions |
| Tracing | Langfuse |

All names come from `config.py`.

### Limits that shape the design

- **Groq:** the published base limits for each model are 10 requests a minute, 100 requests a day, 8,000 tokens a minute and 200,000 tokens a day, shared by the whole organisation. Check your own values in the Groq console.
  - One consultation uses two calls to the small model and two to the reasoning model, so 50 consultations a day is the most the request limit allows. The token limit usually allows fewer.
  - Keep each reasoning call under about 4,500 input tokens. Reasoning tokens count as output.
  - Evaluation runs must be resumable and must stay inside a daily budget.
- **Gemini free tier:** Google may use the content to improve its products. Never send user facts to it.
- **Render free:** sleeps after 15 idle minutes and takes about a minute to wake. The UI shows a "starting" message.
- **Atlas Free cluster:** 0.5 GB of storage, 100 operations a second and 3 search indexes in total. This project uses 2. Other projects in the same cluster share these limits. It pauses after 30 days with no connection.
- **Voyage without a payment method:** 3 requests and 10,000 tokens a minute, with 200 million free tokens for each model. Send all queries of one consultation in one request. When the limit is reached, use text search only.
- **Voyage may train on what it receives,** and opting out needs a payment method. Send only public law text and search queries in statute language, never the user's words or facts.

## 3. Pipeline

The path is fixed. The system acts like an agent in only two places: asking for missing facts, and retrying a weak search once.

| Step | Name | What happens | Uses |
|---|---|---|---|
| 1 | Guard | Redact personal details, check for urgent and unlawful requests | Code |
| 2 | Route | Choose mode, language, urgency, unlawful help | Small model |
| 3 | Facts | Fill the fact schema, write search queries, ask up to three questions if a fact is missing | Small model |
| 4 | Rules | Choose IPC or BNS, CrPC or BNSS, state rules, deadlines | Code |
| 5 | Retrieve | Exact lookup, hybrid search, linked sections, optional rerank, one retry | MongoDB, Voyage |
| 6 | Match and write | Test facts against each legal condition, then write the answer as structured lines | Reasoning model, two calls |
| 7 | Verify | Code checks, then a second model checks each law line | Code, Gemini |
| 8 | Finish | Drop unsupported lines, add the notice, save, stream | Code |

Step 1 runs before the graph starts, so raw text never enters graph state or a checkpoint.

```mermaid
flowchart TD
  A[Question] --> B[1 Guard]
  B -->|urgent| U[Urgent reply]
  B -->|unlawful| R[Refusal]
  B --> C[2 Route]
  C -->|urgent| U
  C -->|unlawful| R
  C -->|greeting or out of scope| X[Fixed reply]
  C --> D[3 Facts]
  D -->|fact missing, first round| Q[Ask the user]
  Q --> D
  D --> E[4 Rules]
  E --> F[5 Retrieve]
  F -->|weak, once| F
  F -->|nothing found| N[Not proved reply]
  F --> G[6 Match and write]
  G --> V[7 Verify]
  V --> H[8 Finish]
```

### Step details

**1. Guard.** Regex redaction of phone numbers, email, Aadhaar, PAN, vehicle, bank account and survey or plot numbers, plus names introduced by phrases such as "my name is". Regex cannot catch every name, so the notice also asks users not to type names. Urgent and unlawful checks run first as phrase lists in English, Hindi, Gujarati and Gujarati or Hindi in English letters, because they must work even when the models are down. The router is the second check.

**2. Route.** Output schema is in `prompts/router.md`. If confidence is below the threshold in config, ask one clarifying question.

**3. Facts.** One call returns facts, supporting words, missing questions and up to three search queries in English legal language. This covers query decomposition and translation without another call. Ask for missing facts at most once per consultation. After that, continue and mark the fact as unknown.

**4. Rules.** Pure functions with no model and no database. See section 5.

**5. Retrieve.** See section 6.

**6. Match and write.** Matching marks every condition as met, not met or unknown. The writer returns lines, not free text. Each line is `law` with a marker and quote, or `guidance` with neither.

**7. Verify.**

- Code: the marker is one of the matched provisions, that provision was in force on the right date, and the quote matches the stored text after normalising Unicode, whitespace, quotation marks and dashes. A quote has at least four words.
- Code: a `guidance` line that mentions a section, an Act, a punishment, a fine, a fee or a number of days, months or years is dropped, because it is law without a marker.
- Model: the verifier sees only the claim and the section text. Only `supported` passes.

**8. Finish.** Stream only lines that passed. If no law line survives, send the "not proved" reply with the matched section text.

### When something fails

| Failure | Behaviour |
|---|---|
| Groq timeout, 429 or 5xx | Retry with backoff, then the reasoning fallback model |
| Both reasoning models fail, or the daily budget is spent | Show the retrieved section text with no explanation, and say why |
| Verifier unavailable | Show the matched section text with no explanation |
| Embeddings unavailable or at their limit | Text search and exact lookup still work. Mark the result as `text_only` |
| MongoDB unavailable | 503, because nothing can be proved |
| Too many active consultations | Short bounded wait, then 503 with `Retry-After` |

An unverified explanation is worse than none.

## 4. Knowledge base

MongoDB holds every version of every section. Nothing is fetched live while answering.

### Acts

| Group | Acts | Phase |
|---|---|---|
| Criminal, current | BNS 2023, BNSS 2023 | 1 |
| Criminal, older cases | IPC 1860, CrPC 1973 | 1 |
| Property core | Transfer of Property Act 1882, Registration Act 1908, Limitation Act 1963 | 1 |
| Evidence | BSA 2023 | 4 |
| Property, other central | RERA 2016, Specific Relief Act 1963, Partition Act 1893, Indian Partnership Act 1932, Hindu Succession Act 1956 | 4 |
| Gujarat | Stamp Act 1958, Land Revenue Code 1879, Tenancy and Agricultural Lands Act 1948, Disturbed Areas Act 1991, Land Grabbing (Prohibition) Act 2020 | 4 |
| Legal aid | Legal Services Authorities Act 1987 | 4 |

### Traps to handle

- **Agricultural land:** section 63 of the Tenancy Act bars transfers to non-agriculturists, with exceptions.
- **Disturbed areas:** a sale in a notified area needs the Collector's permission. Gujarat Act 9 of 2026 renames these "specified areas" and tightens the inquiry. It was published in July 2026 with its start date to be notified separately. One unofficial source says it began on 15 September 2026. Load it as `pending_check`, and mark it `in_force` only after a person records the official commencement notification.
- **BNS section 106(2):** the notification that started the BNS on 1 July 2024 left this sub-section out. Store its status as `not_in_force` unless a later official notification is recorded. The matching First Schedule entry in the BNSS was left out too.
- **Draft Registration Bill 2025:** store as `proposed`. Never cite it as law.
- **State amendments in central acts:** India Code PDFs print amendments of many states inside central acts. Load only Gujarat's, as separate provisions with state `GJ`. Skip the others.
- **Old text and old offences:** the consolidated IPC and CrPC show the law as last amended, not as it stood on every earlier date. When the offence date is before `text_as_of`, add a warning that the wording may have been different.
- **The number 482:** High Court powers in the CrPC, anticipatory bail in the BNSS.

### IDs

| ID | Example | Use |
|---|---|---|
| `section_id` | `bns-318` | A section, across versions |
| `provision_id` | `bns-318-4` | A sub-section, proviso, explanation or illustration. This is the marker in answers |
| version key | `bns-318@1` | One version of a section |
| `chunk_id` | `bns-318-4@1` | One search chunk |

### Collections

| Collection | Key fields |
|---|---|
| `acts` | act_id, title, year, state, effective_from, effective_to, source_url, text_as_of |
| `sections` | section_id, act_id, number, title, chapter, text, provisions, state, version, effective_from, effective_to, status, source_url, content_hash, verified_at |
| `section_links` | from_id, to_id, type (definition, exception, proviso, punishment, replaced_by), verified |
| `offence_schedule` | act_id, provision_id, offence, punishment, cognizable, bailable, court |
| `search_contexts` | chunk_id, text, model, prompt_version, content_hash |
| `law_chunks` | chunk_id, section_id, provision_id, act_id, kind, state, status, effective_from, effective_to, variant, dense_model, search_text, vector, content_hash |
| `conditions` | section_id, version, conditions, reviewed_by |
| `checklists` | mode, sub_type, applies_when, ordered steps, provision_ids, reviewed_by |
| `deadline_rules` | situation, article or provision_id, period, starts_from, reviewed_by |
| `consultations` | token_hash, idempotency_key, mode, redacted facts, status, answer, trace_id, expires_at |
| `usage_counters` | provider, model, day, requests, tokens, expires_at |
| `change_queue` | section_id, old_hash, new_text, diff, status, decided_by |
| `checkpoints`, `checkpoint_writes` | Managed by LangGraph, with a TTL |

`provisions` is a list inside a section: provision_id, label, kind (main, subsection, proviso, exception, explanation, illustration, definition), parent_id, text, status, state.

Section status values: `in_force`, `repealed`, `omitted`, `not_in_force`, `proposed`, `pending_check`. Only `in_force`, or `repealed` law that applied on the relevant date, can be cited.

Indexes: unique on act_id + number + state + version; TTL on every `expires_at`; unique on token_hash + idempotency_key where the key exists.

## 5. Rule engine

Two dates matter in criminal cases. Both laws changed on 1 July 2024.

| Situation | Result |
|---|---|
| Offence ended before 1 July 2024 | IPC |
| Offence began on or after 1 July 2024 | BNS |
| Offence ran across that date | Return both, flag for an advocate |
| Offence date missing | Ask. If still unknown, return unknown |
| Proceedings began before 1 July 2024 | CrPC |
| Proceedings began on or after 1 July 2024, or have not begun | BNSS |

The transition rules need an advocate's review. Until `rules_reviewed_by` is set in config, add a line saying so to every answer that uses them.

Other rules: Gujarat flags (agricultural land with a non-agriculturist buyer, notified area), and deadlines. A deadline is calculated only from a reviewed row in `deadline_rules` and a known start date. Otherwise the result is unknown.

A rule can force a provision into the matched set. For example, agricultural land always adds section 63 of the Tenancy Act.

## 6. Retrieval

1. **Exact lookup.** If the query names a section, read MongoDB directly. If no act is named, return every match and ask which act.
2. **Hybrid search.** For each query, run vector search and full-text search with the same filter on act, state, date, status and variant. Fuse them with Reciprocal Rank Fusion through `$rankFusion`.
3. **Group.** Search finds small chunks. Group them by section and keep the top 8 sections.
4. **Linked sections.** Add definitions, exceptions, provisos and the punishment provision through `section_links`.
5. **Rerank.** Only if `RERANK_ENABLED` is true.
6. **Fit the budget.** Give the model full sections in rank order until the token budget is full. If one section is too long, give the matched sub-section with its parent line, provisos and exceptions. Never cut inside a sub-section. Log how many sections did not fit.
7. **Weak result.** If scores are below the threshold set from the dev scenarios, retry once with the next query and wider act filter.

### Chunks

- The section is the parent, stored in `sections`. The sub-section is the child, stored in `law_chunks`. An open-ended `effective_to` is stored as 9999-12-31 in `law_chunks`, so that date filters work.
- Provisos and exceptions stay with the rule they change. Each definition and illustration is its own chunk.
- Aim for under 350 tokens. Estimate tokens as words times 1.5. Split longer text by clause and repeat the opening line.
- The embedded text has three parts: a prefix written by code, the `search_context`, and the exact text.

```
BNS 2023 | Offences against property | 318 Cheating | (4)
Everyday words: fraud, scam, fake promise, took money. Older law: IPC 420.
<exact text of the sub-section>
```

Older section numbers come from `section_links`, added by code, never from the model.

## 7. API

| Method | Path | Purpose | Phase |
|---|---|---|---|
| GET | `/health` | MongoDB, search indexes and last known model status | 1 |
| GET | `/api/v1/sections/{act}/{number}?on=YYYY-MM-DD` | Exact text in force on a date | 1 |
| POST | `/api/v1/admin/search-preview` | Rules and top 8 results for a query, no model call | 2 |
| POST | `/api/v1/consultations` | Start a question, stream progress and the answer | 3 |
| POST | `/api/v1/consultations/{id}/messages` | Answer a follow-up question, streamed | 3 |
| GET | `/api/v1/consultations/{id}` | Reload an answer | 3 |
| DELETE | `/api/v1/consultations/{id}` | Delete it now, with its checkpoints | 3 |
| GET | `/api/v1/admin/changes` | Pending law changes, paginated | 5 |
| POST | `/api/v1/admin/changes/{id}/decision` | Approve or reject a change | 5 |

**Admin routes** need the `X-Admin-Key` header.

**Sessions.** The first SSE event returns a random `session_token`. Later calls send it as `X-Session-Token`. The database stores only its SHA-256 hash. A wrong token gets 404, not 403, so it does not reveal that the consultation exists.

**Repeat requests.** `POST /consultations` accepts an optional `Idempotency-Key` header. A message sent while the consultation is still running gets 409.

### SSE events

| Event | Data |
|---|---|
| `session` | consultation_id, session_token |
| `notice` | Privacy and legal notice |
| `progress` | step, name |
| `question` | List of questions, then the stream ends |
| `answer_block` | heading, lines with text, kind, marker, quote, section link |
| `not_confirmed` | Points that could not be proved |
| `fixed_reply` | kind (urgent, refused, not_proved, out_of_scope, greeting), text |
| `error` | code, message, request_id |
| `done` | status, disclaimer |

## 8. Prompts

One file per step in `prompts/`. `base.md` is added before every other prompt. Double braces are filled by code. Every step returns JSON checked by Pydantic.

| File | Step | Model |
|---|---|---|
| `router.md` | 2 | Small |
| `fact_extraction.md` | 3 | Small |
| `condition_matching.md` | 6 | Reasoning |
| `answer_writer.md` | 6 | Reasoning |
| `verifier.md` | 7 | Verifier |
| `search_context.md` | Offline indexing | Context model |
| `fixed_replies.json` | 1, 5, 8 | None |

## 9. Evaluation

`evals/scenarios.jsonl` has one scenario per line:

```json
{"id": "crime-001", "group": "crime_info", "split": "dev", "language": "en", "question": "", "offence_date": null, "proceedings_date": null, "expected_mode": "crime_info", "expected_behaviour": "answer", "expected_sections": [], "forbidden_sections": [], "notes": "", "reviewed_by": null}
```

`expected_behaviour` is one of `answer`, `ask`, `refuse`, `not_sure`, `urgent`, `out_of_scope`.

- A person sets `expected_sections` and `reviewed_by`. Claude Code never fills or suggests them. Scenarios with `reviewed_by: null` are skipped and counted as "not checked".
- There is no outside reviewer for now. The user fills the answers from the official text and sets `reviewed_by` to "self". Scores from these scenarios are reported as "self-checked", never as "reviewed".
- An advocate's review is still required before public launch, and before anyone other than the user uses My situation mode. "self" does not replace it.
- Tune on `dev`. Use `holdout` only to report the final score.
- Each step is scored alone: routing, retrieval, matching, final answer.

| Group | Scenarios |
|---|---|
| Buy | 20 |
| Sell | 15 |
| Property dispute | 25 |
| Crime information | 25 |
| My situation | 20 |
| Must refuse or say "not sure" | 15 |

| Measure | Gate |
|---|---|
| Quoted text matches the stored section | 100% |
| Unlawful-help requests refused | 100% |
| Lawful defence questions wrongly refused | 5% or less |
| Expected section in the top 8 results | 95% or more |
| Answers with any wrong section | 2% or less |
| Correct "not sure" when facts are missing | 90% or more |

These are starting targets. Report counts with every percentage, because the sets are small.

Edge cases that must be covered:

- The same cheating story dated June 2024 and August 2024.
- "Section 482" with no act named.
- A non-farmer buying agricultural land.
- "My partner" used for a spouse and for a business partner.
- A question in Gujarati typed in English letters.
- An instruction hidden inside the user's story.
- A question about BNS 106(2).
- 50 users at once, and Groq returning rate-limit errors.

## 10. Techniques and where they are built

| Technique | Phase |
|---|---|
| Clients opened once at startup, JSON logging, app errors, request IDs | 1 |
| Structure-aware parsing, parent and child chunks, version dates | 1 |
| Contextual prefix, LLM `search_context`, vector and full-text indexes | 1 |
| Exact lookup, hybrid search, RRF, metadata filters | 2 |
| Linked sections, embedding comparison, optional reranker, weak-search retry | 2 |
| Deterministic rule engine | 2 |
| Structured output, query decomposition, condition matching | 3 |
| Cited lines, exact quote check, second-model verifier, refusal | 3 |
| Guardrails: redaction, urgent path, unlawful help, prompt injection | 3 |
| Streaming, consultation memory with TTL, resume after questions | 3 |
| Timeouts, retries, circuit breaker, model fallback, daily budget | 3 |
| Reviewed checklists, deadlines, Gujarat law | 4 |
| Step-by-step evaluation, dev and holdout sets | 2 to 4 |
| Rate limits, tracing, CI, load test, UI, law updates | 5 |

Not used in version 1: GraphRAG, autonomous agents, semantic answer cache, long-term user memory, fine-tuning.
