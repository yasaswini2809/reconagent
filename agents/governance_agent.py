"""
agents/governance_agent.py

Agent 4 of 4: GOVERNANCE & REPORTING LAYER

Governance Principle: NEVER auto-resolve money.

This layer sits ABOVE Days 3 and 4, consuming their outputs and determining
the governance state of each case. It maintains three key contracts:

1. Deterministic cases (Day 3 MATCHED/RECONCILED_WITH_TOLERANCE) can be
   recorded as system-resolved/classified.

2. LLM recommendations (Day 4) are ONLY recommendations. They remain
   HUMAN_REVIEW_REQUIRED until a human explicitly approves them.

3. Low-confidence, ambiguous, or unmatched cases (NO_PLAUSIBLE_MATCH) enter
   a human-review queue requiring explicit human attention.

The governance layer does NOT re-reconcile. It consumes the outputs of
reconciliation_agent.py and exception_triage_agent.py, determines governance
state, routes cases to human review if needed, and maintains an audit trail.

Run standalone:
    python agents/governance_agent.py
"""

import os
import sys
from datetime import datetime, timezone
from enum import Enum

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit_trail import get_audit_trail


# =====================================================================
# GOVERNANCE STATE DEFINITIONS
# =====================================================================

class GovernanceState(Enum):
    """Governance outcome states for all cases."""
    RESOLVED_DETERMINISTIC = "RESOLVED_DETERMINISTIC"
    LLM_RECOMMENDATION_PENDING_REVIEW = "LLM_RECOMMENDATION_PENDING_REVIEW"
    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
    NO_PLAUSIBLE_MATCH = "NO_PLAUSIBLE_MATCH"
    APPROVED_BY_HUMAN = "APPROVED_BY_HUMAN"
    REJECTED_BY_HUMAN = "REJECTED_BY_HUMAN"


class ConfidencePolicy:
    """
    Confidence thresholds that determine governance routing.
    
    These are NOT probability statements. They represent:
    - For deterministic: 1.0 (rule-based certainty, always 1.0)
    - For LLM: model's self-assessed confidence score
    
    Thresholds:
    - High confidence (>= 0.80): Can remain LLM_RECOMMENDATION_PENDING_REVIEW
      (still requires human approval before financial action, but routing is
       for standard review queue)
    - Medium confidence (0.50-0.79): HUMAN_REVIEW_REQUIRED (flagged for
      escalated review)
    - Low confidence (< 0.50): HUMAN_REVIEW_REQUIRED (flagged urgently)
    """
    HIGH_CONFIDENCE_THRESHOLD = 0.80
    MEDIUM_CONFIDENCE_THRESHOLD = 0.50


# =====================================================================
# HUMAN REVIEW QUEUE MANAGEMENT
# =====================================================================

class HumanReviewQueue:
    """
    In-memory human-review queue. Maintains cases requiring human attention.
    
    Cases in the queue are NOT modified directly. A human makes an explicit
    approval/rejection decision, which generates an audit event and moves
    the case state.
    """
    
    def __init__(self):
        """Initialize the review queue."""
        self.queue = {}  # case_id -> review_item
        self.decisions = {}  # case_id -> {"decision": "approved"|"rejected", ...}
    
    def add_case(self, case_id, case_type, exception_type, recommendation, confidence, reason):
        """
        Add a case to the human-review queue.
        
        Args:
            case_id: Unique identifier (payment_id or bank_txn_id)
            case_type: "DETERMINISTIC_EXCEPTION" | "LLM_TRIAGE" | "ORPHAN_BANK"
            exception_type: The exception classification
            recommendation: LLM recommendation if applicable
            confidence: Confidence score
            reason: Explanation for escalation
        """
        self.queue[case_id] = {
            "case_id": case_id,
            "case_type": case_type,
            "exception_type": exception_type,
            "recommendation": recommendation,
            "confidence": confidence,
            "reason": reason,
            "added_at": datetime.now(timezone.utc).isoformat(),
        }
    
    def get_pending_cases(self):
        """
        Get all pending cases in the queue.
        
        Returns:
            List of review items
        """
        return [
            item for case_id, item in self.queue.items()
            if case_id not in self.decisions
        ]
    
    def record_decision(self, case_id, decision, matched_id=None, notes=None):
        """
        Record a human decision on a queued case.
        
        Args:
            case_id: Case being decided
            decision: "approved" or "rejected"
            matched_id: If approved, the matched payment_id (for LLM recommendations)
            notes: Human notes/explanation
            
        Returns:
            Decision record
        """
        if decision not in ("approved", "rejected"):
            raise ValueError(f"Invalid decision: {decision}")
        
        self.decisions[case_id] = {
            "case_id": case_id,
            "decision": decision,
            "matched_id": matched_id,
            "notes": notes,
            "decided_at": datetime.now(timezone.utc).isoformat(),
        }
        
        return self.decisions[case_id]
    
    def get_decision(self, case_id):
        """Get a recorded decision for a case."""
        return self.decisions.get(case_id)
    
    def summary(self):
        """Get summary of queue status."""
        pending = self.get_pending_cases()
        return {
            "total_in_queue": len(self.queue),
            "pending_decisions": len(pending),
            "decisions_made": len(self.decisions),
            "pending_cases": pending,
        }


