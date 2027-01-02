# Start here

This guide is for you. Claude Code writes the code. You install, run, test and push.

Commands are for Windows PowerShell in the VS Code terminal.

## 1. One-time setup

**Install:** Python 3.12 or 3.13, Git, VS Code, Claude Code. Node.js LTS is needed only in phase 5.

**Create free accounts:** MongoDB Atlas, which also does the search. Groq and Google AI Studio are needed later, Render in phase 3, Netlify and Langfuse in phase 5.

**Open the project:** unzip the folder, then in VS Code choose File, Open Folder, `sectionwise`.

**Create the virtual environment and install:**

```powershell
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks the activate script, run this first, in the same terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**Create your settings file:**

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put the printed value in `ADMIN_API_KEY`. Fill in `MONGODB_URI` and `VOYAGE_API_KEY`. You create the Voyage key inside Atlas: open your project, choose **AI Model APIs**, then **Model API Keys**. Leave cloud provider and geography as `any`. Leave `LLM_MODE=fake`.

Never paste `.env` or a key into Claude Code or any chat.

**First push.** Create an empty GitHub repository named `sectionwise`, then:

```powershell
git init
git branch -M main
git check-ignore .env
git add .
git status
git commit -m "Add project instructions and specification"
git remote add origin https://github.com/YOUR_USERNAME/sectionwise.git
git push -u origin main
```

`git check-ignore .env` must print `.env`. If it prints nothing, stop, because your keys would be pushed.

**Download the law.** Save the seven phase 1 PDFs in `data/raw/`, using the names in `data/sources.json`. The `find_at` value tells you where to look. If India Code does not list an old act, use another official `.gov.in` or `.nic.in` copy. In `sources.json`, fill in `source_url`, `downloaded_on` and `text_as_of`.

Take the central version of each act. India Code also has state copies, and some entries say "under updation".

## 2. For every phase

### Step 1: Build

Activate the environment first, then start Claude Code in the same terminal, so that it uses the right Python:

```powershell
.\venv\Scripts\Activate.ps1
claude
```

Type:

```
/build-phase 1
```

Read its plan, correct anything wrong, and tell it to go ahead. If it adds a package, run `pip install -r requirements.txt` yourself.

If the session gets long, start a new one and run the same command. It continues from `docs/progress.md`.

### Step 2: Review

In a **new** Claude Code session:

```
/check-phase 1
```

A fresh session finds more mistakes than the one that wrote the code.

### Step 3: Test

```powershell
python -m pytest
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000/docs` for Swagger. Then follow "How you test this phase" in `docs/phase-1.md`, every step.

### Step 4: Fix

If something fails:

```
/fix-error paste the error, or the question and the wrong answer
```

Remove names, keys and connection strings before you paste.

### Step 5: Confirm

When every gate passes, tell Claude Code: `All phase 1 tests passed. Mark the gate as passed.`

### Step 6: Commit and push

```powershell
git status
git diff --stat
git add .
git commit -m "Complete phase 1: law data"
git tag phase-1
git push origin main --tags
```

Then check on GitHub that the CI run is green.

Commit messages for the other phases:

| Phase | Message | Tag |
|---|---|---|
| 2 | Complete phase 2: search and rule engine | phase-2 |
| 3 | Complete phase 3: crime mode and consultation API | phase-3 |
| 4 | Complete phase 4: property and my situation modes | phase-4 |
| 5 | Complete phase 5: interface, deployment and law updates | phase-5 |

You can also commit after each task inside a phase. Smaller commits are easier to undo and look better on GitHub.

To undo uncommitted changes in one file: `git restore path\to\file`

To go back and look at a finished phase: `git switch --detach phase-1`, then `git switch main`

## 3. Work only you can do

| When | What |
|---|---|
| Phase 1 | Download PDFs, compare 40 sections with the official text, check the old and new section mapping |
| Phase 2 | When Claude Code asks, fill `expected_sections` for at least 25 scenarios from the official text and set `reviewed_by` to "self" |
| Phase 3 | Check your real Groq and Gemini limits, and set them in `.env` |
| Phase 4 | Fill in the answers for the 120 scenarios yourself, load only reviewed checklists and deadlines, check both helpline numbers. Self-checked scores are enough to build and test |
| Before public launch, and before anyone else uses My situation mode | Get an advocate to review the review pack. Start looking early, because this is the slowest part |
| Phase 5 | Set keys in the Render and Netlify dashboards, approve law changes |

Scores from scenarios you check yourself are called "self-checked", never "reviewed". They do not replace the advocate's review.

The current specification is `docs/spec.md`. Ignore `sectionwise-spec.md`.

## 4. Free limits to plan for

Groq's published base limit is 100 requests a day for each model. One question uses two requests on the main model, so expect fewer than 50 full questions a day.

- Keep `LLM_MODE=fake` while you build and test the code.
- Use `LLM_MODE=live` only for real answers and evaluation.
- Spread the 120 scenarios over several days. The evaluation script continues where it stopped.

## 5. Common problems

| Problem | Fix |
|---|---|
| `ModuleNotFoundError` | The environment is not active. Run `.\venv\Scripts\Activate.ps1` |
| MongoDB timeout | Add your current IP address in Atlas, Network Access |
| Search index limit reached | A Free cluster allows 3 search indexes and this project needs 2. Delete an unused one, or create a new Atlas project with its own free cluster |
| 429 from Voyage | The free limit is 3 requests a minute. Wait a minute. The index build continues where it stopped |
| Port 8000 is in use | `uvicorn main:app --reload --port 8001` |
| 429 from Groq or Gemini | The limit is reached. Switch to `LLM_MODE=fake` or wait |
| Claude Code goes outside the phase | Type: `Stop. Build only what docs/phase-N.md lists.` |
| Claude Code wrote a law from memory | Type: `Rule 1 in CLAUDE.md. Remove it and use the loaded text.` |
