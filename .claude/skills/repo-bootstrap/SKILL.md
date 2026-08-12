---
name: repo-bootstrap
description: Records a repo's real build/lint/test commands into .claude/repo.md, split into fast and slow. Use at the start of the first session in any repo where .claude/repo.md is missing, or where its "## Dev commands" section is absent or not split into fast and slow — the Verification rule in CLAUDE.md depends on that split existing.
---

# Repo bootstrap

Run this once per repo. It is finished when `.claude/repo.md` exists with a
`## Dev commands` section split into fast and slow, and a `## Learned`
heading (may be empty).

## Why the split matters

Verification says slow work needs the user's go-ahead. Without a fast/slow
split, "anything marked slow" resolves to an empty set and every session is
back to guessing — so an unsplit section is a bootstrap that hasn't
finished, not a bootstrap that was skipped.

## Procedure

1. Find the repo's real commands. Check README, CONTRIBUTING, Makefile,
   `package.json` scripts, `pyproject.toml`, CI config.
2. Record them verbatim under `## Dev commands` in `.claude/repo.md`. Start
   the file with a header noting it is per-repo and must not be copied to
   other repos.
3. Split into:
   - **Fast** — safe to run unprompted after a change. Syntax checks,
     typechecks, single-file or single-test runs, lint.
   - **Slow** — needs the user's go-ahead. Full suites, full builds, e2e,
     container builds, anything that provisions a stack.
4. Put a rough runtime next to each slow entry. If you can't measure it, say
   "runtime unmeasured" rather than guessing a number.
5. Include the single-test / single-file invocation under Fast. Verification
   requires running the one test covering a change, so that command has to
   be written down.
6. Add an empty `## Learned` heading at the bottom — other rules append
   repo-specific lessons under it.

## Getting the invocation right

A fresh clone often has no system-level toolchain. A recorded command
failing with "not found" usually means it needs the repo's own runner
(`uv run …`, `npm ci` first, a virtualenv) rather than that the command is
wrong. Record the working invocation, prefix and all.
