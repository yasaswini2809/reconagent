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

🚧 In progress — Day 1 of 8 (data layer complete)

## Setup

```bash
pip install -r requirements.txt
python generate_data.py --n 60 --seed 42
```

## Results

_(to be filled in once the pipeline is complete)_
- Match rate:
- Precision / Recall vs ground truth:
- LLM cost per 1,000 transactions:
- % of records escalated to human review:
