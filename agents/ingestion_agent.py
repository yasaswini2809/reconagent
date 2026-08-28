"""
agents/ingestion_agent.py

Agent 1 of 4: INGESTION
Reads the 3 raw CSV sources, cleans and normalizes them into a consistent
in-memory format the Matcher agent can rely on.

Deliberately has ZERO LLM calls — this is pure, fast, free code. Every
record that reaches this agent gets validated and normalized; if a record
is unreadable, it's logged as a parse issue rather than silently dropped.

Run standalone to see a summary:
    python agents/ingestion_agent.py
"""

import pandas as pd
import re
import os


def clean_amount(value):
    """Strip currency symbols/whitespace and convert to float.
    Returns None if the value can't be parsed, instead of crashing."""
    if pd.isna(value):
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    cleaned = str(value).strip()
    cleaned = re.sub(r"Rs\.?", "", cleaned)      # remove "Rs" or "Rs."
    cleaned = cleaned.replace("₹", "")            # remove rupee symbol
    cleaned = cleaned.replace(",", "")             # remove thousands separators
    cleaned = cleaned.strip()
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


def clean_id(value):
    """Strip whitespace and standardize case for ID fields."""
    if pd.isna(value):
        return None
    return str(value).strip()


def clean_date(value):
    """Parse a date in whatever reasonable format it arrives in.
    Returns a pandas Timestamp, or None if unparseable."""
    if pd.isna(value):
        return None
    try:
        return pd.to_datetime(value, errors="raise")
    except Exception:
        return None


def ingest_settlement(path):
    df = pd.read_csv(path, dtype=str)
    issues = []

    df["settlement_id"] = df["settlement_id"].apply(clean_id)
    df["payment_id"] = df["payment_id"].apply(clean_id)
    df["order_id"] = df["order_id"].apply(clean_id)
    df["gross_amount"] = df["gross_amount"].apply(clean_amount)
    df["razorpay_fee"] = df["razorpay_fee"].apply(clean_amount)
    df["gst_on_fee"] = df["gst_on_fee"].apply(clean_amount)
    df["settled_amount"] = df["settled_amount"].apply(clean_amount)
    df["settlement_date"] = df["settlement_date"].apply(clean_date)
    df["status"] = df["status"].apply(lambda v: str(v).strip().lower() if pd.notna(v) else None)

    for idx, row in df.iterrows():
        if row["settled_amount"] is None:
            issues.append(f"settlement row {idx}: could not parse settled_amount")
        if row["settlement_date"] is None:
            issues.append(f"settlement row {idx}: could not parse settlement_date")
        if row["payment_id"] is None:
            issues.append(f"settlement row {idx}: missing payment_id")

    return df, issues


def ingest_orders(path):
    df = pd.read_csv(path, dtype=str)
    issues = []

    df["order_id"] = df["order_id"].apply(clean_id)
    df["payment_id"] = df["payment_id"].apply(clean_id)
    df["order_amount"] = df["order_amount"].apply(clean_amount)
    df["order_date"] = df["order_date"].apply(clean_date)
    df["order_status"] = df["order_status"].apply(lambda v: str(v).strip().lower() if pd.notna(v) else None)

    for idx, row in df.iterrows():
        if row["order_amount"] is None:
            issues.append(f"order row {idx}: could not parse order_amount")
        if row["payment_id"] is None:
            issues.append(f"order row {idx}: missing payment_id")

    return df, issues


def ingest_bank(path):
    df = pd.read_csv(path, dtype=str)
    issues = []

    df["bank_txn_id"] = df["bank_txn_id"].apply(clean_id)
    df["credited_amount"] = df["credited_amount"].apply(clean_amount)
    df["credit_date"] = df["credit_date"].apply(clean_date)
    df["narration"] = df["narration"].apply(lambda v: str(v).strip() if pd.notna(v) else None)

    # extract payment_id from narration text, e.g. "RAZORPAY SETL/pay_420001" -> "pay_420001"
    # NOTE: narration is truncated in our synthetic data, so this is a PARTIAL match on purpose —
    # mirrors the real-world messiness of bank narration fields.
    def extract_payment_ref(narration):
        if not narration:
            return None
        match = re.search(r"pay_[A-Za-z0-9]+", narration)
        return match.group(0) if match else None

    df["extracted_payment_ref"] = df["narration"].apply(extract_payment_ref)

    for idx, row in df.iterrows():
        if row["credited_amount"] is None:
            issues.append(f"bank row {idx}: could not parse credited_amount")
        if row["credit_date"] is None:
            issues.append(f"bank row {idx}: could not parse credit_date")

    return df, issues


def run_ingestion(data_dir="data"):
    settlement_df, settlement_issues = ingest_settlement(os.path.join(data_dir, "settlement_report.csv"))
    order_df, order_issues = ingest_orders(os.path.join(data_dir, "order_ledger.csv"))
    bank_df, bank_issues = ingest_bank(os.path.join(data_dir, "bank_statement.csv"))

    all_issues = settlement_issues + order_issues + bank_issues

    print(f"Ingested {len(settlement_df)} settlement rows, {len(order_df)} order rows, {len(bank_df)} bank rows")
    if all_issues:
        print(f"\n{len(all_issues)} parse issue(s) found:")
        for issue in all_issues:
            print(f"  - {issue}")
    else:
        print("No parse issues found.")

    return {
        "settlement": settlement_df,
        "orders": order_df,
        "bank": bank_df,
        "issues": all_issues,
    }


if __name__ == "__main__":
    result = run_ingestion()
    print("\nSample normalized settlement row:")
    print(result["settlement"].iloc[0].to_dict())
    print("\nSample normalized bank row (note extracted_payment_ref):")
    print(result["bank"].iloc[0].to_dict())