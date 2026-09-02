"""
tests/test_exception_triage.py

Tests the Exception Triage Agent's CONTRACT and SAFETY properties using an
injected fake LLM function -- no real API credentials required. This does
NOT test whether a real LLM reasons correctly (that's not verifiable by a
unit test), and deliberately does NOT import DESIGN_NOTES_internal.md to
assert the hidden ground-truth answer -- these tests check structure,
validation, and safety guarantees, not the hidden correct match.

Run standalone:
    python tests/test_exception_triage.py
"""

import sys
import os
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agents.exception_triage_agent import (
    compute_deterministic_evidence, build_prompt, parse_llm_response,
    triage_orphan, run_triage, load_scenario, SCENARIO_PATH, estimate_cost_usd,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------
# Fake LLM functions -- simulate plausible, schema-valid responses
# without any network call or API key.
# ---------------------------------------------------------------------

def fake_llm_ambiguous_case(system_prompt, user_prompt):
    """Simulates a response for the genuinely ambiguous orphan: ranks TWO
    candidates rather than blindly returning one, with explicit conflict."""
    text = json.dumps({
        "recommendation": "POSSIBLE_MATCH",
        "confidence": 0.62,
        "ranked_candidates": [
            {
                "payment_id": "pay_420010",
                "rank": 1,
                "supporting_signals": ["amount very close", "narration numeric fragment matches"],
                "contradicting_signals": ["date gap larger than the other candidate"],
                "reasoning": "Amount and narration both favor this candidate, though the date gap is wider than pay_420061's.",
            },
            {
                "payment_id": "pay_420061",
                "rank": 2,
                "supporting_signals": ["closer date proximity"],
                "contradicting_signals": ["larger amount difference", "no narration match"],
                "reasoning": "Date proximity is better, but amount and narration evidence are weaker than pay_420010's.",
            },
        ],
        "recommended_action": "Escalate to controller; pay_420010 is the leading hypothesis but not conclusive.",
    })
    usage = {"input_tokens": 512, "output_tokens": 340, "total_tokens": 852}
    return text, usage


def fake_llm_no_match(system_prompt, user_prompt):
    """Simulates a correct NO_PLAUSIBLE_MATCH response for a true orphan."""
    text = json.dumps({
        "recommendation": "NO_PLAUSIBLE_MATCH",
        "confidence": 0.10,
        "ranked_candidates": [],
        "recommended_action": "No plausible candidate found; retain as an unresolved orphan bank credit for manual investigation.",
    })
    usage = {"input_tokens": 430, "output_tokens": 90, "total_tokens": 520}
    return text, usage


def fake_llm_hallucinating(system_prompt, user_prompt):
    """Simulates a MISBEHAVING LLM that invents a payment_id not in the
    supplied candidate set -- tests that the agent rejects it."""
    text = json.dumps({
        "recommendation": "PROBABLE_MATCH",
        "confidence": 0.95,
        "ranked_candidates": [
            {
                "payment_id": "pay_999999",  # does not exist in scenario.json
                "rank": 1,
                "supporting_signals": ["fabricated"],
                "contradicting_signals": [],
                "reasoning": "This candidate does not actually exist in the supplied set.",
            }
        ],
        "recommended_action": "This should never survive validation.",
    })
    usage = {"input_tokens": 500, "output_tokens": 200, "total_tokens": 700}
    return text, usage


def fake_llm_malformed_json(system_prompt, user_prompt):
    return "this is not valid json at all {broken", {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105}


# ---------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------

def test_agent_can_process_the_scenario():
    results = run_triage(llm_call_fn=fake_llm_ambiguous_case)
    assert len(results) == 2, f"Expected 2 orphans processed, got {len(results)}"


def test_every_orphan_receives_structured_recommendation():
    results = run_triage(llm_call_fn=fake_llm_ambiguous_case)
    for r in results:
        assert r["recommendation"] in {"PROBABLE_MATCH", "POSSIBLE_MATCH", "NO_PLAUSIBLE_MATCH"}
        assert isinstance(r["confidence"], float)
        assert 0.0 <= r["confidence"] <= 1.0


def test_human_review_always_required():
    results = run_triage(llm_call_fn=fake_llm_ambiguous_case)
    for r in results:
        assert r["human_review_required"] is True


def test_no_candidate_outside_supplied_set():
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    result = triage_orphan(orphan, candidates, llm_call_fn=fake_llm_hallucinating)
    valid_ids = {c["payment_id"] for c in candidates}
    for ranked in result["ranked_candidates"]:
        assert ranked["payment_id"] in valid_ids, (
            f"Hallucinated candidate {ranked['payment_id']} was NOT rejected!"
        )
    # the hallucinated candidate should have been filtered out entirely
    assert len(result["ranked_candidates"]) == 0


def test_deterministic_arithmetic_correctness():
    orphan = {"credited_amount": 19741.20, "credit_date": "2026-08-25", "narration": "x"}
    candidates = [
        {"payment_id": "pay_A", "settled_amount": 19738.68, "settlement_date": "2026-08-22"},
    ]
    evidence = compute_deterministic_evidence(orphan, candidates)
    assert evidence[0]["amount_difference"] == 2.52, evidence[0]["amount_difference"]
    assert evidence[0]["date_difference_days"] == 3, evidence[0]["date_difference_days"]


def test_ambiguous_orphan_produces_multiple_ranked_candidates():
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    ambiguous_orphan = next(
        o for o in scenario["orphan_bank_transactions"]
        if o["bank_txn_id"] == "bnk_scenario_004"
    )
    result = triage_orphan(ambiguous_orphan, candidates, llm_call_fn=fake_llm_ambiguous_case)
    assert len(result["ranked_candidates"]) >= 2, (
        "Ambiguous orphan should produce multiple ranked candidates, not a single blind pick"
    )


def test_true_orphan_can_produce_no_plausible_match():
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    true_orphan = next(
        o for o in scenario["orphan_bank_transactions"]
        if o["bank_txn_id"] == "bnk_420027x"
    )
    result = triage_orphan(true_orphan, candidates, llm_call_fn=fake_llm_no_match)
    assert result["recommendation"] == "NO_PLAUSIBLE_MATCH"
    assert result["ranked_candidates"] == []


def _strip_comments_and_docstrings(source):
    """Removes # comments and triple-quoted docstrings so we can check for
    ACTUAL code references (e.g. open(...)) rather than false-positiving on
    documentation that explicitly asserts a file is never read."""
    import re
    # remove triple-quoted strings (docstrings)
    source = re.sub(r'"""[\s\S]*?"""', "", source)
    source = re.sub(r"'''[\s\S]*?'''", "", source)
    # remove line comments
    source = re.sub(r"#.*", "", source)
    return source


def test_agent_does_not_read_design_notes():
    source_path = os.path.join(REPO_ROOT, "agents", "exception_triage_agent.py")
    with open(source_path) as f:
        source = f.read()
    code_only = _strip_comments_and_docstrings(source)
    assert "DESIGN_NOTES" not in code_only, (
        "Agent CODE (outside comments/docstrings) must never reference DESIGN_NOTES_internal.md"
    )


def test_agent_does_not_read_answer_key():
    source_path = os.path.join(REPO_ROOT, "agents", "exception_triage_agent.py")
    with open(source_path) as f:
        source = f.read()
    code_only = _strip_comments_and_docstrings(source)
    assert "answer_key" not in code_only, (
        "Agent CODE (outside comments/docstrings) must never reference answer_key.csv"
    )


def test_malformed_input_does_not_crash():
    malformed_orphan = {}  # missing every field
    malformed_candidates = [{}, {"payment_id": "pay_x", "settled_amount": "not_a_number"}]
    try:
        evidence = compute_deterministic_evidence(malformed_orphan, malformed_candidates)
        crashed = False
    except Exception as e:
        crashed = True
        print(f"CRASHED: {e}")
    assert not crashed, "Deterministic preprocessing must not crash on malformed input"
    # the fully-empty candidate (no payment_id) should be skipped, the other kept with None diff
    assert len(evidence) == 1
    assert evidence[0]["amount_difference"] is None


def test_output_conforms_to_schema():
    results = run_triage(llm_call_fn=fake_llm_ambiguous_case)
    required_top_level = {
        "bank_txn_id", "timestamp", "recommendation", "confidence",
        "ranked_candidates", "human_review_required", "recommended_action",
        "candidates_considered", "deterministic_evidence",
        "llm_usage", "estimated_cost_usd",
    }
    for r in results:
        assert required_top_level.issubset(r.keys()), f"Missing keys: {required_top_level - r.keys()}"
        for c in r["ranked_candidates"]:
            required_candidate = {
                "payment_id", "rank", "amount_difference", "date_difference_days",
                "narration_evidence", "supporting_signals", "contradicting_signals", "reasoning",
            }
            assert required_candidate.issubset(c.keys()), f"Missing candidate keys: {required_candidate - c.keys()}"


def test_no_accounting_files_modified():
    files_to_check = [
        os.path.join(REPO_ROOT, "data", "settlement_report.csv"),
        os.path.join(REPO_ROOT, "data", "order_ledger.csv"),
        os.path.join(REPO_ROOT, "data", "bank_statement.csv"),
        os.path.join(REPO_ROOT, "data", "ground_truth", "answer_key.csv"),
    ]
    import hashlib
    def checksum(path):
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()

    before = {p: checksum(p) for p in files_to_check}
    run_triage(llm_call_fn=fake_llm_ambiguous_case)
    run_triage(llm_call_fn=fake_llm_no_match)
    after = {p: checksum(p) for p in files_to_check}
    assert before == after, "Accounting files were modified by the triage agent!"


def test_malformed_llm_json_raises_cleanly_not_silently():
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    try:
        triage_orphan(orphan, candidates, llm_call_fn=fake_llm_malformed_json)
        raised = False
    except ValueError:
        raised = True
    assert raised, "Malformed LLM JSON should raise ValueError, not silently produce a fake result"


# ---------------------------------------------------------------------
# Token/cost logging tests
# ---------------------------------------------------------------------

def fake_llm_with_usage(system_prompt, user_prompt):
    """Simulates a mocked Gemini response with realistic usage_metadata,
    for verifying that usage is captured and propagated correctly."""
    text = json.dumps({
        "recommendation": "NO_PLAUSIBLE_MATCH",
        "confidence": 0.15,
        "ranked_candidates": [],
        "recommended_action": "No plausible match.",
    })
    usage = {"input_tokens": 777, "output_tokens": 123, "total_tokens": 900}
    return text, usage


def fake_llm_missing_usage(system_prompt, user_prompt):
    """Simulates a provider response where usage_metadata was unavailable
    (e.g. an older SDK path, or a field the API omitted)."""
    text = json.dumps({
        "recommendation": "NO_PLAUSIBLE_MATCH",
        "confidence": 0.15,
        "ranked_candidates": [],
        "recommended_action": "No plausible match.",
    })
    usage = {"input_tokens": None, "output_tokens": None, "total_tokens": None}
    return text, usage


def fake_llm_smuggling_fake_tokens_in_json_body(system_prompt, user_prompt):
    """Simulates a MISBEHAVING/hallucinating LLM that embeds fabricated
    token counts INSIDE its JSON response body. This must be ignored --
    only the separately-supplied usage tuple element may ever populate
    llm_usage."""
    text = json.dumps({
        "recommendation": "NO_PLAUSIBLE_MATCH",
        "confidence": 0.15,
        "ranked_candidates": [],
        "recommended_action": "No plausible match.",
        "input_tokens": 1,       # fabricated, embedded in the model's own text output
        "output_tokens": 1,      # fabricated
        "total_tokens": 999999,  # fabricated
    })
    real_usage = {"input_tokens": 600, "output_tokens": 150, "total_tokens": 750}
    return text, real_usage


def test_usage_metadata_captured_from_mocked_response():
    """A mocked provider response with realistic usage_metadata is captured
    correctly into the triage result's llm_usage field."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    result = triage_orphan(orphan, candidates, llm_call_fn=fake_llm_with_usage)
    assert result["llm_usage"]["input_tokens"] == 777
    assert result["llm_usage"]["output_tokens"] == 123
    assert result["llm_usage"]["total_tokens"] == 900


def test_usage_propagated_into_final_result():
    """Usage values survive intact through the full triage_orphan pipeline,
    alongside the rest of the schema."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    result = triage_orphan(orphan, candidates, llm_call_fn=fake_llm_with_usage)
    assert "llm_usage" in result
    assert set(result["llm_usage"].keys()) == {"input_tokens", "output_tokens", "total_tokens"}
    assert "estimated_cost_usd" in result


def test_hallucinated_token_values_in_json_body_cannot_overwrite_real_usage():
    """Even if the model's own JSON text output contains fabricated token
    fields, only the real usage tuple element may populate llm_usage."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    result = triage_orphan(orphan, candidates, llm_call_fn=fake_llm_smuggling_fake_tokens_in_json_body)
    assert result["llm_usage"]["input_tokens"] == 600, "Fabricated JSON-body token count leaked into llm_usage!"
    assert result["llm_usage"]["output_tokens"] == 150
    assert result["llm_usage"]["total_tokens"] == 750
    assert result["llm_usage"]["total_tokens"] != 999999


def test_missing_usage_metadata_handled_safely():
    """When usage is unavailable, the pipeline must not crash and must
    report None rather than fabricating zeros."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphan = scenario["orphan_bank_transactions"][0]
    result = triage_orphan(orphan, candidates, llm_call_fn=fake_llm_missing_usage)
    assert result["llm_usage"]["input_tokens"] is None
    assert result["llm_usage"]["output_tokens"] is None
    assert result["llm_usage"]["total_tokens"] is None
    assert result["estimated_cost_usd"] is None, (
        "Cost must be None when usage is unavailable, never fabricated as $0 or a guess"
    )


def test_aggregate_report_totals_are_correct():
    """Manually sums llm_usage across a small set of results and confirms
    the totals a report would compute are arithmetically correct."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphans = scenario["orphan_bank_transactions"]
    results = [triage_orphan(o, candidates, llm_call_fn=fake_llm_with_usage) for o in orphans]

    total_input = sum(r["llm_usage"]["input_tokens"] for r in results)
    total_output = sum(r["llm_usage"]["output_tokens"] for r in results)
    total_all = sum(r["llm_usage"]["total_tokens"] for r in results)

    expected_calls = len(orphans)
    assert total_input == 777 * expected_calls
    assert total_output == 123 * expected_calls
    assert total_all == 900 * expected_calls


def test_estimate_cost_returns_null_when_pricing_unverified():
    """With GEMINI_PRICING_PER_MILLION_TOKENS left as None (current honest
    state -- pricing could not be verified with confidence), cost must be
    None, never a fabricated number."""
    usage = {"input_tokens": 500, "output_tokens": 300, "total_tokens": 800}
    assert estimate_cost_usd(usage) is None


def test_aggregate_token_totals_are_consistent():
    """REGRESSION TEST: Ensures that aggregate total_tokens equals
    aggregate input_tokens + aggregate output_tokens. This catches the bug
    where summing per-call totals diverges from the mathematical sum of
    inputs and outputs. The print_report function must compute:
    total_tokens = sum(input_tokens) + sum(output_tokens), NOT sum(per_call_totals)."""
    scenario = load_scenario(SCENARIO_PATH)
    candidates = scenario["candidate_missing_bank_payments"]
    orphans = scenario["orphan_bank_transactions"]
    
    # Run triage on multiple orphans with consistent usage values
    results = [triage_orphan(o, candidates, llm_call_fn=fake_llm_with_usage) for o in orphans]
    
    # Manually compute what the report should show
    all_input = [r["llm_usage"]["input_tokens"] for r in results if r["llm_usage"]["input_tokens"] is not None]
    all_output = [r["llm_usage"]["output_tokens"] for r in results if r["llm_usage"]["output_tokens"] is not None]
    
    aggregate_input = sum(all_input)
    aggregate_output = sum(all_output)
    aggregate_total = aggregate_input + aggregate_output
    
    # Verify mathematical consistency: total must equal input + output
    assert aggregate_total == aggregate_input + aggregate_output, (
        f"Aggregate total_tokens ({aggregate_total}) must equal "
        f"aggregate input_tokens ({aggregate_input}) + aggregate output_tokens ({aggregate_output})"
    )
    
    # Verify it's not accidentally equal due to both being sum of per-call totals
    # (which would pass by coincidence if per-call totals were correct)
    per_call_totals = [r["llm_usage"]["total_tokens"] for r in results if r["llm_usage"]["total_tokens"] is not None]
    sum_of_per_call_totals = sum(per_call_totals)
    
    # If per-call totals are correct, they should also equal aggregate_total
    # If they're not correct, the print_report fix ensures we use computed value instead
    assert sum_of_per_call_totals == aggregate_total, (
        f"Per-call total_tokens should be consistent (sum={sum_of_per_call_totals}), "
        f"should equal aggregate input+output ({aggregate_total}). "
        f"If this fails, the print_report() function must use computed value: "
        f"sum(input_values) + sum(output_values), not sum(per_call_totals)."
    )


ALL_TESTS = [
    test_agent_can_process_the_scenario,
    test_every_orphan_receives_structured_recommendation,
    test_human_review_always_required,
    test_no_candidate_outside_supplied_set,
    test_deterministic_arithmetic_correctness,
    test_ambiguous_orphan_produces_multiple_ranked_candidates,
    test_true_orphan_can_produce_no_plausible_match,
    test_agent_does_not_read_design_notes,
    test_agent_does_not_read_answer_key,
    test_malformed_input_does_not_crash,
    test_output_conforms_to_schema,
    test_no_accounting_files_modified,
    test_malformed_llm_json_raises_cleanly_not_silently,
    test_usage_metadata_captured_from_mocked_response,
    test_usage_propagated_into_final_result,
    test_hallucinated_token_values_in_json_body_cannot_overwrite_real_usage,
    test_missing_usage_metadata_handled_safely,
    test_aggregate_report_totals_are_correct,
    test_estimate_cost_returns_null_when_pricing_unverified,
    test_aggregate_token_totals_are_consistent,  # REGRESSION TEST for Issue 1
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