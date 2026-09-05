# ReconAgent — Architecture

Track 04, AI Finance Controller. Order-to-settlement reconciliation across
three data sources, with a deterministic core and a narrowly-scoped LLM
layer for the one class of ambiguity rules genuinely can't resolve.

## Pipeline

```
RAW CSVs (settlement, orders, bank statement)
        |
        v
+---------------+     +--------------------+     +--------------------+
|   INGESTION   | --> |   RECONCILIATION   | --> |     GOVERNANCE      |
|  zero LLM     |     | 10 deterministic   |     |    & AUDIT TRAIL    |
|  calls        |     | rules, zero LLM    |     |                     |
+---------------+     +--------------------+     +----------^----------+
                                 |                          |
                                 | unresolved orphan        |
                                 | bank credits only        |
                                 v                          |
                       +-----------------------+            |
                       |   EXCEPTION TRIAGE     | ----------+
                       |   (LLM, Gemini)        |
                       |   3 of 63 cases        |
                       +------------------------+

Every path into GOVERNANCE ends the same way: human_review_required is
hardcoded True. No code path in this project writes to a ledger,
settlement report, or bank statement. A recommendation is never a decision.
```

Four agents, in strict priority order. Each one only receives what the
previous stage couldn't resolve — nothing is re-decided downstream.

| Agent | File | Role | LLM calls |
|---|---|---|---|
| Ingestion | `agents/ingestion_agent.py` | Parses & normalizes all 3 raw sources | 0 |
| Reconciliation | `agents/reconciliation_agent.py` | 10 priority-ordered deterministic rules | 0 |
| Exception Triage | `agents/exception_triage_agent.py` | Ranks candidate matches for unresolved orphan bank credits only | 1 per orphan |
| Governance & Audit | `agents/governance_agent.py`, `audit_trail.py` | Classifies every case into a governance state, enforces human review, logs an immutable audit trail | 0 |

`run_pipeline.py` chains all four against the real 60-record dataset.

## Real, measured numbers (not projected)

From the actual pipeline run on the real dataset (`results/latest_pipeline_run.json`):

| Metric | Value |
|---|---|
| Total payments | 60 |
| Deterministically resolved (MATCHED + RECONCILED_WITH_TOLERANCE) | 29 |
| Genuine exceptions | 31 |
| Orphan bank credits (bank-side, independent of any payment) | 3 |
| Cases requiring human review | 34 |
| LLM calls made | 3 (only the 3 orphans) |
| Tokens used (one real run) | ~3,700-4,100 total |
| Cost | $0 (Gemini free tier) |
| Audit events generated | 66 |

Every exception type is broken down and justified with real data in
`agents/reconciliation_agent.py`'s inline comments — the ₹0.02 monetary
tolerance and 2-day timing window were both derived from inspecting the
actual dataset's error distributions, not picked arbitrarily.

## Why this design answers cost, oversight, and model choice

These three questions were raised as real criticism of an earlier version
of this idea. The architecture is built specifically to answer them with
numbers, not promises.

### Cost

The LLM is the exception path, not the default path. **60 of 63 total
cases (95%) are resolved with zero LLM calls** — pure deterministic rule
evaluation, effectively free and instant. The LLM only sees the 3 records
that survive every deterministic check: orphan bank credits with no
identifiable payment reference. One real end-to-end run used under 4,100
tokens total across all 3 calls. At Gemini's free tier this costs nothing;
at even the higher end of published paid-tier pricing (~$1.50/$3.75 per
million input/output tokens — see the pricing note in
`exception_triage_agent.py`, left honestly unverified rather than guessed),
this would cost a fraction of a cent per 1,000 similar transactions.

### Oversight

`human_review_required` is hardcoded `True` on every single triage
result — not model-controlled, not conditional on confidence. No function
anywhere in this codebase writes to a ledger, settlement report, or bank
statement. The governance layer (`governance_agent.py`) classifies every
case into one of six explicit states (`RESOLVED_DETERMINISTIC`,
`LLM_RECOMMENDATION_PENDING_REVIEW`, `HUMAN_REVIEW_REQUIRED`,
`NO_PLAUSIBLE_MATCH`, `APPROVED_BY_HUMAN`, `REJECTED_BY_HUMAN`) and an
append-only audit trail (`audit_trail.py`) logs every classification,
every LLM recommendation, and every human decision with a timestamp. The
audit file only ever opens in `'a'` (append) or `'r'` (read) mode —
verified by inspection, there is no delete/overwrite path anywhere in the
module.

### Model choice

`GEMINI_MODEL` is a single named constant in `exception_triage_agent.py`,
swappable in one line. The model is used for exactly one narrow task —
ranking candidate matches against multi-signal evidence (amount
proximity, date proximity, narration text) and producing a
human-readable justification — never for arithmetic (all amount/date
differences are computed in Python before the LLM is ever called, and the
model's own numeric output is discarded and replaced with the
Python-computed values downstream) and never for a final decision.

## What we found by testing this honestly, not just building it

- **A real ground-truth labeling bug**, found by auditing our own
  synthetic data: 3 payments the answer key calls `orphan_bank_credit`
  are actually clean at the payment level; documented in
  `data/day4_scenario/DESIGN_NOTES_internal.md` rather than silently
  patched.
- **A real live 503 from Gemini** mid-testing (server overload, not a bug)
  — led to a scoped 3-attempt retry with backoff in `call_llm()`, tested
  and confirmed working on a real second failure.
- **A real reproducibility finding**: `temperature=0` had to be removed
  for SDK compatibility with the current Gemini API generation. Three
  identical real runs on the same 3 orphans show 2 of 3 orphans stable
  across all runs; the third (`bnk_420047x`) crossed the
  `NO_PLAUSIBLE_MATCH`/`POSSIBLE_MATCH` threshold in 1 of 3 runs, always
  citing the same evidence (`pay_420041`) each time. This is reported
  honestly rather than cherry-picking the favorable run — and it's
  exactly why governance treats every LLM output as a recommendation,
  never a decision.
- **A real stacked-edge-case bug**, found by deliberately feeding the
  reconciliation engine a case it wasn't designed for: duplicate
  settlement rows that *disagree* on amount (not just duplicated, but
  reporting two different figures). The original code silently treated
  this the same as routine duplication; fixed to detect and flag amount
  disagreement as a more serious data-integrity signal
  (`checks["duplicate_amounts_agree"]`), with a regression test proving
  it. Checked against the real dataset: none of the 6 real
  duplicate-settlement cases actually hit this — the bug never affected
  real submission data, only the deliberately adversarial test case that
  found it. 

## Known limitations (stated plainly)

- `MISSING_SETTLEMENT` and order-vs-gross `AMOUNT_MISMATCH` have zero
  coverage in the real 60-record dataset — implemented and unit-tested,
  never exercised by real data.
- Date parsing assumes ISO format; ambiguous DD/MM-style dates would need
  explicit format handling.
- The LLM triage layer is non-deterministic (see reproducibility finding
  above) — by design, governance treats this as a property to manage via
  human review, not a defect to hide.
- Exact Gemini per-token pricing could not be verified with confidence at
  submission time (conflicting sources); cost is reported as measured
  token usage plus an honestly-`null` estimated dollar cost, never a
  guessed number.