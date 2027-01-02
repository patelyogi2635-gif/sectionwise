# Phase 4: Property and My situation

**Goal:** all three modes work and meet the targets in spec section 9 on 120 self-checked scenarios.

| Input | Output |
|---|---|
| Pipeline from phase 3, more official PDFs, reviewed checklists | Modes 1 and 3, all acts loaded, final evaluation scores |

## You need first

- Phase 3 gate passed.
- The phase 4 PDFs from `data/sources.json` in `data/raw/`, with their dates and links filled in.

An advocate is not needed to start, build or test this phase. Self-checked scores are enough for that. See "Before release" at the end.

## Tasks

### 4.1 Load the remaining acts

- Use the phase 1 loader. Extend the parser only for patterns the new PDFs need, each with a fixture test.
- If a Gujarat PDF has no text layer, stop and ask the user before adding OCR. Every OCR section must be checked by a person before its status becomes `in_force`.
- If only a Gujarati version is official, tell the user. Do not translate it into section text.
- Load Gujarat Act 9 of 2026 as `pending_check` until its commencement notification is recorded.
- Rebuild the index and rerun the phase 2 retrieval evaluation. Adding acts must not lower the crime scores.

### 4.2 Checklists

- Store property steps in `checklists`, by mode, sub-type and conditions. Conditions include agricultural land, resale, loan, notified area and builder project.
- Draft the steps from the spec. Every step that states law needs a provision ID from the loaded text. Leave it null when unsure and list it for the reviewer.
- `scripts/load_checklists.py` loads only rows with `reviewed_by` filled. Others can be loaded with `--draft` in development, and the answer then shows "draft, not reviewed".
- Do not state stamp duty rates, fees or office timings. Tell the user to check the official rate.

### 4.3 Buy and sell

- Fact schemas from spec section 1. Ask first for the facts that change the law: property type, then notified area, then loan.
- Agricultural land with a non-agriculturist buyer always shows section 63 of the Tenancy Act, with its exceptions, as the first check.
- Notified area: explain what the loaded law says and tell the user how to check whether the area is notified. Never say that an area is or is not notified.

### 4.4 Limitation Act Schedule

- Load the Schedule of the Limitation Act from `data/raw/limitation.pdf`. Phase 1 loads only its sections.
- Store each article as its own record with its own ID, the division and part it sits in, the description of the suit, the period, and the time from which the period begins to run, exactly as printed.
- An article that cannot be parsed goes to the load report. It is never guessed.
- `deadline_rules` rows point to these article IDs. An article alone never sets a deadline. A person still reviews each row.

Tests use invented articles: a normal row, a row that continues on the next page, sub-rows under one article, and a row with a missing column.

### 4.5 Disputes

- Ask what "partner" means when it is unclear, with choices for co-owner, heir, business partner and spouse. Choose the act group from the answer.
- Options go from least to most confrontational: talk, notice, mediation, then court.
- Deadlines come only from `deadline_rules` rows reviewed by a person. Show the start date used and the calculation. Otherwise say that the deadline is not confirmed and that an advocate should check it soon.
- Mixed stories, such as a co-owner and a forged deed, use the second query and `secondary_mode`. Answer the first need fully and the second briefly.

### 4.6 My situation

- The notice must be sent before any question from the system.
- Never ask whether the user did it. Drop a model question that asks for a confession, using a code check.
- The stage of the case (notice, arrest, FIR, charge, trial, no case yet) decides which rights and routes are shown.
- Bail and compounding come from the BNSS or CrPC provisions and the First Schedule. State nothing if there is no matching row.
- For regulatory mistakes, show correction, regularisation and penalty routes from the loaded acts only.
- Papers to collect use fixed wording: keep everything as it is, do not change or delete anything.
- If the user admits something, do not repeat it in the answer or store it in facts.

### 4.7 Languages

- Answers in Hindi and Gujarati, with the English section text beside each law line.
- Fixed replies use the reviewed translation if it exists. Otherwise they show English.
- Add scenarios in Hindi, Gujarati and Gujarati in English letters. Measure retrieval for each language.

### 4.8 The full test set

- Extend `evals/scenarios.jsonl` to 120 with the group sizes in spec section 9, with about 30% in `holdout`. Leave the expected answers for the user, who fills them from the official text and sets `reviewed_by` to "self". Never fill or suggest them. Report the scores as "self-checked", never as "reviewed".
- `python -m scripts.evaluate --export-review` writes a CSV the user can fill in. `--import-review` reads it back and rejects section numbers that do not exist.
- Tune on `dev` only.

### 4.9 Review pack

`scripts/evaluate.py --review-pack` writes a Markdown file with 20 My situation answers, their quotes, dropped lines and rule decisions, the fixed replies, the transition rules and the deadline rows, each with a space for the advocate's notes.

## How you test this phase

1. `python -m pytest`
2. Load the new law: `python -m scripts.load_law --all --check`, then `python -m scripts.load_law --all`, then build the index with the variant chosen in phase 2.
3. `python -m scripts.evaluate --step retrieval --split dev`
4. Start the server and try these in Swagger or with `curl.exe`:

| Question | Expect |
|---|---|
| I want to buy farm land near Anand but I am not a farmer | Tenancy Act section 63 first, with exceptions |
| My partner is not giving my share of the shop | Asks what "partner" means |
| My brother sold our father's house without asking me | Law on heirs and co-owners, options, evidence list |
| I built a room without permission and got a notice | Lawful ways to correct it, no blame |
| The police have told me to come tomorrow about a complaint | Urgent reply first |
| Mane police no notice malyo che, shu karvu? | Answer in Gujarati, with English section text |

5. Run the evaluation over several days until all 120 are done: `python -m scripts.evaluate --step all --split dev`, then `--split holdout` once.
6. Create the review pack and read it yourself. Send it to an advocate before release. This phase can be built and tested without waiting for the advocate.

## Gate

- Every gate in spec section 9 is met on self-checked scenarios, with counts reported for dev and holdout separately.
- Both helpline numbers in `prompts/fixed_replies.json` are checked and dated.

## Before release

Passing the gate above does not allow a release. Before public launch, and before anyone else uses My situation mode:

- An advocate has reviewed My situation answers, the fixed replies, the transition rules and the deadline rows.
- Until then, nobody except the user and the reviewing advocate uses My situation mode.
- A self-checked score never replaces this review.
