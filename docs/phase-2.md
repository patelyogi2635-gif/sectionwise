# Phase 2: Search and rules

**Goal:** for any question, code picks the right law by date and state, and the right section appears in the top 8. No language model is used in this phase.

| Input | Output |
|---|---|
| Indexed law from phase 1, scenarios with answers filled in by the user | `controllers/rules.py`, `controllers/retrieval.py`, a search preview endpoint, measured retrieval scores |

## You need first

- Phase 1 built and indexed. The user allowed phase 2 to start before the phase 1 gate is passed, because only the spot check results are still to be recorded.

The scenario answers are not needed to start. See the next section.

## Scenario answers

There is no outside reviewer for now.

- The user fills `expected_sections` for at least 25 scenarios from the official text and sets `reviewed_by` to "self".
- Claude Code never fills or suggests these answers.
- Scores from these scenarios are called "self-checked", never "reviewed", in the script output, the saved results and `docs/progress.md`.
- Build the code for tasks 2.1 to 2.7 first, with tests on fixtures. Then stop and ask the user for the answers. They are needed to set the threshold in 2.5, to run the evaluation in 2.7 and to compare setups in 2.8.

## Tasks

### 2.1 Rule engine

`controllers/rules.py`, pure functions only.

- Choose the penal law and the procedure law from the table in spec section 5. Return the choice, the reason, the dates used, and `needs_advocate`.
- Handle an exact date, a month, a year, a range and a missing date. If "June 2024" is known only as a month, it is before 1 July. If only "2024" is known, the result is unknown.
- Build the search filter: acts, states (`IN` and `GJ`), date and allowed statuses. Property questions use today's date unless the user gives a transaction date.
- With no offence date, or one too vague to decide, search IPC and BNS separately, each with its own filter, and interleave the results with BNS first. Label each result with its law and the dates it covers.
- With an older offence and no proceedings date, the procedure law is unknown, so search both CrPC and BNSS. With an offence on or after 1 July 2024 it is BNSS.
- Add the `text_as_of` warning for older offences.
- Return provisions that a rule forces into the results.
- Calculate deadlines only from reviewed rows. With none loaded yet, return unknown.

Tests: 30 June and 1 July 2024, offence before and proceedings after, offence across the date, month precision, year precision, future date rejected, missing dates.

### 2.2 Exact lookup

Parse "BNS 318", "section 318(4) of BNS", "IPC 420", "s. 41A CrPC", "sec 482" and Hindi or Gujarati words for section. Read MongoDB directly. With no act named, return every match and set `ask_which_act`. A number that does not exist returns "not found". It never returns a near number.

### 2.3 Hybrid search

- For each query, one vector pipeline and one text pipeline, 30 results each, with the same filter. Fuse them all in one `$rankFusion`, then group by section and keep the top 8.
- Embed up to three queries in one Voyage request. Code rejects a query that holds a name, date, amount or redaction mark. Section numbers go to exact lookup, not to the embedding.
- Timeout and retry. If embeddings are unavailable or at their limit, use text search and exact lookup only, and set a `text_only` flag. Never wait more than a few seconds for the limiter.

Tests: filter by date, state and status, `not_in_force` never returned, another variant never returned, grouping, merge order is stable, embedding timeout falls back to text search.

### 2.4 Linked sections

- Build links once from the parsed text: "subject to section", "as defined in section", "punishable under section", provisos and exceptions. Store them in `section_links`.
- After search, add linked provisions one step away, with a limit. Mark them as linked, so they do not count towards the top 8 score.
- Order: definition, punishment, exception, procedure.

### 2.5 Budget and weak results

- Fit full sections into the token budget as described in spec section 6.
- Define a weak result from score and agreement between vector and text search. Set the threshold from self-checked `dev` scenarios and store it in config. Build the code first and leave the threshold unset until the user has given the answers. Tick this task only when it is set. Retry once with a wider act filter: crime searches add the property acts, disputes add the criminal acts, buy and sell stay property only. The retry keeps the date, state and status filters.

### 2.6 Search preview endpoint

`POST /api/v1/admin/search-preview`, protected by `X-Admin-Key`.

Request: `query`, `offence_date`, `proceedings_date`, `mode`, `state`. Response: rule decision, filter used, top 8 with scores from each method, linked provisions, and time for each step. Set up the header in OpenAPI so Swagger shows an Authorize button.

### 2.7 Retrieval evaluation

`scripts/evaluate.py --step retrieval --split dev`:

- Score only scenarios with `reviewed_by` filled in. Label the scores "self-checked" when it is "self", and count the rest as "not checked". Report hit rate at 1, 3 and 8, mean reciprocal rank, and the count behind each number.
- List every miss with the expected section, its rank if any, and what came first.
- Save a dated JSON result in `evals/results/`.
- Remove names, dates and amounts from each scenario question by code before it is embedded. Section numbers go to exact lookup. Label these scores "raw everyday question", because live searches in phase 3 use rewritten legal queries. `CLAUDE.md` allows this for `scenarios.jsonl` only.
- Report "top 8" and "top 8 or linked" separately. The gate uses "top 8" only.
- Embed all scenario questions in a few batched requests and save the vectors in `evals/results/raw/`, so a repeat run needs no new requests.
- `--variant` chooses the index, so two setups can be compared on the same scenarios.

### 2.8 Compare, one change at a time

Give the user the commands to measure each setup on `dev`:

1. Text search only
2. Vectors only, `voyage-4`
3. Hybrid, `voyage-4`
4. Hybrid, `voyage-4-large`
5. Best so far plus linked sections
6. Best so far plus `search_context`, when enough contexts exist
7. Best so far plus the Voyage reranker, only if the gate is still missed

Record each result in `docs/progress.md`. Keep a technique only if it raises the score. If two setups tie, keep the simpler one.

Fix misses at their cause: wrong date filter, bad chunk, missing everyday words, or a wrong expected answer. For a wrong answer, show the user the scenario and let them check it against the official text. Do not propose the answer. Do not add rules for a single scenario.

## How you test this phase

1. `python -m pytest`
2. `uvicorn main:app --reload`, open `http://127.0.0.1:8000/docs`, press **Authorize** and enter your `ADMIN_API_KEY`.
3. Try `search-preview`:

| Query | Mode | Offence date | Expect |
|---|---|---|---|
| Someone tricked me into paying and disappeared | crime_info | 2024-08-10 | BNS chosen, a cheating section near the top |
| Same query | crime_info | 2024-06-10 | IPC chosen, the older cheating section near the top |
| section 482 | crime_info | none | Three matches: IPC, CrPC and BNSS, `ask_which_act` true |
| BNS 999 | crime_info | none | Not found |
| sale deed not registered | property_buy | none | Property sections only, no criminal sections |

4. When Claude Code asks for them, fill `expected_sections` in `evals/scenarios.jsonl` for at least 25 scenarios and set `reviewed_by` to "self". Then run `python -m scripts.evaluate --step retrieval --split dev`
5. When you are happy with dev, run once: `python -m scripts.evaluate --step retrieval --split holdout`

## Gate

- The expected section is in the top 8 for 95% or more of the self-checked scenarios, with at least 25 of them. Report the count, such as 38 of 40, and call it self-checked.
- All date rule tests pass.
- No result is out of force on the relevant date.
- Exact lookup is right for every section named in a scenario.
