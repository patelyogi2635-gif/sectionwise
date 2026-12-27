# Phase 1: Law data

**Goal:** seven acts stored as exact, versioned sections in MongoDB, searchable in the same cluster, and readable through the API.

| Input | Output |
|---|---|
| Official PDFs in `data/raw/`, `data/sources.json`, `data/section_mapping.json` | `sections`, `section_links`, `offence_schedule`, `search_contexts` and `law_chunks` in MongoDB, two search indexes, a working `/health` and sections endpoint |

**Acts:** bns, bnss, ipc, crpc, tpa, registration, limitation.

## You need first

- `.env` with MongoDB, a Voyage key and an admin key. The cluster must have room for 2 more search indexes.
- The seven PDFs in `data/raw/`, named as in `data/sources.json`, with `source_url`, `downloaded_on` and `text_as_of` filled in.
- A Gemini key only for task 1.8.

## Tasks

### 1.1 Project base

- `config.py`: settings for every name in `.env.example`, one cached `get_settings()`. Fail at startup with a clear message when a required value is missing. Groq, Gemini and Langfuse keys are optional here. The function that needs one raises a clear error when it is missing.
- `core/logger.py`: structlog JSON output, request ID bound with context variables, a processor that drops keys such as `question`, `facts`, `token`, `uri` and `key`.
- `core/errors.py`: `ErrorCode` enum, `app_error()`, handlers for `HTTPException`, validation errors and unexpected errors. All return `{"code", "message", "request_id"}`.
- `core/clients.py`: open and close `AsyncMongoClient` and one shared `httpx.AsyncClient`, with pool limits and timeouts.
- `main.py`: lifespan, request ID middleware, CORS from config, `/health`. The health check has a short timeout, reports whether the search indexes are ready, and returns 503 if MongoDB is down.
- `.github/workflows/ci.yml`: install, ruff, pytest on every push. No secrets.

Tests: missing setting, health with MongoDB up and down and with an index still building, error shape, secrets never appear in a log line.

### 1.2 Schemas and storage

- `models/section.py`: act, section, provision, link, chunk, schedule row, status and kind enums.
- `controllers/store.py`: create indexes, upsert a section version, fetch a section on a date, list by act with pagination. Upserts are safe to run twice.

Tests: date lookup on the first day, last day and day outside a version; loading twice creates no duplicate; status `not_in_force` is respected at provision level.

### 1.3 PDF reading

In `controllers/ingestion.py`, using pdfplumber.

- Read characters with font size and position. Remove running headers, page numbers and the contents pages. Keep the contents list as a check.
- Separate footnotes by position and size. Store amendment notes from footnotes, but never mix them into the section text.
- Join words split across lines and pages.
- If a PDF has no text layer, stop with a clear error. Do not guess and do not use OCR without asking.

### 1.4 Section tree

- Detect chapter, section number and title, sub-section, clause, proviso, explanation, exception, illustration and definition with plain rules.
- Handle numbers with letters, omitted sections, text in square brackets from amendments, and clause letters that look like sub-section numbers.
- Skip state amendments of other states. Load Gujarat's as separate provisions with state `GJ`.
- Every provision knows its parent. A proviso or exception belongs to the rule it changes.
- Apply `status_overrides` from `data/sources.json`.
- Write the result to `data/parsed/{act_id}.json` so changes can be reviewed in Git.

Tests use small invented statute samples in `tests/fixtures/`, one for each pattern. Never paste remembered law text into a fixture.

### 1.5 First Schedule

Extract the BNSS First Schedule and the CrPC First Schedule as tables into `offence_schedule`: provision, offence, punishment, cognizable, bailable, court. Rows continue across pages. A row that cannot be parsed goes to the report. It is never guessed.

### 1.6 Checks and loading

`scripts/load_law.py`:

- `--act bns --check`: parse and print a report without a database. The report shows section count against the contents page, missing and repeated numbers, very short and very long sections, unmatched brackets, and unparsed schedule rows.
- `--act bns`: load into MongoDB. Refuse if a section number is missing.
- `--all`
- `--sample 40`: write `data/reports/spot_check.csv` with 40 sections spread across the acts, with source page numbers, and an empty `matches_official` column for a person to fill.

Also load `data/section_mapping.json` into `section_links`, keeping `verified`.

### 1.7 Chunks and index

