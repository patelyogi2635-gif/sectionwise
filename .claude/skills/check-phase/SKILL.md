---
name: check-phase
description: Review a finished SectionWise phase and give the user the test steps and closing report
argument-hint: "[phase number]"
disable-model-invocation: true
---

Review phase $0. Read the code itself, not your memory of writing it.

## Check

1. Run `python -m pytest` and `python -m ruff check .`.
2. Compare every task and gate in `docs/phase-$0.md` with the code. List anything missing.
3. Check each rule under "Rules that must never break" in `CLAUDE.md` that this phase touches. Name the file and function that enforces it.
4. Search the code for: classes that are not Pydantic models or enums, comments, bare `except`, clients created inside requests, calls without a timeout, hardcoded model names, and logs that contain user text.
5. Fix what you find, then run the tests again.

## Report to the user

Keep it short and use these headings:

- **Built**: what now works.
- **Test it**: the exact steps from "How you test this phase" in `docs/phase-$0.md`, corrected if the build changed anything, with the expected result of each.
- **Gate**: each gate as passed, failed or not measured yet. Never call a gate passed if it depends on a command the user has not run.
- **Not proven**: anything you could not check.
- **Production Review**: one line each on resource lifecycle, concurrency and multi-user safety, database behaviour, failure handling, performance, bottlenecks, security, and what changes at 1,000 and 10,000 users.

Then stop. The user runs the tests and does the Git work. Mark the phase "gate passed" in `docs/progress.md` only after the user says the tests passed.
