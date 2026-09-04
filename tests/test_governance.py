"""
tests/test_governance.py

Tests for the Governance & Reporting layer (Day 5).
"""

import sys
import os
import json
import shutil

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agents.governance_agent import (
    run_governance, generate_report, HumanReviewQueue, 
    classify_payment_result, classify_orphan_bank_transaction,
    classify_triage_result, GovernanceState, ConfidencePolicy
)
from audit_trail import get_audit_trail, AuditTrail
from agents.reconciliation_agent import run_reconciliation


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_AUDIT_FILE = os.path.join(REPO_ROOT, "data", "test_audit", "audit_trail.jsonl")


def setup_test_audit_trail():
    """Create a fresh audit trail for testing."""
    # Clean up old test audit
    test_audit_dir = os.path.dirname(TEST_AUDIT_FILE)
    if os.path.exists(test_audit_dir):
        shutil.rmtree(test_audit_dir)
    
    # Create new one
    os.makedirs(test_audit_dir, exist_ok=True)
    
    # Override global instance
    from audit_trail import _audit_trail_instance
    import audit_trail as audit_module
    audit_module._audit_trail_instance = AuditTrail(TEST_AUDIT_FILE)
    
    return get_audit_trail(TEST_AUDIT_FILE)


# =====================================================================
# TEST SETUP HELPERS
# =====================================================================

def make_payment_result(
    payment_id="pay_x",
    order_id="order_x",
    status="MATCHED",
    exception_type=None,
    confidence=1.0,
    reason="Test result"
):
    """Helper to construct a payment result dict (Day 3 format)."""
    return {
        "payment_id": payment_id,
        "order_id": order_id,
        "status": status,
        "exception_type": exception_type,
        "confidence": confidence,
        "checks": {"settlement_match": True, "amount_match": True},
        "reason": reason,
        "checked_at": "2026-08-10T00:00:00Z",
    }


def make_orphan(
    bank_txn_id="bnk_x",
    credited_amount=100.00,
    credit_date="2026-08-10",
    narration="test orphan"
):
    """Helper to construct an orphan bank transaction dict (Day 3 format)."""
    return {
        "bank_txn_id": bank_txn_id,
        "credited_amount": credited_amount,
        "credit_date": credit_date,
        "narration": narration,
        "exception_type": "ORPHAN_BANK_CREDIT",
        "reason": f"Orphan bank credit of {credited_amount} on {credit_date}",
    }


def make_triage_result(
    bank_txn_id="bnk_x",
    recommendation="POSSIBLE_MATCH",
    confidence=0.75,
    ranked_candidates=None
):
    """Helper to construct a triage result dict (Day 4 format)."""
    return {
        "bank_txn_id": bank_txn_id,
        "timestamp": "2026-08-10T00:00:00Z",
        "recommendation": recommendation,
        "confidence": confidence,
        "ranked_candidates": ranked_candidates or [
            {"payment_id": "pay_001", "rank": 1}
        ],
        "human_review_required": True,
        "recommended_action": "Manual review recommended",
        "candidates_considered": ["pay_001"],
        "deterministic_evidence": [],
        "llm_usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        "estimated_cost_usd": None,
    }


def make_reconciliation_results(payment_results=None, orphan_transactions=None):
    """Helper to construct full reconciliation results dict."""
    return {
        "payment_results": payment_results or [],
        "orphan_bank_transactions": orphan_transactions or [],
        "ingestion_issues": [],
    }


# =====================================================================
# TESTS
# =====================================================================

def test_1_deterministic_case_resolved():
    """Test: Deterministic case can be recorded as resolved/classified."""
    setup_test_audit_trail()
    
    payment = make_payment_result(payment_id="pay_001", status="MATCHED")
    results = make_reconciliation_results(payment_results=[payment])
    
    gov_results = run_governance(results)
    
    # Should be classified as resolved
    classification = gov_results["payment_classifications"][0]
    assert classification["governance_state"] == GovernanceState.RESOLVED_DETERMINISTIC.value
    assert classification["requires_human_review"] is False
    
    # Audit trail should contain the classification
    audit = get_audit_trail(TEST_AUDIT_FILE)
    history = audit.get_case_history("pay_001")
    assert len(history) == 1
    assert history[0]["event_type"] == "DETERMINISTIC_CLASSIFICATION"
    assert history[0]["outcome"] == GovernanceState.RESOLVED_DETERMINISTIC.value
    print("[PASS] Test 1 passed: Deterministic case resolved")


