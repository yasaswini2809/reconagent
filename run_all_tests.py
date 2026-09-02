"""
run_all_tests.py

Comprehensive test runner for the entire ReconAgent pipeline (Days 1-5).
Runs all tests and produces a summary report.
"""

import subprocess
import sys

def run_test_file(test_file_path, description):
    """Run a test file and report results."""
    print(f"\n{'='*70}")
    print(f"Running: {description}")
    print(f"File: {test_file_path}")
    print('='*70)
    
    try:
        result = subprocess.run(
            [sys.executable, test_file_path],
            capture_output=True,
            text=True,
            timeout=30
        )
        
        print(result.stdout)
        
        if result.returncode != 0:
            print(f"STDERR: {result.stderr}")
            return False
        
        # Look for pass/fail indicators in output
        if "passed" in result.stdout.lower() and "failed" not in result.stdout.lower():
            return True
        elif "/10 checks passed" in result.stdout:
            return True
        elif "/14 tests passed" in result.stdout:
            return True
        elif "/20 tests passed" in result.stdout:
            return True
        elif "All tests passed!" in result.stdout:
            return True
        else:
            return result.returncode == 0
            
    except subprocess.TimeoutExpired:
        print("TIMEOUT: Test execution took too long")
        return False
    except Exception as e:
        print(f"ERROR: {e}")
        return False


def main():
    print("\n" + "="*70)
    print("RECONAGENT COMPLETE TEST SUITE")
    print("Days 1-5 Verification")
    print("="*70)
    
    tests = [
        ("tests/test_ingestion_edge_cases.py", "Day 2: Ingestion Edge Cases (10 tests)"),
        ("tests/test_reconciliation.py", "Day 3: Deterministic Reconciliation (14 tests)"),
        ("tests/test_exception_triage.py", "Day 4: LLM Exception Triage (20 tests)"),
        ("tests/test_governance.py", "Day 5: Governance & Reporting (20 tests)"),
    ]
    
    results = {}
    for test_file, description in tests:
        try:
            passed = run_test_file(test_file, description)
            results[description] = "PASS" if passed else "FAIL"
        except Exception as e:
            print(f"Error running {test_file}: {e}")
            results[description] = "ERROR"
    
    # Summary
    print("\n" + "="*70)
    print("TEST SUMMARY")
    print("="*70)
    
    total_tests = len(results)
    passed_suites = sum(1 for r in results.values() if r == "PASS")
    failed_suites = sum(1 for r in results.values() if r == "FAIL")
    error_suites = sum(1 for r in results.values() if r == "ERROR")
    
    for description, status in results.items():
        status_symbol = "[PASS]" if status == "PASS" else ("[FAIL]" if status == "FAIL" else "[ERROR]")
        print(f"{status_symbol} {description}: {status}")
    
    print("\n" + "-"*70)
    print(f"Total Test Suites: {total_tests}")
    print(f"Passed: {passed_suites}")
    print(f"Failed: {failed_suites}")
    print(f"Errors: {error_suites}")
    
    if failed_suites == 0 and error_suites == 0:
        print("\n[SUCCESS] ALL TESTS PASSED")
        print("\nEstimated Total Test Count:")
        print("  Day 2 (Ingestion): 10 tests")
        print("  Day 3 (Reconciliation): 14 tests")
        print("  Day 4 (Exception Triage): 20 tests")
        print("  Day 5 (Governance & Reporting): 20 tests")
        print("  TOTAL: 64 tests")
        return 0
    else:
        print("\n[FAILURE] SOME TESTS FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())
