---
name: writing-plans
description: Writes a step-by-step implementation plan from agreed requirements, sized so each step is independently verifiable. Use when requirements are settled and the work spans multiple files or sessions, when the user asks for a plan or roadmap, or inside Plan Mode to structure the plan CLAUDE.md requires for high-blast-radius work.
---

# Writing plans

A plan is a sequence of small, verifiable steps a fresh session could
execute without re-deriving your reasoning. Write it before touching code.

## Structure

For each step:

1. **Goal** — one sentence, observable outcome.
2. **Files** — the specific files to create or edit.
3. **Verify** — the exact fast check that proves the step landed (a test,
   a typecheck, a command from `.claude/repo.md` Dev commands).

Order steps so the system works after every step — no step may leave the
build red for the next one to fix. Put risky or unknown steps first; they
are the ones that invalidate the rest of the plan.

## Rules

- Steps sized to roughly one commit each. A step you can't verify is two
  steps, or it's missing a test.
- Name the tradeoffs you already decided and why — the plan is also the
  record of the decisions.
- List what is explicitly NOT in this plan.
- If a step depends on something unverified (an API's behavior, a library
  capability), the first step is verifying it, not assuming it.
- Keep the plan in the conversation or where the user asks — don't scatter
  planning files through the repo unrequested.

Hand the finished plan to `executing-plans`.
