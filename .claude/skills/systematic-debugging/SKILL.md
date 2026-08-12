---
name: systematic-debugging
description: A root-cause debugging loop — reproduce, isolate, hypothesize, test one change at a time — instead of stacking speculative patches. Use when something fails and the cause isn't obvious, when the user reports a bug, flaky behavior, or "it worked before", or after a first fix attempt didn't work.
---

# Systematic debugging

Find the cause, then fix the cause. A fix applied before the cause is
understood is a guess, and stacked guesses are how codebases rot
(CLAUDE.md: Debugging discipline).

## Loop

1. **Reproduce** — get a reliable, minimal trigger. No reproduction means
   you're not debugging yet, you're collecting evidence toward one.
2. **Read the actual error** — the full message, the stack, the logs. Most
   hunts end here; don't skim past the line that names the cause.
3. **Isolate** — cut the search space in half each move: git bisect,
   disable half the pipeline, swap in a known-good input. Find the last
   state that worked and the first that didn't.
4. **Hypothesize** — state the suspected cause in one sentence specific
   enough to be wrong. "Something async" is not a hypothesis.
5. **Test it** — the smallest change or probe that confirms or kills the
   hypothesis. One variable at a time; revert probes that taught you
   something but aren't the fix.
6. **Fix the cause**, add the regression test, then re-run the original
   reproduction to prove it's gone.

## Rules

- After a failed fix: revert to known-good and re-diagnose — don't patch
  the patch.
- Two clean, understood attempts both failed → stop and get a second
  opinion (per CLAUDE.md), not a third guess.
- The bug's lesson (wrong assumption, footgun) goes in `.claude/repo.md`
  under `## Learned`.