def test_2_deterministic_exception_requires_review():
    """Test: Deterministic exception case enters human review."""
    setup_test_audit_trail()
    
    payment = make_payment_result(
        payment_id="pay_002",
        status="EXCEPTION",
        exception_type="TIMING_LAG"
    )
    results = make_reconciliation_results(payment_results=[payment])
    
    gov_results = run_governance(results)
    
    # Should require human review
    classification = gov_results["payment_classifications"][0]
    assert classification["governance_state"] == GovernanceState.HUMAN_REVIEW_REQUIRED.value
    assert classification["requires_human_review"] is True
    
    # Should be in review queue
    queue_summary = gov_results["review_queue"].summary()
    assert queue_summary["total_in_queue"] == 1
    
    print("[PASS] Test 2 passed: Deterministic exception requires review")


def test_3_orphan_bank_credit_requires_review():
    """Test: Orphan bank credit case enters human review queue."""
    setup_test_audit_trail()
    
    orphan = make_orphan(bank_txn_id="bnk_001")
    results = make_reconciliation_results(orphan_transactions=[orphan])
    
    gov_results = run_governance(results)
    
    # Should require human review
    classification = gov_results["orphan_classifications"][0]
    assert classification["governance_state"] == GovernanceState.HUMAN_REVIEW_REQUIRED.value
    assert classification["requires_human_review"] is True
    
    # Should be in review queue
    queue_summary = gov_results["review_queue"].summary()
    assert queue_summary["total_in_queue"] == 1
    
    print("[PASS] Test 3 passed: Orphan bank credit requires review")


def test_4_llm_recommendation_pending_review_high_confidence():
    """Test: High-confidence LLM recommendation enters standard review queue."""
    setup_test_audit_trail()
    
    orphan = make_orphan(bank_txn_id="bnk_002")
    triage = make_triage_result(
        bank_txn_id="bnk_002",
        recommendation="PROBABLE_MATCH",
        confidence=0.92  # High confidence
    )
    results = make_reconciliation_results(orphan_transactions=[orphan])
    
    gov_results = run_governance(results, triage_results=[triage])
    
    # Should be in LLM_RECOMMENDATION_PENDING_REVIEW state
    triage_classification = gov_results["triage_classifications"][0]
    assert triage_classification["governance_state"] == GovernanceState.LLM_RECOMMENDATION_PENDING_REVIEW.value
    assert triage_classification.get("queued_for_approval") is True
    
    print("[PASS] Test 4 passed: High-confidence LLM recommendation pending review")


def test_5_llm_recommendation_low_confidence_escalated():
    """Test: Low-confidence LLM recommendation escalated to human review."""
    setup_test_audit_trail()
    
    orphan = make_orphan(bank_txn_id="bnk_003")
    triage = make_triage_result(
        bank_txn_id="bnk_003",
        recommendation="POSSIBLE_MATCH",
        confidence=0.45  # Low confidence
    )
    results = make_reconciliation_results(orphan_transactions=[orphan])
    
    gov_results = run_governance(results, triage_results=[triage])
    
    # Should be escalated to human review
    triage_classification = gov_results["triage_classifications"][0]
    assert triage_classification["governance_state"] == GovernanceState.HUMAN_REVIEW_REQUIRED.value
    assert triage_classification["requires_human_review"] is True
    
    print("[PASS] Test 5 passed: Low-confidence LLM recommendation escalated")


def test_6_no_plausible_match_requires_review():
    """Test: NO_PLAUSIBLE_MATCH case enters human review queue."""
    setup_test_audit_trail()
    
    orphan = make_orphan(bank_txn_id="bnk_004")
    triage = make_triage_result(
        bank_txn_id="bnk_004",
        recommendation="NO_PLAUSIBLE_MATCH",
        confidence=0.05,
        ranked_candidates=[]
    )
    results = make_reconciliation_results(orphan_transactions=[orphan])
    
    gov_results = run_governance(results, triage_results=[triage])
    
    # Should be in NO_PLAUSIBLE_MATCH state
    triage_classification = gov_results["triage_classifications"][0]
    assert triage_classification["governance_state"] == GovernanceState.NO_PLAUSIBLE_MATCH.value
    assert triage_classification["requires_human_review"] is True
    
    print("[PASS] Test 6 passed: NO_PLAUSIBLE_MATCH requires review")


