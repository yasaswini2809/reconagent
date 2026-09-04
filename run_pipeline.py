"""
run_pipeline.py

Day 6: END-TO-END PIPELINE ON REAL DATA

Chains: Ingestion -> Deterministic Reconciliation -> Exception Triage (LLM)
-> Governance -> Audit Trail, run against the ACTUAL 60-record dataset
(data/settlement_report.csv, data/order_ledger.csv, data/bank_statement.csv)
-- NOT the constructed Day 4 ambiguity scenario.

This produces the real, honest, end-to-end numbers: match rate, exception
breakdown, and (if an API key is available) real LLM triage results on the
actual 3 orphan bank transactions against the actual 3 missing-bank-entry
payments.

Does NOT modify any Day 1-5 file. Only imports and calls their existing
public functions -- exactly the same pattern governance_agent.py already
uses against reconciliation_agent.py.

Run:
    python run_pipeline.py

If GEMINI_API_KEY is not set, the triage step is explicitly SKIPPED and
reported as skipped -- never silently faked or omitted without explanation.
"""

import os
import sys
import json
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agents.reconciliation_agent import run_reconciliation
from agents.ingestion_agent import run_ingestion
from agents.exception_triage_agent import triage_orphan, call_llm
from agents.governance_agent import run_governance, generate_report
from audit_trail import get_audit_trail


def build_real_candidates(reconciliation_results, data_dir="data"):
    """
    Builds the candidate list for triage in the same schema
    exception_triage_agent.triage_orphan() expects, sourced from REAL data.

    reconciliation_agent's payment_results dicts don't carry settlement_id/
    gross_amount/settled_amount/settlement_date (see reconciliation_agent.py
    build_result()) -- so this re-runs ingestion (read-only, same as
    reconciliation_agent.py does internally) to pull those fields directly
    from the raw settlement data, for every payment Day 3 classified as
    MISSING_BANK_ENTRY.
    """
    ingested = run_ingestion(data_dir)
    settlement_df = ingested["settlement"]

    missing_bank_payment_ids = {
        r["payment_id"] for r in reconciliation_results["payment_results"]
        if r["exception_type"] == "MISSING_BANK_ENTRY"
    }

    candidates = []
    for _, row in settlement_df.iterrows():
        if row["payment_id"] in missing_bank_payment_ids:
            candidates.append({
                "payment_id": row["payment_id"],
                "order_id": row["order_id"],
                "settlement_id": row["settlement_id"],
                "gross_amount": float(row["gross_amount"]) if row["gross_amount"] is not None else None,
                "settled_amount": float(row["settled_amount"]) if row["settled_amount"] is not None else None,
                "settlement_date": row["settlement_date"].strftime("%Y-%m-%d") if row["settlement_date"] is not None else None,
                "status": row["status"],
            })
    return candidates


def run_real_triage(reconciliation_results, data_dir="data"):
    """
    Runs the LLM Exception Triage Agent against the REAL orphan bank
    transactions and REAL missing-bank-entry candidates from Day 3 -- an
    unbiased test, since we already know from the Day 3 audit that these
    orphan amounts are independent random noise with no true match.

    Requires GEMINI_API_KEY. If missing, returns an explicit skipped
    marker with a reason -- never fakes or silently omits the step.
    """
    if not os.environ.get("GEMINI_API_KEY"):
        return {
            "skipped": True,
            "reason": "GEMINI_API_KEY not set -- triage step skipped, not faked.",
            "results": [],
        }

    candidates = build_real_candidates(reconciliation_results, data_dir)
    orphans = reconciliation_results["orphan_bank_transactions"]

    results = []
    for orphan in orphans:
        orphan_for_triage = {
            "bank_txn_id": orphan["bank_txn_id"],
            "credited_amount": float(orphan["credited_amount"]),
            "credit_date": orphan["credit_date"],
            "narration": orphan["narration"],
        }
        result = triage_orphan(orphan_for_triage, candidates, llm_call_fn=call_llm)
        results.append(result)

    return {"skipped": False, "reason": None, "results": results}


