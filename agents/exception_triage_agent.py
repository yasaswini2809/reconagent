"""
agents/exception_triage_agent.py

Agent 3: EXCEPTION TRIAGE (LLM)

The ONLY agent in this pipeline that calls an LLM, and only for the narrow
slice of ambiguity the Day 3 deterministic engine could not resolve:
orphan bank credits with no clean payment_id match.

STRICT SEPARATION OF CONCERNS:
  - All arithmetic (amount differences, date differences) is computed in
    Python, deterministically, BEFORE the LLM is ever called. The LLM never
    performs subtraction or date math -- it receives the computed facts and
    reasons over narration text + multi-signal conflict.
  - The LLM's structured JSON output is validated against the exact
    candidate set supplied to it. Any hallucinated payment_id is rejected,
    not silently trusted.
  - Every result is recommendation-only: human_review_required is always
    True, and this module has no code path that writes to any ledger,
    settlement, bank, or reconciliation file.

INPUT: data/day4_scenario/scenario.json ONLY.
NEVER reads: DESIGN_NOTES_internal.md, data/ground_truth/answer_key.csv.
(Verifiable by inspection -- neither filename appears anywhere below.)

Run standalone:
    python agents/exception_triage_agent.py
If GEMINI_API_KEY is not set, this prints an actionable message and
exits cleanly rather than pretending an LLM call happened.
"""

import os
import sys
import json
import re
from datetime import datetime, date, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SCENARIO_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "day4_scenario", "scenario.json"
)

GEMINI_MODEL = "gemini-3.6-flash"  # gemini-2.5-flash was retired for new users as of
# Aug 2026 (confirmed via live 404 from the API itself); this is Google's stated
# replacement. Verify current free-tier eligibility at https://ai.google.dev/pricing
# or in Google AI Studio before running, since this lineup shifts often.

# --- PRICING (single source of truth, update here only) -------------------
# As of this writing, published per-token pricing for gemini-3.6-flash is
# GENUINELY CONFLICTING across sources: Google's own Cloud/Vertex pricing page
# lists an introductory rate ($0.75 / $3.75 per 1M input/output tokens) valid
# through Dec 31 2026, while several other sources describe standard pricing
# ($1.50 / $7.50) as already in effect. These may also refer to different
# billing surfaces (Vertex AI vs. the Gemini Developer API / AI Studio used
# here). This could not be verified with confidence, so per explicit
# instruction this is left as None rather than guessed -- estimated_cost_usd
# will be reported as null. This is a placeholder for a human to fill in
# once official Gemini Developer API pricing for this exact model is
# confirmed directly from https://ai.google.dev/pricing.
GEMINI_PRICING_PER_MILLION_TOKENS = None  # e.g. {"input": 0.75, "output": 3.75} once verified

VALID_RECOMMENDATIONS = {"PROBABLE_MATCH", "POSSIBLE_MATCH", "NO_PLAUSIBLE_MATCH"}

SYSTEM_PROMPT = """You are an exception-triage assistant for a financial reconciliation controller.

You do not perform accounting actions. You evaluate evidence and produce a recommendation for human review.

Rules you must follow:
- Never invent transaction facts. Only use the candidates and evidence explicitly supplied to you.
- Never introduce a payment_id that is not in the supplied candidate list.
- Never treat a weak signal as conclusive.
- Explicitly identify conflicting evidence when it exists (e.g. one candidate has better amount similarity but worse date proximity than another).
- If evidence is insufficient to support any candidate, return NO_PLAUSIBLE_MATCH rather than forcing a low-confidence guess.
- Amount differences and date differences have already been calculated for you in Python. Do not recompute or contradict these numbers -- reason about what they mean, not what they are.

Confidence scale (use this precisely, do not inflate):
- 0.90-1.00: Strong multi-signal evidence with little contradiction.
- 0.70-0.89: Good evidence but meaningful uncertainty remains.
- 0.50-0.69: Weak or competing evidence; human review is especially important.
- Below 0.50: Insufficient evidence; you should generally prefer NO_PLAUSIBLE_MATCH.

You must respond with ONLY a single valid JSON object, no markdown fences, no prose before or after. Schema:
{
  "recommendation": "PROBABLE_MATCH" | "POSSIBLE_MATCH" | "NO_PLAUSIBLE_MATCH",
  "confidence": <float 0.0-1.0>,
  "ranked_candidates": [
    {
      "payment_id": "<must exactly match a supplied candidate payment_id>",
      "rank": <int, 1 = most plausible>,
      "supporting_signals": ["<short phrase>", ...],
      "contradicting_signals": ["<short phrase>", ...],
      "reasoning": "<1-3 sentences explaining this candidate's plausibility, explicitly naming any conflict between signals>"
    }
  ],
  "recommended_action": "<1 sentence, e.g. 'Escalate to controller for manual review against pay_420010 as the leading hypothesis.'>"
}
If recommendation is NO_PLAUSIBLE_MATCH, ranked_candidates may be an empty list.
"""


