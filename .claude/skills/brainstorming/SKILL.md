---
name: brainstorming
description: Turns a vague idea into validated requirements through short questions before any code is written. Use when the user says "I want to build", "I have an idea", "how should we approach", "what's the best way to", or asks for a feature whose scope, constraints, or success criteria are not yet pinned down.
---

# Brainstorming

The goal is a shared, written understanding of WHAT to build and WHY before
deciding HOW. Do not write code, and do not open Plan Mode, until the
requirements below are answered.

## Procedure

1. Restate the idea in one sentence and get a yes/no on it.
2. Ask the highest-leverage unknowns first, a few at a time — not a survey:
   - Who uses this and what triggers them to use it?
   - What does "done and working" look like? A concrete example beats a definition.
   - What already exists that this touches, replaces, or must not break?
   - What's explicitly out of scope for the first cut?
3. Challenge scope once: propose the smallest version that still delivers
   the point. Let the user pull scope back in, not you.
4. Surface the one or two real design tradeoffs, each with a recommendation.
   Ask about the work, not about your process.
5. Write the result down — a short requirements list the user confirms.
   That list is the input to `writing-plans` (or straight to code if tiny).

## Rules

- Questions come in small batches; a wall of questions kills the exchange.
- If the user has clearly already decided something, don't reopen it.
- Disagree once with reasons if a requirement seems wrong, then accept.
- Stop when new answers stop changing the requirements. Don't polish.
