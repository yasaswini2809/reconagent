# ReconAgent — Automated Order-to-Settlement Reconciliation

Built for the Razorpay AI Builder Buildathon — Track 04: AI Finance Controller

## The problem

Merchants reconcile every transaction across three sources — the Razorpay
settlement report, their internal order ledger, and the bank statement — to
confirm they were paid correctly. Done by hand, this is slow, and the
exceptions (timing lags, fee errors, duplicates, rounding, partial refunds)
are exactly where money quietly leaks.

## What this does

A 4-agent pipeline closes the reconciliation loop on a 60-record synthetic
batch and reports an honest match rate plus an unresolved exception list —
built specifically to answer three questions raised on an earlier version
of this idea: **cost at scale, human oversight, and model choice.**

| Agent | Role | LLM calls? |
|---|---|---|
| Ingestion | Parses & normalizes all 3 sources | No |
| Deterministic Matcher | Rule-based matching (ID, amount, date window) | No |
| Exception Triage | Classifies *only* unmatched records, with confidence | Yes (only here) |
| Governance & Reporting | Routes low-confidence cases to human review; never auto-resolves money | No |

## Status

✅ Day 1 — synthetic data generation with injected errors, complete
✅ Day 2 — Ingestion Agent, complete (10/10 edge-case tests passing)
✅ Day 3 — Deterministic Reconciliation Engine, complete (14/14 tests passing)
🎯 Day 4 scenario designed and audited (LLM Exception Triage Agent) — agent implementation not yet started

## Setup

```bash
pip install -r requirements.txt
python generate_data.py --n 60 --seed 42
python agents/ingestion_agent.py
python agents/reconciliation_agent.py
```

## Results (Day 3 deterministic baseline, 60-record batch)

| Outcome | Count |
|---|---|
| MATCHED (clean) | 19 |
| RECONCILED_WITH_TOLERANCE (rounding ≤ ₹0.02) | 10 |
| Genuine EXCEPTION | 31 |
| — Duplicate settlement | 6 |
| — Fee miscalculation | 6 |
| — Timing lag (>2 day bank credit gap) | 8 |
| — Missing bank entry | 3 |
| — Partial refund (flagged for review) | 8 |
| Orphan bank credits (bank-side, unlinked) | 3 |

- **Monetary tolerance:** ₹0.02 (justified by two-stage fee/GST rounding, not fit to the answer key — see `agents/reconciliation_agent.py` comments)
- **Timing window:** 2 days (normal gaps are always 0 days; genuine lag cases are always 4-6 days in this dataset)
- **Cost:** $0 — zero LLM calls anywhere in the pipeline so far. Every classification traces to a deterministic rule.

## Known limitations (found during audit, documented honestly)

- Date parsing assumes ISO format (YYYY-MM-DD); ambiguous formats like DD/MM would need explicit format specification to avoid misparsing.
- `MISSING_SETTLEMENT` and order-vs-gross `AMOUNT_MISMATCH` have zero coverage in the real 60-record dataset — implemented and unit-tested, but never exercised by real data.
- The synthetic ground truth (`answer_key.csv`) mislabels 3 payments as `orphan_bank_credit` when they are actually clean at the payment level; the true orphan facts are 3 independent unlinked bank transactions. Documented, not silently patched.

## Day 4 (in design)

A separate, audited scenario (`data/day4_scenario/`) tests whether an LLM can
triage genuinely ambiguous orphan-bank-credit-to-missing-payment matches —
scoped narrowly after an honest review found most other exception categories
already fully explained by deterministic rules, with no real ambiguity for
an LLM to add value on.