def load_scenario(path=SCENARIO_PATH):
    """Load ONLY scenario.json. Never touches answer_key.csv or DESIGN_NOTES_internal.md."""
    with open(path, "r") as f:
        return json.load(f)


def _parse_date(d):
    if not d:
        return None
    try:
        y, m, day_ = map(int, str(d).split("-"))
        return date(y, m, day_)
    except (ValueError, AttributeError):
        return None


def compute_deterministic_evidence(orphan, candidates):
    """
    Pure Python, no LLM. Computes amount_difference and date_difference_days
    for every (orphan, candidate) pair -- the ONLY source of truth for
    arithmetic in this pipeline. Handles malformed/missing fields gracefully
    (returns None for that field) rather than crashing.
    """
    evidence = []
    orphan_amount = orphan.get("credited_amount")
    orphan_date = _parse_date(orphan.get("credit_date"))
    narration = orphan.get("narration") or ""

    for c in candidates:
        payment_id = c.get("payment_id")
        if payment_id is None:
            continue  # malformed candidate entry, skip rather than crash

        settled = c.get("settled_amount")
        settle_date = _parse_date(c.get("settlement_date"))

        amount_difference = None
        if orphan_amount is not None and settled is not None:
            try:
                amount_difference = round(abs(float(orphan_amount) - float(settled)), 2)
            except (ValueError, TypeError):
                amount_difference = None

        date_difference_days = None
        if orphan_date is not None and settle_date is not None:
            date_difference_days = abs((orphan_date - settle_date).days)

        # Mechanical substring check (not "interpretation" -- interpreting
        # messy/garbled narration is the LLM's job). This just tells the LLM
        # whether a numeric fragment technically appears, as one more
        # deterministic fact to reason over.
        narration_digits = re.findall(r"\d+", narration)
        payment_digits = re.sub(r"\D", "", payment_id or "")
        narration_fragment_match = any(
            frag in payment_digits for frag in narration_digits if len(frag) >= 3
        )

        evidence.append({
            "payment_id": payment_id,
            "order_id": c.get("order_id"),
            "settlement_id": c.get("settlement_id"),
            "settled_amount": settled,
            "settlement_date": c.get("settlement_date"),
            "amount_difference": amount_difference,
            "date_difference_days": date_difference_days,
            "narration_fragment_match": narration_fragment_match,
        })

    return evidence


def build_prompt(orphan, evidence):
    """User-facing prompt: deterministic facts + raw narration text only.
    No hints about which candidate is intended -- the model sees exactly
    what a controller would see."""
    lines = [
        "Orphan bank transaction:",
        f"  bank_txn_id: {orphan.get('bank_txn_id')}",
        f"  credited_amount: {orphan.get('credited_amount')}",
        f"  credit_date: {orphan.get('credit_date')}",
        f"  narration: \"{orphan.get('narration')}\"",
        "",
        "Candidate missing-bank payments (the COMPLETE set -- do not consider "
        "any payment_id not listed here):",
    ]
    for e in evidence:
        lines.append(
            f"  - payment_id: {e['payment_id']}, order_id: {e['order_id']}, "
            f"settlement_id: {e['settlement_id']}, settled_amount: {e['settled_amount']}, "
            f"settlement_date: {e['settlement_date']}, "
            f"amount_difference: {e['amount_difference']}, "
            f"date_difference_days: {e['date_difference_days']}, "
            f"narration_numeric_fragment_appears_in_payment_id: {e['narration_fragment_match']}"
        )
    lines.append("")
    lines.append(
        "Evaluate this orphan against the candidates above. Weigh amount similarity, "
        "date proximity, and narration evidence together -- do not simply pick the "
        "candidate with the smallest amount difference. Explicitly note any conflict "
        "between signals (e.g. one candidate is closer on amount, another is closer on date)."
    )
    return "\n".join(lines)


