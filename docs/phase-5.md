# Phase 5: Product and launch

**Goal:** a public, monitored product with a clear interface, limits, tracing and a daily check for law changes.

| Input | Output |
|---|---|
| All modes from phase 4 | React app on Netlify, hardened API on Render, law update job, load test result |

## You need first

- Phase 4 gate passed.
- Node.js LTS, a Netlify account, a Langfuse project.

## Tasks

### 5.1 Interface

`frontend/` with React and Vite. Use plain CSS and as few packages as possible.

- Start screen: choose property, crime or my situation, or just type. The privacy notice is visible before the text box, not hidden in a link.
- Use `fetch` with a stream reader for SSE, because `EventSource` cannot send POST. Handle events split across network chunks, and cancel with `AbortController`.
- Show the current step while waiting. If the first response takes over 5 seconds, show "Starting the server, this can take a minute".
- Law lines have a citation button that opens the exact section text, its source link and its date. Guidance lines look different from law lines.
- Follow-up questions appear as a short form in the same page.
- Urgent reply at the top, with tap-to-call links.
- Clear display for "not confirmed", "service limited", errors and retry.
- "Delete my data" on every consultation. Keep the session token in memory and `sessionStorage`, never in the URL.
- Works at 360 px width, by keyboard and with a screen reader. Fonts must show Gujarati and Hindi well.
- Show text as text. Never insert model output as HTML.

### 5.2 Limits and security

- Limit consultations by session and by a salted hash of the IP address, with atomic counters in MongoDB and a TTL. Return 429 with `Retry-After`.
- Read the client address correctly behind Render's proxy. Do not trust a header that the client can set.
- Request size limit, strict CORS origins, security headers, admin key check with a delay after failures. Hide `/docs` in production, or put it behind the admin key.
- Token budget for each session. When the daily budget is nearly spent, keep the rest for urgent questions and exact lookups, and tell other users when to try again.

### 5.3 Tracing

- Langfuse spans for each step: model, latency, tokens, retries, kept and dropped lines, outcome.
- Turn off input and output capture. Add a test that no user text reaches the exporter.
- The app works normally when Langfuse is down or not set up. Flush at shutdown.

### 5.4 Law updates

- `controllers/updates.py`: fetch tracked official pages politely, compare content hashes, and put differences into `change_queue` with a readable diff. Never change a live section automatically.
- The two admin change routes, with pagination. Approval closes the old version with `effective_to`, inserts the new version and re-embeds only that section. The two database writes use a transaction. If indexing fails, a retry finishes the job.
- `scripts/check_updates.py` and `.github/workflows/law-updates.yml`, once a day with a manual start button. It must exit with an error when a site blocks it. GitHub pauses schedules in public repositories after 60 days without activity, so note this in `docs/deploy.md`.
- If official sites block GitHub's servers, the same script runs from the user's computer with Task Scheduler. Write those steps.
- After an approved change, list the scenarios that expect that section and give the evaluation command.

### 5.5 CI

- Extend `ci.yml`: ruff, pytest, frontend build, and a check that quotes in saved answers match `data/parsed/`.
- Live model evaluation is not part of CI, because free limits cannot carry it. Add `docs/release-checklist.md`: run the evaluation, compare with the last saved result, and do not release if a gate falls.

### 5.6 Load test

- `scripts/load_test.py` with httpx: 50 users at once against the local server with `LLM_MODE=fake`, a realistic delay, and forced 429 errors on 10% of model calls.
- Report success, 503 and 429 counts, time to first event, total time at the 50th and 95th percentile, peak memory, and open MongoDB connections before and after.
- Check that no user receives another user's answer.

### 5.7 Final documents

- `README.md`: what it does, architecture diagram, how accuracy is protected, measured scores with counts and date, limits, how to run. Use only real measured numbers.
- `docs/deploy.md`: Render, Netlify, Atlas, Voyage, keys, rollback, key rotation.
- A short privacy page and terms page in the app, marked for review by a professional.

## How you test this phase

1. `python -m pytest`
2. Backend: `uvicorn main:app --reload`
3. Frontend, in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

4. Open `http://localhost:5173` and try one question in each mode, one urgent case, a citation, a cancel in the middle, and "Delete my data". Repeat on your phone.
5. Send more questions than the hourly limit. Expect a clear 429 message.
6. Load test, with `LLM_MODE=fake`: `python -m scripts.load_test --users 50`
7. Law updates: `python -m scripts.check_updates --dry-run`. Then edit one stored hash in a test database, run it again, and approve and reject a change in Swagger.
8. Deploy, set the production values in the Render and Netlify dashboards, and repeat step 4 on the live link.

## Gate

- 50 users at once: no crash, no mixed-up answers, memory under 450 MB, and every user gets an answer or a clear "try again" message.
- Every law line in the interface opens its exact section.
- Deleting a consultation removes it from `consultations`, `checkpoints` and `checkpoint_writes`.
- No user text in logs or Langfuse.
- The update job runs once by itself, and a change goes live only after approval.
- The live link works on a phone.
