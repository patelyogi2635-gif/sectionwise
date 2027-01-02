# SectionWise

A citation-verified legal-information assistant for Gujarat, India. A user describes a property plan, a crime they want to understand, or trouble they are in. The system returns the sections that may apply, the lawful next steps and the papers to collect. Every legal statement links to exact section text. When it cannot prove an answer, it says so.

It gives legal information, not legal advice, and never claims to be a lawyer.

## Read before you work

- `docs/spec.md`: product, architecture, data model, API. Read it at the start of every phase.
- `docs/phase-N.md`: the tasks and gates for the current phase. Build only what this file lists.
- `docs/progress.md`: what is done, what was decided, what is blocked. Read it first in every session and update it after every task.

If two files disagree, the order of authority is: the user's message, this file, the phase file, `docs/spec.md`. Tell the user about the conflict.

## Who does what

The user does these. Never do them yourself, and never offer to:

- All Git and GitHub work: init, add, commit, branch, tag, push, pull requests.
- Creating the virtual environment and installing packages (`pip`, `npm install`).
- Running the server, and any command that calls a live service (MongoDB, Voyage, Groq, Gemini).
- Downloading the official PDFs into `data/raw/`.
- Deciding the correct legal answer for a test scenario.

You do these:

- Write code, tests and docs.
- Run `python -m pytest` and `python -m ruff check .`. Tests never use the network or real keys.
- When a package is needed, add an exact version to `requirements.txt`, then give the user the install command and wait.
- When a live command is needed, give the user the exact command and the output to expect.

The user works in Windows PowerShell inside VS Code. Give commands that work there.

## Rules that must never break

1. **No law from model memory.** Never write a section number, punishment, deadline, fee or case name into code, prompts, tests or data from your own knowledge. It comes from the official text in `data/`, from the spec, or from the user. If it is missing, leave it null and tell the user.
2. **Official text is never altered.** No LLM touches `sections.text`. Parsing is plain Python.
3. **`search_context` is for search only.** It is never shown, quoted, or sent to the matching, answer or verifier steps.
4. **Only verified law reaches the user.** A law sentence needs a valid marker, an exact quote match and a `supported` verdict. Otherwise it is removed, not reworded.
5. **Raw user text is never stored or logged.** Redact first. MongoDB, checkpoints, logs, traces, Groq, Gemini and Voyage never receive unredacted text.
6. **User facts never go to Gemini or Voyage.** Their free tiers may use the content for training. Gemini receives only a claim about the law and the section text, or public law text when building `search_context`. Voyage receives only public law text and search queries written in statute language, checked by code to hold no names, dates, amounts or redaction marks.
   - One exception, for `evals/scenarios.jsonl` only, because its questions are invented: `scripts/evaluate.py` may send them to Voyage in everyday words, after code removes names, dates and amounts. Their scores are labelled "raw everyday question". This never applies to a question from a real user.
7. **Unlawful help is refused**: hiding or destroying evidence, false papers, false alibi, pressuring a witness or complainant, bribery, avoiding police or court. Questions about defence, bail, rights, settlement and correcting a mistake are lawful and must be answered.
8. **Urgent cases skip the pipeline** and show rights and the legal aid contact first.
9. **Model names, limits and thresholds live in `config.py`**, read from the environment. Never hardcode them.
10. **Never weaken a test, gate or expected answer to make it pass.** If a gate fails, report the number and the failing cases.

## Folder layout

```
main.py                 app, lifespan, routers, exception handlers, /health
config.py               Pydantic settings, one cached get_settings()
core/
  clients.py            open and close MongoDB, Groq, Gemini and HTTP clients
  logger.py             structlog JSON setup, request ID binding
  errors.py             ErrorCode enum, app_error(), exception handlers
routers/                routes only: validate, call a controller, return
  sections.py
  admin.py
  consultations.py
controllers/            all logic
  store.py              every MongoDB read and write
  ingestion.py          PDF parsing, section tree, chunks
  indexing.py           search_context, embeddings, search chunks and indexes
  retrieval.py          exact lookup, hybrid search, linked sections, rerank
  rules.py              pure functions for dates, state and deadlines
  guardrails.py         redaction, urgent check, unlawful-help check
  llm.py                model calls, limits, retries, circuit breaker, fake mode
  verifier.py           code checks, then model check
  pipeline.py           LangGraph wiring
  updates.py            law change detection and approval
models/
  section.py            law, chunk and search schemas
  consultation.py       request, state, answer and event schemas
prompts/                one file per prompt, loaded once at startup
scripts/                command-line entry points, thin wrappers over controllers
evals/                  scenarios.jsonl, results/
tests/                  mirrors controllers/ and routers/
frontend/               phase 5
```

Create a file only when its phase needs it. Do not add other folders or layers without asking.

## Code style