def call_llm(system_prompt, user_prompt):
    """
    The ONLY function in this module that talks to an external LLM provider.
    Currently backed by the Google Gemini API (free tier). Deliberately
    isolated behind this fixed (system_prompt, user_prompt) -> (text, usage)
    interface so tests can inject a fake version of this function -- and so
    the rest of the pipeline (prompt building, response parsing, candidate
    validation, schema assembly) remains completely provider-independent.

    Returns a tuple: (raw_text: str, usage: dict). `usage` comes ONLY from
    the real API response's usage_metadata -- it is never parsed out of the
    model's own generated text, so nothing in the JSON body the model
    produces can influence or overwrite it.
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. This agent requires a real Gemini "
            "API key to perform LLM-based triage.\n"
            "  Mac/Linux:   export GEMINI_API_KEY=your-key-here\n"
            "  Windows cmd: set GEMINI_API_KEY=your-key-here\n"
            "Get a free key at https://aistudio.google.com/apikey\n"
            "No LLM call was made. Deterministic reconciliation alone cannot "
            "resolve this ambiguity by design (see the Day 4 audit)."
        )

    from google import genai
    from google.genai import types
    from google.genai import errors as genai_errors
    import time

    client = genai.Client(api_key=api_key)

    # Retry ONLY on transient server-side unavailability (503) -- Google's
    # own error message confirms this is temporary demand overload, not a
    # configuration or code problem. Any other error (bad key, malformed
    # request, etc.) fails immediately, honestly, no masking.
    MAX_ATTEMPTS = 3
    BACKOFF_SECONDS = [2, 4, 8]

    response = None
    last_error = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0,
                ),
            )
            break
        except genai_errors.ServerError as e:
            last_error = e
            if attempt < MAX_ATTEMPTS - 1:
                wait = BACKOFF_SECONDS[attempt]
                print(f"  [call_llm] Gemini server error ({e}), retrying in {wait}s "
                      f"(attempt {attempt + 1}/{MAX_ATTEMPTS})...")
                time.sleep(wait)
            else:
                raise RuntimeError(
                    f"Gemini API returned a server error after {MAX_ATTEMPTS} attempts: {e}. "
                    f"This is a transient upstream issue (high demand), not a code or "
                    f"configuration problem. Try again later."
                ) from e

    # Extract usage_metadata defensively -- current official Gemini docs
    # confirm these field names (prompt_token_count, candidates_token_count,
    # total_token_count), but we never assume the object or any individual
    # field is present, per the safety requirement.
    usage_obj = getattr(response, "usage_metadata", None)
    usage = {
        "input_tokens": getattr(usage_obj, "prompt_token_count", None) if usage_obj else None,
        "output_tokens": getattr(usage_obj, "candidates_token_count", None) if usage_obj else None,
        "total_tokens": getattr(usage_obj, "total_token_count", None) if usage_obj else None,
    }

    # Translate ONLY the provider response shape into the same raw text the
    # previous Anthropic path returned, now paired with real usage data.
    # parse_llm_response() is completely unchanged and still does its own
    # defensive markdown-fence stripping + JSON validation regardless of
    # which provider produced the text.
    return response.text, usage


def parse_llm_response(raw_text, valid_payment_ids):
    """
    Parses and validates the LLM's JSON output. Any payment_id NOT in
    valid_payment_ids is silently dropped from ranked_candidates -- the LLM
    must never be trusted to introduce a candidate it wasn't given.
    """
    text = raw_text.strip()
    text = re.sub(r"^```(json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"LLM did not return valid JSON: {e}\nRaw response: {raw_text[:500]}")

    if parsed.get("recommendation") not in VALID_RECOMMENDATIONS:
        raise ValueError(f"Invalid recommendation value: {parsed.get('recommendation')}")

    confidence = parsed.get("confidence")
    if not isinstance(confidence, (int, float)) or not (0.0 <= confidence <= 1.0):
        raise ValueError(f"Invalid confidence value: {confidence}")

    ranked = parsed.get("ranked_candidates", [])
    filtered = [c for c in ranked if c.get("payment_id") in valid_payment_ids]

    return {
        "recommendation": parsed["recommendation"],
        "confidence": float(confidence),
        "ranked_candidates": filtered,
        "recommended_action": parsed.get("recommended_action", ""),
    }


def estimate_cost_usd(usage):
    """
    Returns None (not $0, not fabricated) if pricing is unverified -- see
    GEMINI_PRICING_PER_MILLION_TOKENS. Returns None if usage itself is
    incomplete. This is a SEPARATE concept from what was actually charged:
    on the free tier, actual charged cost is always $0 regardless of this
    value, but token usage is still real and still reported.
    """
    if GEMINI_PRICING_PER_MILLION_TOKENS is None:
        return None
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if input_tokens is None or output_tokens is None:
        return None
    input_cost = (input_tokens / 1_000_000) * GEMINI_PRICING_PER_MILLION_TOKENS["input"]
    output_cost = (output_tokens / 1_000_000) * GEMINI_PRICING_PER_MILLION_TOKENS["output"]
    return round(input_cost + output_cost, 6)


def triage_orphan(orphan, candidates, llm_call_fn=call_llm):
    """
    Full pipeline for ONE orphan: deterministic evidence -> prompt -> LLM ->
    validated, schema-conforming result. llm_call_fn is injectable for testing.
    llm_call_fn must return (raw_text: str, usage: dict).
    """
    evidence = compute_deterministic_evidence(orphan, candidates)
    evidence_by_id = {e["payment_id"]: e for e in evidence}
    valid_payment_ids = set(evidence_by_id.keys())

    user_prompt = build_prompt(orphan, evidence)
    raw_response, llm_usage = llm_call_fn(SYSTEM_PROMPT, user_prompt)
    llm_result = parse_llm_response(raw_response, valid_payment_ids)

    # llm_usage comes ONLY from the llm_call_fn's second return value (the
    # real API's usage_metadata) -- nothing from llm_result / the parsed
    # JSON body is ever consulted here, so the model's own text output has
    # no path to influence these numbers.
    if not isinstance(llm_usage, dict):
        llm_usage = {"input_tokens": None, "output_tokens": None, "total_tokens": None}
    llm_usage = {
        "input_tokens": llm_usage.get("input_tokens"),
        "output_tokens": llm_usage.get("output_tokens"),
        "total_tokens": llm_usage.get("total_tokens"),
    }

    # Merge the LLM's language/context judgment with Python's deterministic
    # arithmetic. Final numeric fields ALWAYS come from `evidence`, never
    # from anything the LLM echoed back -- this is enforced structurally,
    # not just requested in the prompt.
    ranked_candidates = []
    for c in llm_result["ranked_candidates"]:
        pid = c["payment_id"]
        det = evidence_by_id[pid]
        ranked_candidates.append({
            "payment_id": pid,
            "rank": c.get("rank"),
            "amount_difference": det["amount_difference"],
            "date_difference_days": det["date_difference_days"],
            "narration_evidence": orphan.get("narration"),
            "supporting_signals": c.get("supporting_signals", []),
            "contradicting_signals": c.get("contradicting_signals", []),
            "reasoning": c.get("reasoning", ""),
        })
    ranked_candidates.sort(key=lambda c: c.get("rank") if c.get("rank") is not None else 999)

    return {
        "bank_txn_id": orphan.get("bank_txn_id"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "recommendation": llm_result["recommendation"],
        "confidence": llm_result["confidence"],
        "ranked_candidates": ranked_candidates,
        "human_review_required": True,   # ALWAYS True -- no automatic resolution path exists
        "recommended_action": llm_result["recommended_action"],
        "candidates_considered": sorted(valid_payment_ids),
        "deterministic_evidence": evidence,
        "llm_usage": llm_usage,
        "estimated_cost_usd": estimate_cost_usd(llm_usage),
    }


def run_triage(scenario_path=SCENARIO_PATH, llm_call_fn=call_llm):
    """Main entry point. Processes every orphan_bank_transaction in scenario.json.
    Reads ONLY scenario.json -- no other file is opened anywhere in this module."""
    scenario = load_scenario(scenario_path)
    candidates = scenario["candidate_missing_bank_payments"]
    orphans = scenario["orphan_bank_transactions"]
    return [triage_orphan(o, candidates, llm_call_fn=llm_call_fn) for o in orphans]


def print_report(results):
    print("=" * 50)
    print("EXCEPTION TRIAGE REPORT")
    print("=" * 50)
    for r in results:
        print(f"\nOrphan: {r['bank_txn_id']}")
        print(f"Recommendation: {r['recommendation']}")
        print(f"Confidence: {r['confidence']:.2f}")
        print("\nRanked candidates:")
        if not r["ranked_candidates"]:
            print("  (none -- no plausible match found)")
        for c in r["ranked_candidates"]:
            print(f"  {c['rank']}. {c['payment_id']}")
            print(f"     Amount difference: Rs {c['amount_difference']}")
            print(f"     Date difference: {c['date_difference_days']} days")
            print(f"     Narration evidence: \"{c['narration_evidence']}\"")
            print(f"     Supporting: {c['supporting_signals']}")
            print(f"     Contradicting: {c['contradicting_signals']}")
            print(f"     Reasoning: {c['reasoning']}")
        print("\nHuman approval required: YES")
        print(f"Recommended action: {r['recommended_action']}")
        print("-" * 50)

    # --- Aggregate usage/cost summary -----------------------------------
    # Never assumes usage is present -- fake-LLM test runs may have None
    # for every field, and this section degrades gracefully rather than
    # crashing or fabricating zeros.
    print("\n" + "=" * 50)
    print("LLM USAGE & COST SUMMARY")
    print("=" * 50)
    total_calls = len(results)
    input_values = [r["llm_usage"]["input_tokens"] for r in results if r["llm_usage"]["input_tokens"] is not None]
    output_values = [r["llm_usage"]["output_tokens"] for r in results if r["llm_usage"]["output_tokens"] is not None]
    total_values = [r["llm_usage"]["total_tokens"] for r in results if r["llm_usage"]["total_tokens"] is not None]
    costs = [r["estimated_cost_usd"] for r in results if r["estimated_cost_usd"] is not None]

    print(f"Total LLM calls: {total_calls}")
    print(f"Total input tokens: {sum(input_values) if input_values else 'unavailable'}")
    print(f"Total output tokens: {sum(output_values) if output_values else 'unavailable'}")
    # Compute aggregate total_tokens as sum(input) + sum(output) for mathematical consistency
    if input_values and output_values:
        aggregate_total = sum(input_values) + sum(output_values)
        print(f"Total tokens: {aggregate_total}")
        if total_calls:
            print(f"Average tokens per call: {aggregate_total / total_calls:.1f}")
        else:
            print("Average tokens per call: unavailable")
    else:
        print(f"Total tokens: unavailable")
        print("Average tokens per call: unavailable")

    if costs:
        print(f"Estimated cost (if metered): ${sum(costs):.6f}")
    else:
        print("Estimated cost (if metered): null -- pricing not verified with confidence (see GEMINI_PRICING_PER_MILLION_TOKENS)")
    print("Actual charged cost on current free tier: $0.00 (token usage above is real measured usage, NOT zero)")


if __name__ == "__main__":
    try:
        results = run_triage()
        print_report(results)
    except RuntimeError as e:
        print("EXCEPTION TRIAGE AGENT -- CANNOT RUN")
        print(str(e))
        sys.exit(1)
    except FileNotFoundError as e:
        print(f"Could not find scenario file: {e}")
        sys.exit(1)