def test_7_human_approval_changes_state():
    """Test: Human approval changes governance state to APPROVED_BY_HUMAN."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    # Create a case in review queue
    review_queue = HumanReviewQueue()
    review_queue.add_case(
        case_id="pay_003",
        case_type="LLM_TRIAGE",
        exception_type="ORPHAN_BANK_CREDIT",
        recommendation="POSSIBLE_MATCH",
        confidence=0.72,
        reason="LLM recommendation pending human approval"
    )
    
    # Human approves
    decision = review_queue.record_decision(
        case_id="pay_003",
        decision="approved",
        matched_id="pay_420010",
        notes="Approved after manual review"
    )
    
    # Log the approval in audit trail
    audit.log_event(
        case_id="pay_003",
        outcome=GovernanceState.APPROVED_BY_HUMAN.value,
        event_type="HUMAN_APPROVAL",
        details={
            "human_decision": "approved",
            "matched_id": decision["matched_id"],
            "notes": decision["notes"],
        }
    )
    
    # Verify state change in audit trail
    history = audit.get_case_history("pay_003")
    # Last event should be APPROVED_BY_HUMAN
    assert history[-1]["outcome"] == GovernanceState.APPROVED_BY_HUMAN.value
    assert history[-1]["event_type"] == "HUMAN_APPROVAL"
    
    print("[PASS] Test 7 passed: Human approval changes state")


def test_8_human_rejection_changes_state():
    """Test: Human rejection changes governance state to REJECTED_BY_HUMAN."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    review_queue = HumanReviewQueue()
    review_queue.add_case(
        case_id="pay_004",
        case_type="LLM_TRIAGE",
        exception_type="ORPHAN_BANK_CREDIT",
        recommendation="POSSIBLE_MATCH",
        confidence=0.62,
        reason="LLM recommendation pending approval"
    )
    
    # Human rejects
    decision = review_queue.record_decision(
        case_id="pay_004",
        decision="rejected",
        notes="No viable match found during manual review"
    )
    
    # Log the rejection in audit trail
    audit.log_event(
        case_id="pay_004",
        outcome=GovernanceState.REJECTED_BY_HUMAN.value,
        event_type="HUMAN_REJECTION",
        details={
            "human_decision": "rejected",
            "notes": decision["notes"],
        }
    )
    
    # Verify state change in audit trail
    history = audit.get_case_history("pay_004")
    assert history[-1]["outcome"] == GovernanceState.REJECTED_BY_HUMAN.value
    assert history[-1]["event_type"] == "HUMAN_REJECTION"
    
    print("[PASS] Test 8 passed: Human rejection changes state")


def test_9_human_decisions_generate_audit_events():
    """Test: Human decisions generate audit events."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    # Log approval decision
    audit_id = audit.log_event(
        case_id="pay_005",
        outcome=GovernanceState.APPROVED_BY_HUMAN.value,
        event_type="HUMAN_APPROVAL",
        details={
            "human_decision": "approved",
            "matched_id": "pay_500",
        }
    )
    
    # Audit event should exist
    assert audit_id is not None
    history = audit.get_case_history("pay_005")
    assert len(history) == 1
    assert history[0]["audit_id"] == audit_id
    
    print("[PASS] Test 9 passed: Human decisions generate audit events")


def test_10_audit_trail_append_only_preserves_history():
    """Test: Audit trail is append-only and preserves historical events."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    case_id = "pay_006"
    
    # Log event 1: Deterministic classification
    audit.log_event(
        case_id=case_id,
        outcome="DETERMINISTIC_EXCEPTION",
        event_type="DETERMINISTIC_CLASSIFICATION",
        details={
            "rule": "TIMING_LAG",
            "exception_type": "TIMING_LAG",
        }
    )
    
    # Log event 2: Human escalation
    audit.log_event(
        case_id=case_id,
        outcome="HUMAN_REVIEW_REQUIRED",
        event_type="HUMAN_ESCALATION",
        details={"reason": "Requires controller decision"}
    )
    
    # Log event 3: Human approval
    audit.log_event(
        case_id=case_id,
        outcome="APPROVED_BY_HUMAN",
        event_type="HUMAN_APPROVAL",
        details={"human_decision": "approved"}
    )
    
    # All events should be preserved
    history = audit.get_case_history(case_id)
    assert len(history) == 3
    assert history[0]["event_type"] == "DETERMINISTIC_CLASSIFICATION"
    assert history[1]["event_type"] == "HUMAN_ESCALATION"
    assert history[2]["event_type"] == "HUMAN_APPROVAL"
    
    # Events should be in chronological order
    for i in range(len(history) - 1):
        assert history[i]["timestamp"] <= history[i+1]["timestamp"]
    
    print("[PASS] Test 10 passed: Audit trail preserves history (append-only)")


