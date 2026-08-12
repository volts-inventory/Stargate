---
name: executing-plans
description: Executes a written implementation plan step by step with a verification checkpoint after each step. Use when a plan already exists — from writing-plans, Plan Mode, an issue, or a doc — and the user says to proceed, implement, execute, or continue it.
---

# Executing plans

Work the plan one step at a time. The plan is the contract; drift is either
a plan bug (fix the plan, say so) or an execution bug (fix the work).

## Loop, per step

1. Do exactly the step — not the step plus improvements you noticed.
2. Run the step's verify check. It must pass before the next step starts.
3. Mark progress where the user can see it (task list or one status line).

## When reality disagrees with the plan

- Small mismatch (wrong filename, renamed symbol): fix in place, note it.
- Real mismatch (a step's assumption is false, an approach can't work):
  STOP. Update the plan with the user before writing more code on top of a
  broken assumption. Improvised recovery mid-plan is how plans rot into
  patch stacks.

## Rules

- Never skip a verify checkpoint to save time; an unverified step poisons
  every step after it.
- Things learned mid-execution that future sessions need go in
  `.claude/repo.md` under `## Learned`.
- Finished means every step's check passed and the final state matches the
  plan's goal — then report what you ran and what you didn't, per
  CLAUDE.md Verification.