# =====================================================================
# GOVERNANCE CLASSIFICATION ENGINE
# =====================================================================

def classify_payment_result(payment_result):
    """
    Classify a Day 3 payment reconciliation result into governance state.
    
    Args:
        payment_result: Dict from reconciliation_agent.py payment_results
        
    Returns:
        Dict with governance classification and audit info
    """
    audit_trail = get_audit_trail()
    payment_id = payment_result["payment_id"]
    status = payment_result["status"]
    
    # Deterministic results: MATCHED or RECONCILED_WITH_TOLERANCE
    if status in ("MATCHED", "RECONCILED_WITH_TOLERANCE"):
        governance_state = GovernanceState.RESOLVED_DETERMINISTIC.value
        
        audit_trail.log_event(
            case_id=payment_id,
            outcome=governance_state,
            event_type="DETERMINISTIC_CLASSIFICATION",
            details={
                "rule": payment_result["exception_type"] or "CLEAN_MATCH",
                "exception_type": payment_result["exception_type"],
                "reason": payment_result["reason"],
                "confidence": 1.0,
            }
        )
        
        return {
            "payment_id": payment_id,
            "governance_state": governance_state,
            "classification": {
                "status": status,
                "exception_type": payment_result["exception_type"],
                "reason": payment_result["reason"],
                "confidence": 1.0,
                "classified_at": datetime.now(timezone.utc).isoformat(),
            },
            "requires_human_review": False,
        }
    
    # Exceptions that cannot be auto-resolved
    if status == "EXCEPTION":
        governance_state = GovernanceState.HUMAN_REVIEW_REQUIRED.value
        
        audit_trail.log_event(
            case_id=payment_id,
            outcome=governance_state,
            event_type="DETERMINISTIC_CLASSIFICATION",
            details={
                "rule": payment_result["exception_type"],
                "exception_type": payment_result["exception_type"],
                "reason": payment_result["reason"],
                "confidence": 1.0,
            }
        )
        
        return {
            "payment_id": payment_id,
            "governance_state": governance_state,
            "classification": {
                "status": status,
                "exception_type": payment_result["exception_type"],
                "reason": payment_result["reason"],
                "confidence": 1.0,
                "classified_at": datetime.now(timezone.utc).isoformat(),
            },
            "requires_human_review": True,
            "reason_for_review": f"Deterministic exception: {payment_result['exception_type']}",
        }
    
    # Should never reach here
    raise ValueError(f"Unknown payment status: {status}")


