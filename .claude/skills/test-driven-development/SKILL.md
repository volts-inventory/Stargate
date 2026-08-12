---
name: test-driven-development
description: Enforces red-green-refactor discipline — failing test first, minimal code to pass, then clean up. Use when implementing new behavior in a repo that has a test suite, when the user asks for TDD or tests-first, or when fixing a bug that should never regress.
---

# Test-driven development

The test comes first because a test written after the code tests what the
code does, not what it should do.

## Loop

1. **Red** — write one test for the next small behavior. Run it. Watch it
   fail, and check it fails for the right reason (the assertion, not a
   typo or import error). A test you never saw fail proves nothing.
2. **Green** — write the minimum code that makes it pass. Resist building
   ahead of the test.
3. **Refactor** — clean up code AND test, keeping everything green. Run
   the affected tests again after.
4. Repeat with the next behavior.

## Rules

- One behavior per test; the test name states the behavior in plain words.
- Test through the public surface, not private internals — internals
  change, behavior contracts don't.
- Bug fix = regression test first: reproduce the bug in a failing test,
  then fix. The fix isn't done until the old failure is a permanent test.
- Never weaken, skip, or delete a test to get green (CLAUDE.md
  Verification). If a test is genuinely wrong, say so and fix the test as
  its own visible change.
- If the repo has no test suite at all, this skill doesn't apply — use the
  no-suite fallback in CLAUDE.md Verification instead of inventing a
  harness unasked.
