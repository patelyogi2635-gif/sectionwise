---
name: fix-error
description: Find the root cause of an error or a wrong answer in SectionWise and fix it with a regression test
argument-hint: "[error text, or question and wrong answer]"
disable-model-invocation: true
---

Problem reported by the user:

$ARGUMENTS

1. Read `docs/progress.md` and the code involved.
2. Find the root cause before changing anything. State it in one or two sentences with the file and function.
3. For a wrong or missing answer, find the first step that went wrong, in this order: redaction, routing, facts, rules, retrieval, matching, writing, verification. Fix that step only.
4. Write a test that fails because of the bug. Then fix the bug and show that the test passes.
5. Run the full test suite and ruff.
6. Add one line to "Problems and fixes" in `docs/progress.md`.

Do not hide the error, widen an `except`, lower a threshold or edit an expected answer to make it go away. If the cause is a missing law, a wrong scenario or a service limit, say so and do not patch the code.

If you need logs or a live result, give the user the exact command and wait. Ask them to remove personal details first.