def classify_orphan_bank_transaction(orphan):
    """
    Classify a Day 3 orphan bank transaction into governance state.
    
    Orphans are bank transactions with no payment_id link. They are flagged
    for human review because they represent unexplained bank credits.
    
    Args:
        orphan: Dict from reconciliation_agent.py orphan_bank_transactions
        
    Returns:
        Dict with governance classification
    """
    audit_trail = get_audit_trail()
    bank_txn_id = orphan["bank_txn_id"]
    
    governance_state = GovernanceState.HUMAN_REVIEW_REQUIRED.value
    
    audit_trail.log_event(
        case_id=bank_txn_id,
        outcome=governance_state,
        event_type="DETERMINISTIC_CLASSIFICATION",
        details={
            "exception_type": "ORPHAN_BANK_CREDIT",
            "reason": orphan["reason"],
            "confidence": 1.0,
        }
    )
    
    return {
        "bank_txn_id": bank_txn_id,
        "governance_state": governance_state,
        "classification": {
            "status": "ORPHAN",
            "exception_type": "ORPHAN_BANK_CREDIT",
            "credited_amount": orphan["credited_amount"],
            "credit_date": orphan["credit_date"],
            "narration": orphan["narration"],
            "reason": orphan["reason"],
            "confidence": 1.0,
            "classified_at": datetime.now(timezone.utc).isoformat(),
        },
        "requires_human_review": True,
        "reason_for_review": "Orphan bank credit with no linked payment",
    }


def classify_triage_result(triage_result):
    """
    Classify a Day 4 LLM triage result into governance state.
    
    Key principle: An LLM recommendation is NEVER automatically an accounting
    action. It remains in human-review state until explicitly approved.
    
    Routing logic:
    - PROBABLE_MATCH with high confidence: LLM_RECOMMENDATION_PENDING_REVIEW
    - POSSIBLE_MATCH or low confidence: HUMAN_REVIEW_REQUIRED
    - NO_PLAUSIBLE_MATCH: NO_PLAUSIBLE_MATCH (still requires human review
      to confirm the orphan truly cannot be matched)
    
    Args:
        triage_result: Dict from exception_triage_agent.py triage result
        
    Returns:
        Dict with governance classification
    """
    audit_trail = get_audit_trail()
    bank_txn_id = triage_result["bank_txn_id"]
    recommendation = triage_result["recommendation"]
    confidence = triage_result["confidence"]
    
    # NO_PLAUSIBLE_MATCH: truly unresolvable
    if recommendation == "NO_PLAUSIBLE_MATCH":
        governance_state = GovernanceState.NO_PLAUSIBLE_MATCH.value
        
        audit_trail.log_event(
            case_id=bank_txn_id,
            outcome=governance_state,
            event_type="LLM_TRIAGE",
            details={
                "model": "gemini-3.6-flash",
                "confidence": confidence,
                "recommendation": recommendation,
                "llm_usage": triage_result.get("llm_usage"),
            }
        )
        
        return {
            "bank_txn_id": bank_txn_id,
            "governance_state": governance_state,
            "classification": {
                "status": "UNRESOLVABLE",
                "recommendation": recommendation,
                "confidence": confidence,
                "reason": "LLM found no plausible match after evaluating all candidates",
                "classified_at": datetime.now(timezone.utc).isoformat(),
            },
            "requires_human_review": True,
            "reason_for_review": "No plausible match found by LLM; manual investigation needed",
        }
    
    # PROBABLE_MATCH: strong recommendation, but still requires approval
    if recommendation == "PROBABLE_MATCH" and confidence >= ConfidencePolicy.HIGH_CONFIDENCE_THRESHOLD:
        governance_state = GovernanceState.LLM_RECOMMENDATION_PENDING_REVIEW.value
        
        audit_trail.log_event(
            case_id=bank_txn_id,
            outcome=governance_state,
            event_type="LLM_TRIAGE",
            details={
                "model": "gemini-3.6-flash",
                "confidence": confidence,
                "recommendation": recommendation,
                "ranked_candidates": [c["payment_id"] for c in triage_result.get("ranked_candidates", [])],
                "llm_usage": triage_result.get("llm_usage"),
            }
        )
        
        return {
            "bank_txn_id": bank_txn_id,
            "governance_state": governance_state,
            "classification": {
                "status": "RECOMMENDATION_PENDING",
                "recommendation": recommendation,
                "confidence": confidence,
                "top_candidate": triage_result["ranked_candidates"][0] if triage_result["ranked_candidates"] else None,
                "recommended_action": triage_result.get("recommended_action"),
                "classified_at": datetime.now(timezone.utc).isoformat(),
            },
            "requires_human_review": False,  # Queued for standard review, not escalated
            "queued_for_approval": True,
        }
    
    # POSSIBLE_MATCH or low confidence: escalate
    governance_state = GovernanceState.HUMAN_REVIEW_REQUIRED.value
    
    audit_trail.log_event(
        case_id=bank_txn_id,
        outcome=governance_state,
        event_type="LLM_TRIAGE",
        details={
            "model": "gemini-3.6-flash",
            "confidence": confidence,
            "recommendation": recommendation,
            "ranked_candidates": [c["payment_id"] for c in triage_result.get("ranked_candidates", [])],
            "llm_usage": triage_result.get("llm_usage"),
        }
    )
    
    return {
        "bank_txn_id": bank_txn_id,
        "governance_state": governance_state,
        "classification": {
            "status": "AMBIGUOUS",
            "recommendation": recommendation,
            "confidence": confidence,
            "ranked_candidates": triage_result.get("ranked_candidates", []),
            "recommended_action": triage_result.get("recommended_action"),
            "classified_at": datetime.now(timezone.utc).isoformat(),
        },
        "requires_human_review": True,
        "reason_for_review": f"Low-confidence LLM recommendation: {recommendation} at {confidence:.2f}",
        "queued_for_approval": True,
    }