- Functions only. The only classes allowed are Pydantic models, Pydantic settings and enums.
- For app errors, use `raise app_error(ErrorCode.X, ...)`, which returns an `HTTPException`. Do not create exception classes.
- No comments. No module docstring at the top of a file.
- Function docstrings use Args / Returns / Raises. Important functions get a full one, small helpers get one line.
- Every router file has `router = APIRouter()`. Prefix and tags are set in `main.py`.
- Type hints on every function. Keep functions short and single-purpose.
- Routers hold no logic and no database calls. Only `controllers/store.py` talks to MongoDB. Only `controllers/llm.py` calls a model.
- When you change a file, write the complete file. Leave no placeholders, `TODO`s or partial code.

## Engineering rules

**Clients.** Open each client once in the FastAPI lifespan, keep it on `app.state`, hand it out through `Depends`, close it at shutdown. Never create a client inside a request.

**Async.** Use async for all I/O. Use `asyncio.TaskGroup` for independent calls and a semaphore for each provider. Move blocking work to `asyncio.to_thread`. Set a timeout on every external call. Never swallow `asyncio.CancelledError`; stop model calls when the client disconnects.

**External calls.** Turn off SDK retries and retry in one place, with tenacity: exponential backoff with jitter, three attempts at most, only on timeouts, 429 and 5xx. Follow `retry-after`. Never retry a 400, 401 or 403.

**Errors.** Never use a bare `except`, and never use `except ...: pass`. Every error response has the shape `{"code", "message", "request_id"}`. Never return a stack trace or provider message to the user.

**Logging.** JSON logs with request ID, consultation ID, step, model, latency, tokens and outcome. Never log user text, facts, answers, session tokens, API keys or connection strings.

**MongoDB.** Set pool limits. Create indexes at startup. Paginate every list. Use projections. Use atomic updates for state changes, and a transaction only when two documents must change together.

**Memory.** The server has 512 MB. Never load a model, all sections or a whole collection into the server process. Bound every queue and cache.

**Caching.** Cache only section text by version, because it never changes. Never cache answers or user facts.

**Security.** Validate all input and set maximum lengths. Compare keys and tokens with `secrets.compare_digest`. Store only a hash of the session token. Keep secrets in the environment.

Do not over-engineer. If a simple function does the job, use it.

## Library facts already checked (December 2026)

- **FastAPI** has SSE built in: `from fastapi.sse import EventSourceResponse, ServerSentEvent`. Use `response_class=EventSourceResponse` on an async generator route. Put checks that may fail (limits, busy, not found) in `Depends`, because the status code is fixed once the stream starts.
- **PyMongo** async: use `AsyncMongoClient`, not Motor.
- **LangGraph checkpointer**: `MongoDBSaver` needs a synchronous `MongoClient`. Its async methods run in a thread. Open one extra client with a small pool for it, set `ttl` in seconds, and delete with `adelete_thread`.
- **LangGraph `interrupt()`**: on resume the node runs again from its first line. Put `interrupt()` in its own node with no model call in it.
- **Graph state**: store plain dicts, lists, strings and numbers so checkpoints load cleanly.
- **MongoDB search**: search runs in the same Atlas cluster. There is no separate vector database. A Free cluster allows 3 search indexes in total, and this project uses 2: `law_chunks_vector` (type `vectorSearch`) and `law_chunks_text` (type `search`). Create them with `create_search_index` and wait until they are queryable.
- **`$rankFusion`** needs MongoDB 8.0 and works inside one collection. Its input pipelines may hold only search, match, sort, skip and limit stages. Put the `filter` inside `$vectorSearch`, and the same filter inside `$search` with `compound.filter`. If the cluster rejects the stage, run the pipelines separately and fuse them in Python.
- **Vectors**: store as BSON float32 vectors with `Binary.from_vector(..., BinaryVectorDtype.FLOAT32)`, not as number lists, to save space.
- **Voyage embeddings**: `POST {VOYAGE_BASE_URL}/embeddings` with a bearer key made in Atlas. Send `input_type` as `document` for law text and `query` for searches. Without a payment method the limit is 3 requests and 10,000 tokens a minute, so send all queries of one consultation in one request. Check the rerank path in the official API reference before using it.
- **Groq strict JSON** (`strict: true`): every property must be in `required`, every object needs `additionalProperties: false`, and optional values are a union with null. It does not work with streaming.

If a library behaves differently from this list, check its installed source or official docs, then tell the user.

## Testing

- Every task ships with tests for the normal case, a failure and an edge case. Add a concurrency test where state is shared.
- Tests use fakes and fixtures. `LLM_MODE=fake` returns canned responses from `tests/fixtures/`.
- Never call a paid or rate-limited service from a test.

## When you finish a task

1. Run the tests and ruff, and fix what fails.
2. Update `docs/progress.md`.
3. Report in a few lines: what was built, what the user should run, what is unproven.

When you finish a phase, use the closing report in the `check-phase` skill.
