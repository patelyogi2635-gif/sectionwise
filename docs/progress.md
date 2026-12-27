# Progress

Claude Code updates this file after every task. The user confirms each gate.

## Status

| Phase | State | Gate confirmed by user on |
|---|---|---|
| 1 Law data | Not started | |
| 2 Search and rules | Not started | |
| 3 Crime mode, end to end | Not started | |
| 4 Property and My situation | Not started | |
| 5 Product and launch | Not started | |

States: Not started, Building, Ready to test, Gate passed.

## Tasks done

None yet.

## Decisions

| Date | Decision | Reason |
|---|---|---|
| 2026-12-26 | Reasoning fallback is a second Groq model, not Gemini | Gemini's free tier may use the content, and the verifier must stay a different model family |
| 2026-12-26 | The writer returns structured lines instead of free text | Each line can be checked and dropped alone |
| 2026-12-27 | MongoDB Atlas does the search, with Voyage embeddings. Qdrant is removed | Qdrant Cloud asked for a card. One database also means no copy to keep in step |
| 2026-12-26 | Fact extraction also writes the search queries | Saves one of 100 daily requests |

## Waiting for a person

- Reviewer for scenarios, transition rules, fixed replies and My situation mode.
- Row checks in `data/section_mapping.json`.
- Official commencement notification for Gujarat Act 9 of 2026.

## Measured results

| Date | Phase | Measure | Result | Reviewed scenarios used |
|---|---|---|---|---|

## Problems and fixes

None yet.