# =====================================================================
# MAIN GOVERNANCE ORCHESTRATION
# =====================================================================

def run_governance(reconciliation_results, triage_results=None):
    """
    Complete governance pipeline: classify all cases and maintain review queue.
    
    Args:
        reconciliation_results: Output dict from reconciliation_agent.run_reconciliation()
        triage_results: List of triage results from exception_triage_agent (optional)
        
    Returns:
        Dict with complete governance state
    """
    triage_results = triage_results or []
    
    audit_trail = get_audit_trail()
    review_queue = HumanReviewQueue()
    
    # Classify all payment results (Day 3)
    payment_classifications = []
    for payment_result in reconciliation_results["payment_results"]:
        classified = classify_payment_result(payment_result)
        payment_classifications.append(classified)
        
        if classified["requires_human_review"]:
            review_queue.add_case(
                case_id=classified["payment_id"],
                case_type="DETERMINISTIC_EXCEPTION",
                exception_type=classified["classification"]["exception_type"],
                recommendation=None,
                confidence=1.0,
                reason=classified.get("reason_for_review", "")
            )
    
    # Classify all orphan bank transactions (Day 3)
    orphan_classifications = []
    for orphan in reconciliation_results["orphan_bank_transactions"]:
        classified = classify_orphan_bank_transaction(orphan)
        orphan_classifications.append(classified)
        
        review_queue.add_case(
            case_id=classified["bank_txn_id"],
            case_type="ORPHAN_BANK",
            exception_type="ORPHAN_BANK_CREDIT",
            recommendation=None,
            confidence=1.0,
            reason=classified.get("reason_for_review", "")
        )
    
    # Classify all triage results (Day 4) - only for orphans
    triage_classifications = []
    for triage_result in triage_results:
        classified = classify_triage_result(triage_result)
        triage_classifications.append(classified)
        
        # Always (re)write the queue entry for this case with the LLM's
        # actual finding. Every triage outcome -- whether routed to the
        # "standard" pending-review bucket or the "escalated" human-review
        # bucket -- still requires a human to see it before any accounting
        # action. Previously this was gated on requires_human_review, which
        # meant high-confidence PROBABLE_MATCH cases (requires_human_review
        # == False, since they're not "escalated") never overwrote the
        # generic pre-triage orphan placeholder entry -- so the human
        # reviewer would see "recommendation: None, confidence: 1.0,
        # reason: 'Orphan bank credit with no linked payment'" instead of
        # the LLM's actual recommendation and confidence. Fixed by always
        # updating the queue entry here, regardless of routing bucket.
        review_queue.add_case(
            case_id=classified["bank_txn_id"],
            case_type="LLM_TRIAGE",
            exception_type="ORPHAN_BANK_CREDIT",
            recommendation=classified["classification"]["recommendation"],
            confidence=classified["classification"]["confidence"],
            reason=(
                classified.get("reason_for_review")
                or classified["classification"].get("recommended_action")
                or "LLM triage recommendation pending human review"
            ),
        )
    
    return {
        "payment_classifications": payment_classifications,
        "orphan_classifications": orphan_classifications,
        "triage_classifications": triage_classifications,
        "review_queue": review_queue,
        "audit_trail": audit_trail,
    }


