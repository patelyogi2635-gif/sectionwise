# Progress

Claude Code updates this file after every task. The user confirms each gate.

## Status

| Phase | State | Gate confirmed by user on |
|---|---|---|
| 1 Law data | Ready to test | |
| 2 Search and rules | Building | |
| 3 Crime mode, end to end | Not started | |
| 4 Property and My situation | Not started | |
| 5 Product and launch | Not started | |

States: Not started, Building, Ready to test, Gate passed.

**Phase 2 may start now.** The user allowed this on 2027-01-02, although phase 1 is not marked "Gate passed". This exception is for phase 2 only.

### Phase 1 gate

| Gate item | State |
|---|---|
| 40 spot-checked sections match the official text | Not recorded yet. `matches_official` is blank in all 40 rows of `data/reports/spot_check.csv` |
| No missing section number in the seven acts | Passed, from `load_law --all --check` |
| Every chunk has a vector, and both indexes are ready | Passed, reported by the user |
| Endpoint table | Passed, reported by the user |
| Rows in `data/section_mapping.json` checked and marked `verified` | Passed. Source: NCRB's official BNS and BNSS correspondence tables, compared by the user |
| 40 draft scenarios are with a reviewer | Replaced by the user's decision of 2027-01-02: the user checks them in phase 2 |

Phase 1 becomes "Gate passed" when the user has filled in `matches_official` and confirms it.

## Tasks done

Phase 1:

- [x] 1.1 Project base
- [x] 1.2 Schemas and storage
- [x] 1.3 PDF reading
- [x] 1.4 Section tree
- [x] 1.5 First Schedule
- [x] 1.6 Checks and loading
- [x] 1.7 Chunks and index
- [x] 1.8 Search context
- [x] 1.9 Sections endpoint
- [x] 1.10 First scenarios

Phase 2:

- [x] 2.1 Rule engine
- [x] 2.2 Exact lookup
- [x] 2.3 Hybrid search
- [x] 2.4 Linked sections
- [ ] 2.5 Budget and weak results. The code is built. `WEAK_SEARCH_STRENGTH` is not set, because it needs the scenario answers
- [x] 2.6 Search preview endpoint
- [x] 2.7 Retrieval evaluation
- [ ] 2.8 Compare, one change at a time. Waits for the scenario answers

Tasks 2.2 to 2.7 are tested with fakes only. Nothing in phase 2 has run against the real MongoDB or Voyage yet.

The user ran the live commands for MongoDB and Voyage and reported the results on 2027-01-02.

## Decisions

| Date | Decision | Reason |
|---|---|---|
| 2026-12-26 | Reasoning fallback is a second Groq model, not Gemini | Gemini's free tier may use the content, and the verifier must stay a different model family |
| 2026-12-26 | The writer returns structured lines instead of free text | Each line can be checked and dropped alone |
| 2026-12-27 | MongoDB Atlas does the search, with Voyage embeddings. Qdrant is removed | Qdrant Cloud asked for a card. One database also means no copy to keep in step |
| 2026-12-26 | Fact extraction also writes the search queries | Saves one of 100 daily requests |
| 2026-12-27 | `crpc.pdf` replaced with an amended copy. It has 41A, 438, 439, 482 and the whole First Schedule | The first file was a scan of the 1974 print |
| 2026-12-27 | `text_as_of` is 2025-10-06 for BNSS and null for IPC, CrPC, TPA and Registration. The API warns that the date is not confirmed | The files do not state a date |
| 2026-12-27 | The MD5 values from India Code are ignored. Our own SHA-256 of each file is recorded and checked before parsing | None of the published values matched |
| 2026-12-27 | Gujarat amendments with no printed start date load as `pending_check` and are never cited until the user confirms the date | The PDFs do not print the date |
| 2026-12-27 | The Limitation Act Schedule is task 4.4 | No phase loaded it, and deadlines need it |
| 2026-12-27 | Text is stored exactly as printed. Suspected typos are listed in the load report | Official text is never altered |
| 2026-12-27 | Schedule rows have a `status`, and `schedule_overrides` in `data/sources.json` marks BNSS row 106(2) `not_in_force` | Its schedule entry was left out of commencement too |
| 2026-12-27 | A schedule row whose printed clause does not exist in the penal act links to the closest provision above it. The printed label is kept | Five rows, such as 61(2) (1) in BNSS and 501(a) in CrPC |
| 2026-12-27 | `scripts.build_index` refuses to run while `LLM_MODE` is fake, except for `--delete-variant` | Fake vectors in the real index would look like a finished build |
| 2026-12-27 | A rejected search context is saved as an empty text | It would be asked for again on every run and use up the daily requests |
| 2026-12-27 | The sections endpoint does not show `pending_check` text. A warning says that it exists | The start date is not confirmed |
| 2026-12-27 | The scenario on agricultural land waits for phase 4 | The Tenancy Act is not loaded yet |
| 2027-01-02 | No outside reviewer for now. The user fills `expected_sections` for at least 25 scenarios from the official text and sets `reviewed_by` to "self". Claude Code does not fill or suggest them | User's decision |
| 2027-01-02 | Scores from these scenarios are reported as "self-checked", never as "reviewed" | No outside person has checked the answers |
| 2027-01-02 | An advocate's review is still required before public launch and before anyone else uses My situation mode | User's decision |
| 2027-01-02 | Phase 2 code is built first. Claude Code stops and asks for the scenario answers only when the threshold and the evaluation need them | User's decision |
| 2027-01-02 | All nine rows in `data/section_mapping.json` are `verified: true` | The user compared them with NCRB's official BNS and BNSS correspondence tables |
| 2027-01-02 | Phase 1 stays "Ready to test" until `matches_official` is filled in. Phase 2 may start meanwhile | The spot check has no recorded results |
| 2027-01-02 | In phase 4, self-checked scores are enough to build and test. The advocate's review moves from the phase gate to the conditions for release | User's decision |
| 2027-01-02 | `docs/spec.md` is the only current spec. Ignore `sectionwise-spec.md` | User's decision |
| 2027-01-02 | Invented scenario questions may go to Voyage in everyday words, after code removes names, dates and amounts. Scores are labelled "raw everyday question" | User's decision. Recorded in `CLAUDE.md` for `scenarios.jsonl` only |
| 2027-01-02 | No offence date: IPC and BNS are searched separately and interleaved, BNS first. Each result shows its law and dates | User's decision, so that one law cannot fill the top 8 |
| 2027-01-02 | Older offence with no proceedings date: procedure law is unknown, and CrPC and BNSS are both searched | User's decision |
| 2027-01-02 | The wider retry adds property acts to crime searches and criminal acts to disputes. Buy and sell stay property only. All other filters stay | User's decision |
| 2027-01-02 | "Top 8" and "top 8 or linked" are reported separately. The 95% gate uses "top 8" only | User's decision |
| 2027-01-02 | "Section 482" gives three matches: IPC, CrPC and BNSS | Confirmed by the user |
| 2027-01-02 | A preview query that holds a name, number, date or amount gets a 422. In `search_law` such a query is dropped, for vectors and for text search | Rules 5 and 6. Names are found only by capital letters and by phrases such as "my name is" |
| 2027-01-02 | Sections named in the question come first in the top 8, if they apply on the date. Others are shown under `exact` with `applies: false` | No law out of force may be ranked |
| 2027-01-02 | Strength of a search = mean of the best vector score and the share of the first three sections that both methods found | Task 2.5 asks for score and agreement in one threshold |
| 2027-01-02 | A scenario passes the gate only when all its expected sections are in the top 8 | The stricter reading. The report also shows the best expected section alone |
| 2027-01-02 | A text link is skipped when its act is unclear. Text links are stored as `source: text`, `verified: false` | A missing link is safer than a wrong one |
| 2027-01-02 | `RETRIEVAL_TOKEN_BUDGET` is 3000 and `SECTION_MAX_TOKENS` is 1200 to start with | A reasoning call must stay under about 4,500 input tokens |

## Waiting for a person

- User: `expected_sections` for at least 25 scenarios, with `reviewed_by` set to "self". Needed now for tasks 2.5, 2.7 and 2.8. `dev` has only 22 scenarios that expect a normal answer, so some must come from `holdout`. Some dates in the scenarios stand for a month only, as their notes say.
- Advocate: review before public launch and before anyone else uses My situation mode. This includes the transition rules and the fixed replies.
- User: fill in `matches_official` for the 40 rows of `data/reports/spot_check.csv`.
- User: run `python -m scripts.load_law --all` again, so that MongoDB gets the verified mapping rows and the links read from the text (task 2.4).
- Official commencement notification for Gujarat Act 9 of 2026.
- Start dates of the 15 Gujarat amendments: 8 in CrPC, 6 in Registration, 1 in IPC. IDs contain `-gj-`.
- `text_as_of` for IPC, CrPC, TPA and Registration.

## Measured results

Scores from scenarios with `reviewed_by` "self" are written as "self-checked".

| Date | Phase | Measure | Result | Scenarios used, and who checked them |
|---|---|---|---|---|
| 2027-01-02 | 1 | Chunks with a vector, reported by the user | 4,905 of 4,905 | None |
| 2027-01-02 | 1 | Search indexes ready, reported by the user | 2 of 2 | None |
| 2027-01-02 | 1 | Endpoint table rows correct, reported by the user | 6 of 6 | None |
| | 1 | Spot-checked sections that match the official text | Not recorded yet | None |

## Problems and fixes

| Problem | Fix |
|---|---|
| Numbers printed with a hyphen, such as 105-I, were swallowed by the section before | They are read as 105I |
| A fixed size limit for footnote marks dropped real small text | A mark is a digit clearly smaller than its own line |
| Some tables have a second layer of spaces, which split words | The order of characters in the PDF decides where a space is |
| BNS has no schedule, so section 358 took in the Statement of Objects and Reasons | The act ends at that heading too |
| The pattern that reads section numbers took 37 seconds on one IPC provision. It also reads user text | It no longer backtracks, and its repeats are bounded. Hostile input of 2,000 characters takes under 0.1 seconds, with a test |
| Amendment brackets in the PDFs cut lists of sections, so links pointed to CrPC instead of IPC | Lists run on across brackets, and unclear references are skipped |
