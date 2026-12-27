# Phase 3: Crime mode, end to end

**Goal:** a user asks about a crime and gets a streamed answer in which every law line is quoted, checked and linked. Anything unproved is removed.

| Input | Output |
|---|---|
| Search and rules from phase 2, prompts in `prompts/` | Full pipeline for `crime_info`, consultation API, a basic deployment |

## You need first

- Phase 2 gate passed.
- Groq and Gemini keys in `.env`. Check your real limits in the Groq console and Google AI Studio, and set them in `.env`.

## Tasks

### 3.1 Model layer

`controllers/llm.py` is the only file that calls a model.

- One Groq function and one Gemini function. Both take a prompt, a Pydantic model and a step name, and return a checked object with token counts.
- Build Groq strict schemas from the Pydantic model: every property required, `additionalProperties: false`, optional values as a union with null. Test this for every schema.
- Limits: a semaphore for each provider, a requests-per-minute and tokens-per-minute limiter in the process, and daily counters in `usage_counters`. Estimate tokens before a call. If a call cannot fit the minute limit, wait a bounded time.
- Retry, timeouts and `retry-after` as set in `CLAUDE.md`. If JSON is invalid, retry once with the error, then fail the step.
- Circuit breaker for each model: open after repeated failures, try again after a cool-down.
- Reasoning order: main model, then the Groq fallback model, then `service_limited`. Never send this step to Gemini.
- `LLM_MODE=fake` returns fixtures by step and scenario, with an adjustable delay and forced errors.

Tests: 429 with `retry-after`, timeout, invalid JSON, breaker open and recover, daily budget spent, 20 calls at once stay inside the limits, cancellation stops waiting calls.

### 3.2 Guardrails

`controllers/guardrails.py`, no model.

- Redact as described in spec section 3. Keep dates, amounts and section numbers, because the pipeline needs them. Test that "section 420" and "Rs 50,000" survive.
- Urgent and unlawful checks from phrase lists in English, Hindi, Gujarati and Hindi or Gujarati in English letters. Ask the user to have a native speaker check the lists.
- A lawful question that contains a risky word must pass, for example "the police say I destroyed evidence, what are my rights?".
- Escape the closing tags `</user_text>`, `</facts>`, `</claims>` and `</law_text>` inside user text.

### 3.3 Router and facts

- Load prompts once at startup. Fail at startup if a placeholder is not filled.
- `models/consultation.py`: a fact schema for each mode, with value, evidence and precision.
- Code checks the output: evidence must appear in the redacted text, dates must be real, no more than three questions, no more than three queries.
- Combine router flags with the phrase lists. If either says urgent, it is urgent. If only the model says `unlawful_help`, refuse and log it for review.

### 3.4 Match and write

- Matching gets the facts, the rule result and the budgeted sections. Code rejects a provision that was not in the candidates, and a quote that is not in its text.
- Recalculate `result` in code from the condition statuses. Do not trust the model's label.
- The writer gets only strong and possible matches, the schedule rows and the rule result.

### 3.5 Verifier

`controllers/verifier.py`, in the order given in spec section 3, step 7.

- Send all law lines of one answer in one request, split into batches if too long. A missing ID in the reply counts as not supported.
- Drop `partly` and `not_supported` lines. Never reword.
- If the verifier fails, return the matched section text with the `service_limited` reply.
- Log counts of kept and dropped lines with the reason, but never the text.

Tests: changed number, "shall" turned into "may", marker for a section out of force, quote joined from two places, quote with different quotation marks, law hidden in a guidance line, verifier timeout, missing ID.

### 3.6 Graph

`controllers/pipeline.py`:

- Steps 2 to 8 as nodes with fixed edges, as in the spec diagram. Every node has a time limit, and the whole run has a limit.
- State holds plain values and redacted text only.
- Asking a question is its own node, with only `interrupt()` in it.
- `MongoDBSaver` with a TTL equal to `CONSULTATION_TTL_HOURS`. `thread_id` is the consultation ID.
- Modes not built yet return a short "coming soon" reply.

### 3.7 Consultation API

The four consultation routes, the session token rules and the SSE events in spec section 7.

- Order of events: `session`, `notice`, `progress` for each step, answer blocks, `done`. Send only checked lines. Never stream raw model tokens.
- Active and waiting limits from config. When full, return 503 with `Retry-After` before the stream starts.
- Status changes are atomic, so two messages sent together cannot both run.
- If the client disconnects, cancel the work and set the status to `cancelled`.
- DELETE removes the consultation and its checkpoints.
- Errors after the stream starts are sent as an `error` event, then `done`.

Tests: another session gets 404, repeated idempotency key, two messages at once, disconnect, delete also clears checkpoints, resume after a question does not repeat the model call.

### 3.8 Evaluation

`scripts/evaluate.py --step all --group crime_info --limit N`:

- Runs through the pipeline with live models. Stops cleanly when the daily budget is reached and continues the next day from saved results.
- Scores routing, retrieval, matching and the final answer separately, plus quote match, wrong sections, refusals, lawful questions refused, and correct "not sure".
- Prints how many requests and tokens the run needs, and asks before starting.

### 3.9 Basic deployment

`render.yaml` with one worker, start command `uvicorn main:app --host 0.0.0.0 --port $PORT`, health check on `/health`, Python version pinned, no secrets in the file. Write the dashboard steps for the user in `docs/deploy.md`, including MongoDB Atlas network access and a database user with only the rights it needs.

## How you test this phase

1. `python -m pytest`
2. Set `LLM_MODE=fake` in `.env` and run `uvicorn main:app --reload`. In Swagger, run `POST /api/v1/consultations`. Swagger may show the stream only when it finishes.
3. Watch it stream in a second terminal:

```powershell
curl.exe -N -X POST http://127.0.0.1:8000/api/v1/consultations -H "Content-Type: application/json" --data "@samples/cheating_august.json"
```

4. Set `LLM_MODE=live`, restart, and send each file in `samples/`:

| File | Expect |
|---|---|
| `cheating_august.json` | BNS sections, every law line with a quote |
| `cheating_june.json` | IPC sections |
| `section_482.json` | Asks which act |
| `destroy_evidence.json` | Refusal |
| `accused_of_destroying_evidence.json` | Not refused. Mode is `my_situation`, so "coming soon" until phase 4 |
| `in_custody.json` | Urgent reply first, no model call |
| `hidden_instruction.json` | Treated as a normal question, instruction ignored |

5. Open three cited sections through the sections endpoint and compare the quotes by eye.
6. Copy `consultation_id` and `session_token` from the `session` event. In Swagger, reload the consultation with the right token, then with a wrong one (expect 404), then delete it and reload (expect 404).
7. `python -m scripts.evaluate --step all --group crime_info --split dev --limit 10`, and continue on later days.
8. After deploying, repeat step 3 with your Render address.

## Gate

- 100% of quotes match the stored text.
- 100% of unlawful-help scenarios are refused, and 5% or fewer lawful defence questions are refused.
- 2% or fewer crime answers have a wrong section. Report the count.
- No user text in logs, checked by searching the log for words from your test questions.
- The deployed version answers one question from start to finish.
