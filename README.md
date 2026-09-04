# ReconAgent — Automated Order-to-Settlement Reconciliation

Built for the Razorpay AI Builder Buildathon — Track 04: AI Finance Controller

## The problem

Merchants reconcile every transaction across three sources — the Razorpay
settlement report, their internal order ledger, and the bank statement — to
confirm they were paid correctly. Done by hand, this is slow, and the
exceptions (timing lags, fee errors, duplicates, rounding, partial refunds)
are exactly where money quietly leaks.

## What this does

A 4-agent pipeline closes the reconciliation loop on a real 60-record batch
and reports an honest match rate plus an unresolved exception list — built
specifically to answer three questions raised on an earlier version of this
idea: **cost at scale, human oversight, and model choice.** Full technical
detail, real measured numbers, and the honest "what broke" findings are in
[`ARCHITECTURE.md`](./ARCHITECTURE.md).

| Agent | File | Role | LLM calls |
|---|---|---|---|
| Ingestion | `agents/ingestion_agent.py` | Parses & normalizes all 3 raw sources | 0 |
| Reconciliation | `agents/reconciliation_agent.py` | 10 priority-ordered deterministic rules | 0 |
| Exception Triage | `agents/exception_triage_agent.py` | Ranks candidate matches for unresolved orphan bank credits only (Gemini) | 1 per orphan |
| Governance & Audit | `agents/governance_agent.py`, `audit_trail.py` | Classifies every case, enforces human review, logs an immutable audit trail | 0 |

## Status

✅ All stages complete — ingestion, deterministic reconciliation, LLM
exception triage, governance/audit trail, and a real end-to-end pipeline run
against the actual dataset.

## Setup

```bash
pip install -r requirements.txt
python generate_data.py --n 60 --seed 42

# Full end-to-end pipeline (real data, real Gemini calls if GEMINI_API_KEY is set):
python run_pipeline.py

# Individual stages / test suites:
python agents/reconciliation_agent.py
python tests/test_reconciliation.py
python tests/test_ingestion_edge_cases.py
python tests/test_exception_triage.py
python tests/test_governance.py
```

## Real results (from an actual `run_pipeline.py` run, not projected)

| Metric | Value |
|---|---|
| Total payments | 60 |
| Deterministically resolved (MATCHED + RECONCILED_WITH_TOLERANCE) | 29 |
| Genuine exceptions | 31 |
| Orphan bank credits (bank-side, unlinked to any payment) | 3 |
| Cases requiring human review | 34 |
| LLM calls made | 3 (only the unresolved orphans — 95% of cases never touch an LLM) |
| Cost | $0 (Gemini free tier); token usage measured and logged, never faked |
| Audit events generated | 66 |

**Exception breakdown:** Duplicate settlement (6) · Fee miscalculation (6) ·
Timing lag (8) · Missing bank entry (3) · Partial refund (8) · Rounding
within tolerance (10, reconciled, not counted as an exception).

- **Monetary tolerance:** ₹0.02, justified by two-stage fee/GST rounding —
  see `agents/reconciliation_agent.py` comments.
- **Timing window:** 2 days, derived from the real gap between normal (0-day)
  and genuine lag (4-6 day) cases in the dataset.
- **LLM result on the real 3 orphans:** correctly returned no plausible
  match in the majority of runs across repeated testing, consistent with
  the ground-truth finding that these orphan amounts are independent random
  noise. One case showed genuine run-to-run variability at a confidence
  boundary — reported honestly in `ARCHITECTURE.md` rather than hidden,
  and it's exactly why governance never lets an LLM recommendation become
  an automatic decision.

## Known limitations (documented, not hidden)

- `MISSING_SETTLEMENT` and order-vs-gross `AMOUNT_MISMATCH` have zero
  coverage in the real dataset — implemented and unit-tested, never
  exercised by real data.
- Date parsing assumes ISO format (YYYY-MM-DD).
- The LLM triage layer is non-deterministic under the current Gemini API
  (temperature control isn't available) — governance treats this as
  something to manage via mandatory human review, not a defect to hide.
- Exact Gemini per-token pricing could not be verified with confidence at
  submission time; cost is reported as measured token usage plus an
  honestly-`null` dollar estimate, never a guessed number.

## Design validation (`data/day4_scenario/`)

Before trusting the LLM triage agent on real data, it was validated against
a separately-audited, leak-checked synthetic scenario built specifically to
test genuine multi-signal ambiguity (conflicting amount/date/narration
evidence) rather than a trivially-solvable case. This is *not* part of the
live pipeline — `run_pipeline.py` runs on the real dataset — it's the
methodology that justified building the LLM agent at all. Full reasoning in
`data/day4_scenario/DESIGN_NOTES_internal.md`.

## Full architecture, real bugs found, and the honest reliability story

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for the complete pipeline
diagram, the explicit cost/oversight/model-choice justification, and every
real bug found while building this — including a ground-truth labeling
defect, a live Gemini 503 handled with a scoped retry, a measured
reproducibility finding, and a stacked-edge-case bug caught by deliberately
adversarial testing.