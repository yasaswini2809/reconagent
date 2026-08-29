"""
tests/test_reconciliation.py

Covers all 10 required scenarios from the build spec, plus a malformed-data
resilience check. Uses plain assertions (no pytest dependency required),
but is pytest-compatible if pytest is installed -- pytest will auto-discover
these test_ functions.

Run standalone:
    python tests/test_reconciliation.py
Or with pytest:
    pytest tests/test_reconciliation.py -v
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from decimal import Decimal
from agents.reconciliation_agent import reconcile_payment


def make_order(order_id="order_x", payment_id="pay_x", order_amount=1000.00, order_date=None, order_status="paid"):
    return {
        "order_id": order_id, "payment_id": payment_id, "order_amount": order_amount,
        "order_date": order_date, "order_status": order_status,
    }


def make_settlement(settlement_id="setl_x", payment_id="pay_x", order_id="order_x",
                     gross_amount=1000.00, razorpay_fee=20.00, gst_on_fee=3.60,
                     settled_amount=976.40, settlement_date=None, status="settled"):
    return {
        "settlement_id": settlement_id, "payment_id": payment_id, "order_id": order_id,
        "gross_amount": gross_amount, "razorpay_fee": razorpay_fee, "gst_on_fee": gst_on_fee,
        "settled_amount": settled_amount, "settlement_date": settlement_date, "status": status,
    }


def make_bank(bank_txn_id="bnk_x", credited_amount=976.40, credit_date=None, narration="RAZORPAY SETL/pay_x"):
    return {
        "bank_txn_id": bank_txn_id, "credited_amount": credited_amount,
        "credit_date": credit_date, "narration": narration,
    }


import pandas as pd
DATE = pd.Timestamp("2026-08-10")
DATE_SAME = pd.Timestamp("2026-08-10")
DATE_PLUS1 = pd.Timestamp("2026-08-11")
DATE_PLUS5 = pd.Timestamp("2026-08-15")


def test_clean_match():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE)
    bank = make_bank(credit_date=DATE_SAME)
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "MATCHED", result
    assert result["exception_type"] is None
    assert all(result["checks"][k] for k in ["order_match", "settlement_match", "amount_match", "fee_calculation", "bank_match", "timing_check"])


def test_missing_settlement():
    order = make_order(order_date=DATE)
    result = reconcile_payment("pay_x", order, [], None)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "MISSING_SETTLEMENT"
    assert result["checks"]["settlement_match"] is False


def test_duplicate_settlement():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE)
    settlement2 = make_settlement(settlement_id="setl_y", settlement_date=DATE)
    bank = make_bank(credit_date=DATE_SAME)
    result = reconcile_payment("pay_x", order, [settlement, settlement2], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "DUPLICATE_SETTLEMENT"
    assert "setl_x" in result["reason"] and "setl_y" in result["reason"]


def test_missing_bank_entry():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE)
    result = reconcile_payment("pay_x", order, [settlement], None)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "MISSING_BANK_ENTRY"
    assert result["checks"]["bank_match"] is False


def test_orphan_bank_transaction_not_attached_to_payment():
    # Orphan bank rows are NOT passed into reconcile_payment at all -- they're
    # filtered out at the run_reconciliation level before any payment_id linkage
    # is attempted. This test documents that expectation structurally: a bank
    # row with no extractable payment ref must never reach reconcile_payment
    # as if it belonged to a specific payment.
    from agents.reconciliation_agent import run_reconciliation
    results = run_reconciliation()
    orphan_ids = {o["bank_txn_id"] for o in results["orphan_bank_transactions"]}
    assert len(orphan_ids) == 3
    linked_payment_ids = {r["payment_id"] for r in results["payment_results"]}
    # orphan bank_txn_ids should never appear as a payment_id anywhere
    assert orphan_ids.isdisjoint(linked_payment_ids)


def test_fee_mismatch():
    order = make_order(order_date=DATE)
    # settled_amount deliberately wrong: should be 976.40, we say 950.00
    settlement = make_settlement(settlement_date=DATE, settled_amount=950.00)
    bank = make_bank(credit_date=DATE_SAME, credited_amount=950.00)
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "FEE_MISCALCULATION"
    assert result["checks"]["fee_calculation"] is False


def test_timing_lag():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE)
    bank = make_bank(credit_date=DATE_PLUS5, credited_amount=976.40)
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "TIMING_LAG"
    assert result["checks"]["timing_check"] is False


def test_rounding_difference():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE, settled_amount=976.40)
    bank = make_bank(credit_date=DATE_SAME, credited_amount=976.41)  # 1 paisa off
    result = reconcile_payment("pay_x", order, [settlement], bank)
    # Within tolerance -> reconciled, NOT a financial exception
    assert result["status"] == "RECONCILED_WITH_TOLERANCE", result
    # But the informational classification is preserved for the audit trail
    assert result["exception_type"] == "ROUNDING_DIFFERENCE"


def test_rounding_difference_exactly_at_tolerance_boundary():
    # exactly Rs 0.02 -- must still be RECONCILED_WITH_TOLERANCE (<=, not <)
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE, settled_amount=976.40)
    bank = make_bank(credit_date=DATE_SAME, credited_amount=976.42)  # exactly 2 paise off
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "RECONCILED_WITH_TOLERANCE", result
    assert result["exception_type"] == "ROUNDING_DIFFERENCE"


def test_amount_mismatch_beyond_tolerance_is_still_exception():
    # confirms the tolerance boundary itself was NOT changed -- anything
    # beyond Rs 0.02 must remain a genuine EXCEPTION, not reconciled
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE, settled_amount=976.40)
    bank = make_bank(credit_date=DATE_SAME, credited_amount=976.43)  # 3 paise off -- over tolerance
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION", result
    assert result["exception_type"] == "AMOUNT_MISMATCH"


def test_partial_refund():
    order = make_order(order_amount=1000.00, order_date=DATE)
    settlement = make_settlement(
        gross_amount=1000.00, settled_amount=500.00, settlement_date=DATE,
        status="partially_refunded"
    )
    bank = make_bank(credit_date=DATE_SAME, credited_amount=500.00)
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "PARTIAL_REFUND_MISMATCH"


def test_amount_mismatch_order_vs_gross():
    order = make_order(order_amount=1000.00, order_date=DATE)
    settlement = make_settlement(gross_amount=1200.00, settlement_date=DATE)  # gross doesn't match order
    bank = make_bank(credit_date=DATE_SAME)
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "AMOUNT_MISMATCH"
    assert result["checks"]["amount_match"] is False


def test_amount_mismatch_bank_vs_settlement():
    order = make_order(order_date=DATE)
    settlement = make_settlement(settlement_date=DATE, settled_amount=976.40)
    bank = make_bank(credit_date=DATE_SAME, credited_amount=900.00)  # way off, not rounding
    result = reconcile_payment("pay_x", order, [settlement], bank)
    assert result["status"] == "EXCEPTION"
    assert result["exception_type"] == "AMOUNT_MISMATCH"


def test_malformed_data_does_not_crash():
    """Ingestion issues (None values reaching reconciliation) must not crash the engine."""
    order = make_order(order_amount=None, order_date=None)
    settlement = make_settlement(settlement_date=None)
    bank = make_bank(credit_date=None)
    try:
        result = reconcile_payment("pay_x", order, [settlement], bank)
        crashed = False
    except Exception as e:
        crashed = True
        print(f"CRASHED: {e}")
    assert not crashed, "Reconciliation engine must not crash on malformed/None data"
    # with order_amount=None, amount_match should be False, not crash
    assert result["checks"]["amount_match"] is False


ALL_TESTS = [
    test_clean_match, test_missing_settlement, test_duplicate_settlement,
    test_missing_bank_entry, test_orphan_bank_transaction_not_attached_to_payment,
    test_fee_mismatch, test_timing_lag, test_rounding_difference,
    test_rounding_difference_exactly_at_tolerance_boundary,
    test_amount_mismatch_beyond_tolerance_is_still_exception,
    test_partial_refund,
    test_amount_mismatch_order_vs_gross, test_amount_mismatch_bank_vs_settlement,
    test_malformed_data_does_not_crash,
]


def run_all():
    passed, failed = 0, 0
    for test in ALL_TESTS:
        try:
            test()
            print(f"[PASS] {test.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"[FAIL] {test.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"[ERROR] {test.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print(f"\n{passed}/{passed+failed} tests passed")
    return failed == 0


if __name__ == "__main__":
    success = run_all()
    sys.exit(0 if success else 1)