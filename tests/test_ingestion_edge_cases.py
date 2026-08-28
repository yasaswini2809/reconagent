"""
tests/test_ingestion_edge_cases.py

Deliberately messy inputs to prove the Ingestion Agent doesn't crash
or silently corrupt data. Run standalone:

    python tests/test_ingestion_edge_cases.py
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd
from agents.ingestion_agent import clean_amount, clean_id, clean_date


def check(label, actual, expected):
    status = "PASS" if actual == expected else "FAIL"
    print(f"[{status}] {label}: got {actual!r}, expected {expected!r}")
    return status == "PASS"


def run_tests():
    results = []

    # --- amount edge cases ---
    results.append(check("plain float", clean_amount(7019.73), 7019.73))
    results.append(check("currency symbol + spaces", clean_amount("₹ 7019.73 "), 7019.73))
    results.append(check("Rs. prefix", clean_amount("Rs. 7019.73"), 7019.73))
    results.append(check("comma thousands separator", clean_amount("12,731.81"), 12731.81))
    results.append(check("garbage string", clean_amount("not_a_number"), None))
    results.append(check("empty/NaN", clean_amount(pd.NA), None))

    # --- id edge cases ---
    results.append(check("id with trailing whitespace", clean_id("pay_420001  "), "pay_420001"))
    results.append(check("id with leading whitespace", clean_id("  pay_420001"), "pay_420001"))
    results.append(check("NaN id", clean_id(pd.NA), None))

    # --- date edge cases ---
    d1 = clean_date("2026-08-04")
    d2 = clean_date("04/08/2026")   # ambiguous format on purpose
    d3 = clean_date("not_a_date")
    print(f"[INFO] '2026-08-04' parsed as: {d1}")
    print(f"[INFO] '04/08/2026' parsed as: {d2}  <-- verify this is what you expect (DD/MM vs MM/DD ambiguity is a REAL reconciliation bug source)")
    results.append(check("garbage date returns None", d3, None))

    passed = sum(results)
    total = len(results)
    print(f"\n{passed}/{total} checks passed")
    return passed == total


if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)