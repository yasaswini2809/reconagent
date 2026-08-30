# Day 4 Scenario — Design Notes (NOT for LLM consumption)

This file documents the *intended* answer for `scenario.json`, the same way
`answer_key.csv` is kept separate from the reconciliation engine's input.
The LLM agent must never read this file — only `scenario.json`.

## Intended match

`bnk_scenario_004` is designed to plausibly match `pay_420010`.

## Signal-by-signal breakdown (why this is genuinely ambiguous, not trivial)

| Signal | pay_420010 (intended match) | pay_420061 (decoy) |
|---|---|---|
| Amount diff vs orphan (₹19,741.20) | ₹2.52 | ₹25.80 |
| Date gap vs orphan credit (2026-08-25) | 3 days (settled 08-22) | 1 day (settled 08-24) |
| Narration fragment "...0010" | Matches numeric suffix exactly | No match |

**This is deliberately not a clean sweep.** Amount and narration both favor
`pay_420010`; date proximity mildly favors the decoy `pay_420061`. A
reasoning system has to weigh three signals that don't all point the same
way — that's the actual test. `pay_420041` and `pay_420045` are included in
the candidate pool as easy exclusions (amounts off by thousands), to check
that the agent doesn't just default to "closest of two" without genuinely
screening the full candidate set.

## True orphan

`bnk_420027x` (₹13,919.00, 2026-08-19) has no plausible match against any
of the 4 candidates — nearest is `pay_420041` at a ₹2,792 gap, still far
outside any reasonable tolerance. Correct agent behavior: report no
plausible match, not force a low-confidence guess.

## Why deterministic exact-matching is insufficient here

The existing Day 3 reconciliation engine already handles the case where an
orphan's narration contains a clean `pay_XXXXXX` reference (regex-linkable)
or where a bank amount matches settled_amount within the documented ₹0.02
tolerance. Neither applies here by design: the amount diff (₹2.52) is two
orders of magnitude past the ₹0.02 tolerance, and the narration deliberately
omits the `pay_` prefix the ingestion regex requires. No fixed rule or
tolerance threshold can resolve this without either (a) widening tolerance
so far it would create false positives elsewhere in the real dataset, or
(b) hardcoding narration-parsing heuristics that don't generalize.

## Why the LLM has a legitimate reasoning role here

The task is genuinely multi-signal weighing with a partially-conflicting
signal (date), expressed against unstructured text (the narration
fragment) — not a lookup, not a formula, not something a single tolerance
threshold can resolve. It also requires producing a human-readable
justification a controller can act on, which is a real product need, not
just internal scoring.