def test_11_audit_entries_contain_timestamps():
    """Test: Audit entries contain ISO 8601 timestamps."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    audit.log_event(
        case_id="pay_007",
        outcome="RESOLVED_DETERMINISTIC",
        event_type="DETERMINISTIC_CLASSIFICATION",
    )
    
    history = audit.get_case_history("pay_007")
    assert len(history) == 1
    
    # Timestamp should be present and ISO 8601 format
    timestamp = history[0]["timestamp"]
    assert timestamp is not None
    # Should contain 'T' for ISO 8601
    assert "T" in timestamp
    # Should contain 'Z' for UTC
    assert "Z" in timestamp or "+00:00" in timestamp
    
    print("[PASS] Test 11 passed: Audit entries contain ISO 8601 timestamps")


def test_12_audit_entries_contain_rule_model_confidence():
    """Test: Audit entries contain rule/model/confidence where applicable."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    # Deterministic event with rule
    audit.log_event(
        case_id="pay_008",
        outcome="RESOLVED_DETERMINISTIC",
        event_type="DETERMINISTIC_CLASSIFICATION",
        details={
            "rule": "CLEAN_MATCH",
            "confidence": 1.0,
        }
    )
    
    # LLM event with model and confidence
    audit.log_event(
        case_id="bnk_005",
        outcome="LLM_RECOMMENDATION_PENDING_REVIEW",
        event_type="LLM_TRIAGE",
        details={
            "model": "gemini-3.6-flash",
            "confidence": 0.85,
            "recommendation": "PROBABLE_MATCH",
        }
    )
    
    # Verify deterministic event
    history_det = audit.get_case_history("pay_008")
    assert history_det[0]["rule"] == "CLEAN_MATCH"
    assert history_det[0]["confidence"] == 1.0
    
    # Verify LLM event
    history_llm = audit.get_case_history("bnk_005")
    assert history_llm[0]["model"] == "gemini-3.6-flash"
    assert history_llm[0]["confidence"] == 0.85
    assert history_llm[0]["recommendation"] == "PROBABLE_MATCH"
    
    print("[PASS] Test 12 passed: Audit entries contain rule/model/confidence")


def test_13_llm_recommendation_cannot_auto_approve_financial_action():
    """Test: LLM recommendation cannot directly become financial approval."""
    setup_test_audit_trail()
    
    orphan = make_orphan(bank_txn_id="bnk_006")
    triage = make_triage_result(
        bank_txn_id="bnk_006",
        recommendation="PROBABLE_MATCH",
        confidence=0.95  # Very high confidence
    )
    results = make_reconciliation_results(orphan_transactions=[orphan])
    
    gov_results = run_governance(results, triage_results=[triage])
    
    # Classification should be PENDING_REVIEW or HUMAN_REVIEW_REQUIRED
    # NEVER auto-approved
    triage_classification = gov_results["triage_classifications"][0]
    assert triage_classification["governance_state"] in [
        GovernanceState.LLM_RECOMMENDATION_PENDING_REVIEW.value,
        GovernanceState.HUMAN_REVIEW_REQUIRED.value,
    ]
    
    # Should NOT be APPROVED_BY_HUMAN without explicit human action
    assert triage_classification["governance_state"] != GovernanceState.APPROVED_BY_HUMAN.value
    
    # Audit trail should show no HUMAN_APPROVAL event yet
    audit = get_audit_trail(TEST_AUDIT_FILE)
    history = audit.get_case_history("bnk_006")
    approval_events = [e for e in history if e["event_type"] == "HUMAN_APPROVAL"]
    assert len(approval_events) == 0
    
    print("[PASS] Test 13 passed: LLM recommendation cannot auto-approve financial action")