`controllers/llm.py` starts here with one embedding function: timeout, retry, the Voyage limiter, a daily token counter, and fake mode that returns fixed vectors.

- Chunk as described in spec section 6. Each chunk gets a prefix and a stable ID.
- `controllers/indexing.py`: write chunks to `law_chunks` as described in spec section 4, and create the two search indexes. The vector index has filter fields for variant, act_id, state, status, kind and both dates. The text index uses the English analyser on `search_text` and exact-match types for the same filters.
- Embed with Voyage in batches that stay under 3 requests and 9,000 tokens a minute. Save after every batch and skip chunks whose hash, variant and model have not changed, so the build can stop and continue. The first full build can take a few hours.
- Upsert by `chunk_id` + `variant` + `dense_model`, so running twice changes nothing. Remove chunks whose section version no longer exists.
- Variants live side by side in one collection. Search reads only the variant and model set in config, so a half-built variant never affects answers. `--delete-variant` removes one that lost the comparison.
- `scripts/build_index.py`: `--variant prefix` builds the index with the code prefix only.

Tests: no chunk crosses a section, no proviso is separated from its rule, long text splits by clause with the opening line repeated, chunk text equals stored text exactly, a build stopped halfway continues without repeating finished batches, the limiter holds at 3 requests a minute.

### 1.8 Search context

- `controllers/llm.py`: add one Gemini function for JSON output, timeout, retry, daily counter in `usage_counters`, and fake mode.
- `scripts/build_index.py --contexts --limit N`: one request per section, using `prompts/search_context.md`. Save to `search_contexts`. Skip chunks whose content hash and prompt version have not changed, so it can stop and continue on another day.
- Reject a context that has a digit, is over 80 tokens or has an unknown chunk ID.
- Order: BNS, TPA, Registration, BNSS, then the rest.
- `--variant context`: embeds prefix, context and text as a second variant in the same collection. Used in phase 2.

This can take several days on free limits. It does not block the phase.

### 1.9 Sections endpoint

`GET /api/v1/sections/{act}/{number}?on=YYYY-MM-DD` returns the text in force on that date, with provisions, source link, `text_as_of`, status and any warning. The default date is today in India. A section with no version in force on the date returns 404 with a clear code.

### 1.10 First scenarios

Create `evals/scenarios.jsonl` with 40 draft questions: 25 crime information, 15 mixed property, "not sure" and refusal cases. Fill the question, language, dates, group, split and expected behaviour. Leave `expected_sections` empty and `reviewed_by` null. Include every edge case in spec section 9 that these acts cover.

## How you test this phase

Run in the VS Code terminal with the virtual environment active.

1. Tests: `python -m pytest`
2. Check one act without a database: `python -m scripts.load_law --act bns --check`. Expect 358 sections and no missing numbers.
3. Check the others the same way, then load everything: `python -m scripts.load_law --all`
4. Build the index: `python -m scripts.build_index --variant prefix`. Expect the number of embedded chunks to match the number of chunks made from `sections`, and both indexes to be ready. If it stops at a limit, run it again.
5. Start the server: `uvicorn main:app --reload`
6. Open `http://127.0.0.1:8000/health`. Expect MongoDB up and both search indexes ready.
7. Open Swagger at `http://127.0.0.1:8000/docs` and try the sections endpoint:

| Act | Number | On | Expect |
|---|---|---|---|
| bns | 318 | 2024-08-01 | Section text with sub-sections |
| bns | 318 | 2024-06-01 | 404, not in force yet |
| ipc | 420 | 2024-06-01 | Section text |
| crpc | 482 | 2024-06-01 | High Court powers |
| bnss | 482 | 2024-08-01 | Anticipatory bail |
| bns | 106 | 2024-08-01 | Sub-section (2) marked not in force |

8. Make the spot-check file: `python -m scripts.load_law --sample 40`. Compare all 40 with the official PDFs by eye.
9. Start the search context. Set `LLM_MODE=live` in `.env`, then run `python -m scripts.build_index --contexts --limit 20`. Read the 20 results before running more. Set `LLM_MODE=fake` again when you finish.

## Gate

- All 40 spot-checked sections match the official text.
- No missing section number in any of the seven acts.
- Every chunk made from `sections` has a vector, and both search indexes are ready.
- Every row in the table above gives the expected result.
- The rows in `data/section_mapping.json` are checked against the official text and marked `verified`.
- The 40 draft scenarios are with a reviewer.