def run_full_pipeline(data_dir="data"):
    print("=" * 60)
    print("RECONAGENT -- FULL END-TO-END PIPELINE (REAL DATA)")
    print("=" * 60)

    print("\n[1/4] Ingestion + Deterministic Reconciliation...")
    reconciliation_results = run_reconciliation(data_dir)
    total = len(reconciliation_results["payment_results"])
    print(f"      {total} payments processed.")

    print("\n[2/4] Exception Triage (LLM) on REAL orphan bank transactions...")
    triage_outcome = run_real_triage(reconciliation_results, data_dir)
    if triage_outcome["skipped"]:
        print(f"      SKIPPED: {triage_outcome['reason']}")
    else:
        print(f"      {len(triage_outcome['results'])} orphan(s) triaged.")

    print("\n[3/4] Governance & Audit Trail...")
    governance_results = run_governance(reconciliation_results, triage_results=triage_outcome["results"])

    print("\n[4/4] Generating report...")
    report = generate_report(governance_results)

    return {
        "reconciliation_results": reconciliation_results,
        "triage_outcome": triage_outcome,
        "governance_results": governance_results,
        "report": report,
    }


def print_final_summary(pipeline_output):
    report = pipeline_output["report"]
    triage_outcome = pipeline_output["triage_outcome"]
    recon = pipeline_output["reconciliation_results"]

    print("\n" + "=" * 60)
    print("FINAL SUBMISSION SUMMARY")
    print("=" * 60)
    s = report["summary"]
    print(f"Total payments processed: {s['total_payments_processed']}")
    print(f"Total orphans processed: {s['total_orphans_processed']}")
    print(f"Deterministically resolved (MATCHED + RECONCILED_WITH_TOLERANCE): {s['deterministically_resolved']}")
    print(f"Cases requiring human review: {s['cases_requiring_human_review']}")
    print(f"Total in review queue: {s['total_in_review_queue']}")
    print(f"Audit events generated: {s['audit_events_generated']}")

    print("\nOutcomes breakdown:")
    for outcome, count in report["outcomes_breakdown"].items():
        if count > 0:
            print(f"  {outcome}: {count}")

    print("\nException type breakdown (Day 3 deterministic engine):")
    breakdown = {}
    for r in recon["payment_results"]:
        if r["exception_type"]:
            breakdown[r["exception_type"]] = breakdown.get(r["exception_type"], 0) + 1
    for etype, count in sorted(breakdown.items()):
        print(f"  {etype}: {count}")
    print(f"  ORPHAN_BANK_CREDIT (bank-side, independent of payments): {len(recon['orphan_bank_transactions'])}")

    print("\nLLM Exception Triage (REAL orphans, not the Day 4 scenario):")
    if triage_outcome["skipped"]:
        print(f"  SKIPPED -- {triage_outcome['reason']}")
    else:
        for r in triage_outcome["results"]:
            top = r["ranked_candidates"][0]["payment_id"] if r["ranked_candidates"] else "none"
            print(f"  {r['bank_txn_id']}: {r['recommendation']} (confidence {r['confidence']:.2f}, top candidate: {top})")
        tin = [r["llm_usage"]["input_tokens"] for r in triage_outcome["results"] if r["llm_usage"]["input_tokens"] is not None]
        tout = [r["llm_usage"]["output_tokens"] for r in triage_outcome["results"] if r["llm_usage"]["output_tokens"] is not None]
        if tin and tout:
            print(f"  Total tokens: {sum(tin) + sum(tout)} (input {sum(tin)}, output {sum(tout)})")
        print(f"  Actual charged cost on free tier: $0.00")

    print("\n" + "=" * 60)


def save_results(pipeline_output, out_dir="results"):
    """Saves the full pipeline output as a single JSON artifact -- the
    submission numbers, not a demo of the pieces. Always overwrites
    results/latest_pipeline_run.json; also keeps a timestamped copy."""
    os.makedirs(out_dir, exist_ok=True)

    triage_outcome = pipeline_output["triage_outcome"]
    serializable = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report": pipeline_output["report"],
        "payment_results": pipeline_output["reconciliation_results"]["payment_results"],
        "orphan_bank_transactions": pipeline_output["reconciliation_results"]["orphan_bank_transactions"],
        "triage_skipped": triage_outcome["skipped"],
        "triage_skip_reason": triage_outcome["reason"],
        "triage_results": triage_outcome["results"],
    }

    latest_path = os.path.join(out_dir, "latest_pipeline_run.json")
    timestamped_path = os.path.join(
        out_dir, f"pipeline_run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    )

    for path in (latest_path, timestamped_path):
        with open(path, "w") as f:
            json.dump(serializable, f, indent=2, default=str)

    print(f"\nResults saved to {latest_path}")
    return latest_path


if __name__ == "__main__":
    output = run_full_pipeline()
    print_final_summary(output)
    save_results(output)