def test_14_audit_trail_does_not_contain_api_keys():
    """Test: Audit trail does not contain API keys or secrets."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    # Log some events with various details
    audit.log_event(
        case_id="pay_009",
        outcome="RESOLVED_DETERMINISTIC",
        event_type="DETERMINISTIC_CLASSIFICATION",
        details={
            "rule": "CLEAN_MATCH",
            "reason": "Payment reconciled successfully",
        }
    )
    
    # Read the raw audit file and check for secrets
    with open(TEST_AUDIT_FILE, "r") as f:
        content = f.read()
    
    # Should NOT contain common secret patterns
    assert "GEMINI_API_KEY" not in content
    assert "api_key" not in content.lower() or "api_key" in content.lower() and ":" not in content.split("api_key")[0].split("\n")[-1]
    assert "sk-" not in content  # OpenAI key format
    assert "sk_" not in content  # Stripe key format
    
    print("[PASS] Test 14 passed: Audit trail does not contain secrets")


def test_15_rounding_difference_reconciled_not_exception():
    """Test: Rounding differences are RECONCILED_WITH_TOLERANCE, not exceptions."""
    setup_test_audit_trail()
    
    payment = make_payment_result(
        payment_id="pay_010",
        status="RECONCILED_WITH_TOLERANCE",
        exception_type="ROUNDING_DIFFERENCE"
    )
    results = make_reconciliation_results(payment_results=[payment])
    
    gov_results = run_governance(results)
    
    # Should be resolved (not an exception)
    classification = gov_results["payment_classifications"][0]
    assert classification["governance_state"] == GovernanceState.RESOLVED_DETERMINISTIC.value
    assert classification["requires_human_review"] is False
    
    print("[PASS] Test 15 passed: Rounding difference reconciled (not exception)")


def test_16_review_queue_pending_cases():
    """Test: Review queue correctly lists pending cases."""
    setup_test_audit_trail()
    
    queue = HumanReviewQueue()
    queue.add_case("pay_011", "DETERMINISTIC_EXCEPTION", "TIMING_LAG", None, 1.0, "Requires review")
    queue.add_case("bnk_007", "ORPHAN_BANK", "ORPHAN_BANK_CREDIT", None, 1.0, "Orphan credit")
    
    pending = queue.get_pending_cases()
    assert len(pending) == 2
    
    # Record a decision on one
    queue.record_decision("pay_011", "approved")
    
    # Now only one should be pending
    pending = queue.get_pending_cases()
    assert len(pending) == 1
    assert pending[0]["case_id"] == "bnk_007"
    
    print("[PASS] Test 16 passed: Review queue manages pending cases correctly")


def test_17_governance_report_contains_required_metrics():
    """Test: Governance report contains all required metrics."""
    setup_test_audit_trail()
    
    # Create diverse cases
    payments = [
        make_payment_result("pay_001", status="MATCHED"),
        make_payment_result("pay_002", status="EXCEPTION", exception_type="TIMING_LAG"),
        make_payment_result("pay_003", status="RECONCILED_WITH_TOLERANCE", exception_type="ROUNDING_DIFFERENCE"),
    ]
    orphans = [
        make_orphan("bnk_001"),
    ]
    
    results = make_reconciliation_results(payment_results=payments, orphan_transactions=orphans)
    gov_results = run_governance(results, triage_results=[])
    
    # Generate report
    report = generate_report(gov_results)
    
    # Report should contain required fields
    summary = report["summary"]
    assert "total_payments_processed" in summary
    assert "total_orphans_processed" in summary
    assert summary["total_payments_processed"] == 3, (
        "3 payments were supplied -- payments and orphans must be counted "
        "separately, not combined into one misleading total"
    )
    assert summary["total_orphans_processed"] == 1
    assert "deterministically_resolved" in summary
    assert "cases_requiring_human_review" in summary
    assert "audit_events_generated" in summary
    
    # Outcomes breakdown should be present
    outcomes = report["outcomes_breakdown"]
    assert "RESOLVED_DETERMINISTIC" in outcomes
    assert "HUMAN_REVIEW_REQUIRED" in outcomes
    
    # LLM usage section should exist
    assert "llm_usage" in report
    
    # Human review status should be present
    assert "human_review_status" in report
    
    print("[PASS] Test 17 passed: Governance report contains required metrics")


def test_18_no_payment_data_modified_by_governance():
    """Test: Governance layer does not modify original payment/settlement data."""
    setup_test_audit_trail()
    
    import hashlib
    
    # Check original files aren't modified
    files_to_check = [
        os.path.join(REPO_ROOT, "data", "settlement_report.csv"),
        os.path.join(REPO_ROOT, "data", "order_ledger.csv"),
        os.path.join(REPO_ROOT, "data", "bank_statement.csv"),
    ]
    
    def file_hash(path):
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    
    before = {p: file_hash(p) for p in files_to_check}
    
    # Run governance
    results = run_reconciliation()
    gov_results = run_governance(results)
    
    after = {p: file_hash(p) for p in files_to_check}
    
    # Files should be unchanged
    for path in files_to_check:
        if before[path] is not None:
            assert before[path] == after[path], f"File {path} was modified!"
    
    print("[PASS] Test 18 passed: Governance does not modify original data")


def test_19_integration_full_workflow():
    """Test: Full end-to-end governance workflow with all components."""
    setup_test_audit_trail()
    audit = get_audit_trail(TEST_AUDIT_FILE)
    
    # Create a complete set of cases
    payments = [
        make_payment_result("pay_001", status="MATCHED"),
        make_payment_result("pay_002", status="EXCEPTION", exception_type="TIMING_LAG"),
    ]
    orphans = [make_orphan("bnk_001")]
    triages = [
        make_triage_result("bnk_001", recommendation="POSSIBLE_MATCH", confidence=0.65)
    ]
    
    results = make_reconciliation_results(payment_results=payments, orphan_transactions=orphans)
    
    # Run governance
    gov_results = run_governance(results, triage_results=triages)
    
    # Verify all components are present
    assert len(gov_results["payment_classifications"]) == 2
    assert len(gov_results["orphan_classifications"]) == 1
    assert len(gov_results["triage_classifications"]) == 1
    
    # Simulate human reviewing and approving the low-confidence case
    queue = gov_results["review_queue"]
    pending = queue.get_pending_cases()
    assert len(pending) > 0
    
    # Human approves
    queue.record_decision("bnk_001", "approved", matched_id="pay_420010")
    
    # Log the approval
    audit.log_event(
        case_id="bnk_001",
        outcome=GovernanceState.APPROVED_BY_HUMAN.value,
        event_type="HUMAN_APPROVAL",
        details={"human_decision": "approved"}
    )
    
    # Verify audit trail shows full history
    history = audit.get_case_history("bnk_001")
    assert len(history) >= 2  # At least deterministic + LLM + approval
    
    # Generate final report
    report = generate_report(gov_results)
    assert report["summary"]["audit_events_generated"] > 0
    
    print("[PASS] Test 19 passed: Full end-to-end integration workflow")


def test_20_existing_day3_reconciliation_unchanged():
    """Test: Day 3 reconciliation tests still pass (baseline check)."""
    # This is a check that we haven't broken Day 3
    # We'll run the reconciliation and verify basic properties
    from agents.reconciliation_agent import reconcile_payment
    import pandas as pd
    
    DATE = pd.Timestamp("2026-08-10")
    
    def make_order(order_amount=1000.00):
        return {
            "order_id": "order_x", "payment_id": "pay_x",
            "order_amount": order_amount, "order_date": DATE, "order_status": "paid",
        }
    
    def make_settlement(gross_amount=1000.00):
        return {
            "settlement_id": "setl_x", "payment_id": "pay_x", "order_id": "order_x",
            "gross_amount": gross_amount, "razorpay_fee": 20.00, "gst_on_fee": 3.60,
            "settled_amount": 976.40, "settlement_date": DATE, "status": "settled",
        }
    
    def make_bank(credited_amount=976.40):
        return {
            "bank_txn_id": "bnk_x", "credited_amount": credited_amount,
            "credit_date": DATE, "narration": "test",
        }
    
    # Test clean match
    result = reconcile_payment(
        "pay_x",
        make_order(),
        [make_settlement()],
        make_bank()
    )
    assert result["status"] == "MATCHED"
    assert result["exception_type"] is None
    
    # Test exception
    result2 = reconcile_payment(
        "pay_x",
        make_order(),
        [],
        None
    )
    assert result2["status"] == "EXCEPTION"
    assert result2["exception_type"] == "MISSING_SETTLEMENT"
    
    print("[PASS] Test 20 passed: Day 3 reconciliation unchanged")


def test_21_high_confidence_llm_recommendation_visible_in_review_queue():
    """REGRESSION TEST: A PROBABLE_MATCH at >=0.80 confidence (requires_human_review
    == False, routed to the 'standard' pending-review bucket, not 'escalated')
    must still overwrite the generic pre-triage orphan placeholder in the
    review queue with the LLM's actual recommendation, confidence, and
    reasoning. Previously, HumanReviewQueue.add_case() for the triage
    classification was only called when requires_human_review was True,
    which meant this exact case -- the highest-confidence, most-actionable
    outcome Day 4 produces -- never overwrote the placeholder entry
    (recommendation: None, confidence: 1.0, generic reason) added earlier
    by classify_orphan_bank_transaction(). A human reviewer opening the
    queue would see no trace of the LLM's finding at all."""
    setup_test_audit_trail()

    orphan = make_orphan(bank_txn_id="bnk_scenario_004")
    triage = make_triage_result(
        bank_txn_id="bnk_scenario_004",
        recommendation="PROBABLE_MATCH",
        confidence=0.85,  # real value from an actual Day 4 run
        ranked_candidates=[{"payment_id": "pay_420010", "rank": 1}],
    )
    results = make_reconciliation_results(orphan_transactions=[orphan])

    gov_results = run_governance(results, triage_results=[triage])

    pending = gov_results["review_queue"].get_pending_cases()
    matching = [c for c in pending if c["case_id"] == "bnk_scenario_004"]
    assert len(matching) == 1, "Case should appear exactly once in the queue"

    queue_entry = matching[0]
    assert queue_entry["recommendation"] == "PROBABLE_MATCH", (
        f"Queue entry shows recommendation={queue_entry['recommendation']!r} -- "
        f"the LLM's actual finding was silently replaced by the generic orphan placeholder"
    )
    assert queue_entry["confidence"] == 0.85, (
        f"Queue entry shows confidence={queue_entry['confidence']!r}, expected the LLM's "
        f"real confidence (0.85), not the generic orphan placeholder's 1.0"
    )
    assert queue_entry["reason"] != "Orphan bank credit with no linked payment", (
        "Queue entry still shows the generic pre-triage placeholder reason, not the LLM's actual finding"
    )

    print("[PASS] Test 21 passed: High-confidence LLM recommendation visible in review queue")