def generate_report(governance_results):
    """
    Generate a concise operational summary of governance outcomes.
    
    Args:
        governance_results: Output from run_governance()
        
    Returns:
        Dict with summary statistics
    """
    payment_class = governance_results["payment_classifications"]
    orphan_class = governance_results["orphan_classifications"]
    triage_class = governance_results["triage_classifications"]
    review_queue = governance_results["review_queue"]
    audit_trail = governance_results["audit_trail"]
    
    # Count outcomes by governance state
    outcomes = {}
    
    for item in payment_class + orphan_class + triage_class:
        state = item["governance_state"]
        outcomes[state] = outcomes.get(state, 0) + 1
    
    # Get audit statistics
    audit_stats = audit_trail.summarize_statistics()
    
    total_payments = len(payment_class)
    total_orphans = len(orphan_class)
    resolved_count = outcomes.get(GovernanceState.RESOLVED_DETERMINISTIC.value, 0)
    
    report = {
        "summary": {
            "total_payments_processed": total_payments,
            "total_orphans_processed": total_orphans,
            "deterministically_resolved": resolved_count,
            "cases_requiring_human_review": review_queue.summary()["pending_decisions"],
            "total_in_review_queue": review_queue.summary()["total_in_queue"],
            "audit_events_generated": audit_stats["total_events"],
        },
        "outcomes_breakdown": {
            "RESOLVED_DETERMINISTIC": outcomes.get(GovernanceState.RESOLVED_DETERMINISTIC.value, 0),
            "LLM_RECOMMENDATION_PENDING_REVIEW": outcomes.get(GovernanceState.LLM_RECOMMENDATION_PENDING_REVIEW.value, 0),
            "HUMAN_REVIEW_REQUIRED": outcomes.get(GovernanceState.HUMAN_REVIEW_REQUIRED.value, 0),
            "NO_PLAUSIBLE_MATCH": outcomes.get(GovernanceState.NO_PLAUSIBLE_MATCH.value, 0),
            "APPROVED_BY_HUMAN": outcomes.get(GovernanceState.APPROVED_BY_HUMAN.value, 0),
            "REJECTED_BY_HUMAN": outcomes.get(GovernanceState.REJECTED_BY_HUMAN.value, 0),
        },
        "llm_usage": {
            "llm_calls_made": audit_stats["llm_calls"],
            "average_confidence": audit_stats["average_confidence"],
            "models_used": audit_stats["models_used"],
        },
        "human_review_status": review_queue.summary(),
        "audit_trail_statistics": audit_stats,
    }
    
    return report


if __name__ == "__main__":
    from agents.reconciliation_agent import run_reconciliation
    
    print("Running Governance & Reporting Agent")
    print("=" * 60)
    
    # Run reconciliation (Day 3)
    print("\n1. Running deterministic reconciliation...")
    reconciliation_results = run_reconciliation()
    
    # For now, no triage results (Day 4 requires API key)
    print("2. Running governance classification...")
    governance_results = run_governance(reconciliation_results, triage_results=[])
    
    # Generate report
    print("3. Generating governance report...")
    report = generate_report(governance_results)
    
    print("\n" + "=" * 60)
    print("GOVERNANCE & REPORTING SUMMARY")
    print("=" * 60)
    print(f"\nTotal Payments Processed: {report['summary']['total_payments_processed']}")
    print(f"Total Orphans Processed: {report['summary']['total_orphans_processed']}")
    print(f"Deterministically Resolved: {report['summary']['deterministically_resolved']}")
    print(f"Requiring Human Review: {report['summary']['cases_requiring_human_review']}")
    print(f"In Review Queue: {report['summary']['total_in_review_queue']}")
    print(f"Audit Events: {report['summary']['audit_events_generated']}")
    
    print("\nOutcomes Breakdown:")
    for outcome, count in report["outcomes_breakdown"].items():
        if count > 0:
            print(f"  {outcome}: {count}")
    
    print("\nReview Queue Status:")
    queue_summary = report["human_review_status"]
    print(f"  Total in queue: {queue_summary['total_in_queue']}")
    print(f"  Pending decisions: {queue_summary['pending_decisions']}")
    print(f"  Decisions made: {queue_summary['decisions_made']}")
    
    print("\n" + "=" * 60)