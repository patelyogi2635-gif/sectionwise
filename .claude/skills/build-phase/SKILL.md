---
name: build-phase
description: Build one phase of SectionWise from its phase file, task by task, with tests
argument-hint: "[phase number]"
disable-model-invocation: true
---

Build phase $0 of SectionWise.

## Before writing code

1. Read `docs/progress.md`, `docs/phase-$0.md` and `docs/spec.md` in full.
2. Check that the previous phase is marked "gate passed" in `docs/progress.md`. If not, stop and tell the user what is missing.
3. Check the "You need first" list in the phase file. If something is missing, stop and ask for it.
4. Show the user a short plan: tasks in order, files you will create or change, new packages, and anything unclear. Wait for their OK.

## For each task, in order

1. Write the tests that prove the task works, then the code.
2. Run `python -m pytest` and `python -m ruff check .`. Fix failures.
3. Tick the task in `docs/progress.md` and note any decision you made.
4. Continue to the next task.

Stop and ask when: a package must be installed, a live command must be run, a legal fact is missing, or the same test fails three times. Say what you tried.

If the session becomes long, finish the current task, update `docs/progress.md`, and tell the user to start a new session and run `/build-phase $0` again. Continue from the first unticked task.

## Limits

- Build only what `docs/phase-$0.md` lists.
- Do not run Git, install packages, start the server or call live services.
- Do not change a gate, a test expectation or a scenario's expected answer to get a pass.

When every task is ticked, run the steps in `.claude/skills/check-phase/SKILL.md` for phase $0.