if __name__ == "__main__":
    tests = [
        test_1_deterministic_case_resolved,
        test_2_deterministic_exception_requires_review,
        test_3_orphan_bank_credit_requires_review,
        test_4_llm_recommendation_pending_review_high_confidence,
        test_5_llm_recommendation_low_confidence_escalated,
        test_6_no_plausible_match_requires_review,
        test_7_human_approval_changes_state,
        test_8_human_rejection_changes_state,
        test_9_human_decisions_generate_audit_events,
        test_10_audit_trail_append_only_preserves_history,
        test_11_audit_entries_contain_timestamps,
        test_12_audit_entries_contain_rule_model_confidence,
        test_13_llm_recommendation_cannot_auto_approve_financial_action,
        test_14_audit_trail_does_not_contain_api_keys,
        test_15_rounding_difference_reconciled_not_exception,
        test_16_review_queue_pending_cases,
        test_17_governance_report_contains_required_metrics,
        test_18_no_payment_data_modified_by_governance,
        test_19_integration_full_workflow,
        test_20_existing_day3_reconciliation_unchanged,
        test_21_high_confidence_llm_recommendation_visible_in_review_queue,
    ]
    
    print("Running Governance Layer Tests")
    print("=" * 60)
    
    passed = 0
    failed = 0
    
    for test_func in tests:
        try:
            test_func()
            passed += 1
        except AssertionError as e:
            print(f"[FAIL] {test_func.__name__} FAILED: {e}")
            failed += 1
        except Exception as e:
            print(f"[ERROR] {test_func.__name__} ERROR: {e}")
            failed += 1
    
    print("\n" + "="*60)
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)}")
    
    if failed == 0:
        print("All tests passed!")