"""
generate_data.py

Generates 3 synthetic data sources for order-to-settlement reconciliation:
  - data/settlement_report.csv   (Razorpay settlement export)
  - data/order_ledger.csv        (merchant's internal order records)
  - data/bank_statement.csv      (bank credit entries)

Also writes data/ground_truth/answer_key.csv — the answer key of which
records have which injected error. This is what lets you report REAL
precision/recall later instead of a guessed number.

Usage:
    python generate_data.py --n 60 --seed 42
"""

import csv
import random
import argparse
import os
from datetime import datetime, timedelta

RAZORPAY_FEE_RATE = 0.02   # 2% platform fee
GST_RATE = 0.18            # 18% GST charged on the fee

# Each error type = one realistic way reconciliation breaks in the real world.
# "clean_match" records have NO error — they should match perfectly across all 3 sources.
ERROR_TYPES = [
    "clean_match",
    "clean_match",
    "clean_match",              # weighted so most records are clean (realistic ratio)
    "timing_lag",                # settlement/bank dates are a few days apart
    "fee_miscalculation",        # settled_amount doesn't match gross - fee - gst
    "missing_bank_entry",        # settlement exists, but no matching bank credit
    "duplicate_settlement",      # same payment settled twice in the settlement report
    "partial_refund_mismatch",   # order ledger shows full amount, settlement shows partial
    "rounding_difference",       # off by a few paise due to rounding
    "orphan_bank_credit",        # a bank credit exists with no matching settlement at all
]

def make_amount():
    return round(random.uniform(199, 24999), 2)

def fmt_date(d):
    return d.strftime("%Y-%m-%d")

def generate(n, seed, out_dir):
    random.seed(seed)
    base_date = datetime(2026, 8, 1)

    settlement_rows = []
    order_rows = []
    bank_rows = []
    ground_truth_rows = []

    settlement_id_counter = 1

    def next_settlement_id():
        nonlocal settlement_id_counter
        sid = f"setl_{seed}{settlement_id_counter:05d}"
        settlement_id_counter += 1
        return sid

    for i in range(1, n + 1):
        payment_id = f"pay_{seed}{i:04d}"
        order_id = f"order_{seed}{i:04d}"
        error_type = random.choice(ERROR_TYPES)

        order_date = base_date + timedelta(days=random.randint(0, 20))
        settle_date = order_date + timedelta(days=random.randint(1, 3))
        gross = make_amount()
        fee = round(gross * RAZORPAY_FEE_RATE, 2)
        gst = round(fee * GST_RATE, 2)
        settled = round(gross - fee - gst, 2)

        # --- Order ledger row (always exists, this is the merchant's source of truth) ---
        order_rows.append({
            "order_id": order_id,
            "payment_id": payment_id,
            "order_amount": gross,
            "order_date": fmt_date(order_date),
            "order_status": "paid",
        })

        # --- apply the error type ---
        bank_narration = f"RAZORPAY SETL/{payment_id[:10]}"

        if error_type == "clean_match":
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": settled,
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })

        elif error_type == "timing_lag":
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            # bank credit shows up 4-6 days later than the settlement date
            late_date = settle_date + timedelta(days=random.randint(4, 6))
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": settled,
                "credit_date": fmt_date(late_date), "narration": bank_narration,
            })

        elif error_type == "fee_miscalculation":
            wrong_settled = round(settled - random.uniform(5, 40), 2)
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": wrong_settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": wrong_settled,
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })

        elif error_type == "missing_bank_entry":
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            # no bank row added at all — money says settled but never appears in bank

        elif error_type == "duplicate_settlement":
            for _ in range(2):
                settlement_rows.append({
                    "settlement_id": next_settlement_id(),
                    "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                    "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                    "settlement_date": fmt_date(settle_date), "status": "settled",
                })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": settled,
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })

        elif error_type == "partial_refund_mismatch":
            partial = round(settled * random.uniform(0.4, 0.7), 2)
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": partial,
                "settlement_date": fmt_date(settle_date), "status": "partially_refunded",
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": partial,
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })

        elif error_type == "rounding_difference":
            drift = random.choice([-0.02, -0.01, 0.01, 0.02])
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": round(settled + drift, 2),
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })

        elif error_type == "orphan_bank_credit":
            # settlement + order exist normally, but ALSO add an unexplained bank credit
            settlement_rows.append({
                "settlement_id": next_settlement_id(),
                "payment_id": payment_id, "order_id": order_id, "gross_amount": gross,
                "razorpay_fee": fee, "gst_on_fee": gst, "settled_amount": settled,
                "settlement_date": fmt_date(settle_date), "status": "settled",
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}", "credited_amount": settled,
                "credit_date": fmt_date(settle_date), "narration": bank_narration,
            })
            bank_rows.append({
                "bank_txn_id": f"bnk_{seed}{i:04d}x", "credited_amount": round(make_amount(), 2),
                "credit_date": fmt_date(settle_date + timedelta(days=1)),
                "narration": "NEFT CR/UNKNOWN REF",
            })

        ground_truth_rows.append({
            "payment_id": payment_id,
            "order_id": order_id,
            "error_type": error_type,
            "should_flag": "no" if error_type == "clean_match" else "yes",
        })

    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "ground_truth"), exist_ok=True)

    def write_csv(path, rows, fieldnames):
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    write_csv(os.path.join(out_dir, "settlement_report.csv"), settlement_rows,
              ["settlement_id", "payment_id", "order_id", "gross_amount", "razorpay_fee",
               "gst_on_fee", "settled_amount", "settlement_date", "status"])
    write_csv(os.path.join(out_dir, "order_ledger.csv"), order_rows,
              ["order_id", "payment_id", "order_amount", "order_date", "order_status"])
    write_csv(os.path.join(out_dir, "bank_statement.csv"), bank_rows,
              ["bank_txn_id", "credited_amount", "credit_date", "narration"])
    write_csv(os.path.join(out_dir, "ground_truth", "answer_key.csv"), ground_truth_rows,
              ["payment_id", "order_id", "error_type", "should_flag"])

    # quick summary so you can eyeball the mix
    from collections import Counter
    counts = Counter(r["error_type"] for r in ground_truth_rows)
    print(f"Generated {n} orders -> {len(settlement_rows)} settlement rows, "
          f"{len(order_rows)} order rows, {len(bank_rows)} bank rows")
    print("Error type breakdown:")
    for et, c in sorted(counts.items(), key=lambda x: -x[1]):
        print(f"  {et:28s} {c}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=60, help="number of orders to generate")
    parser.add_argument("--seed", type=int, default=42, help="random seed for reproducibility")
    parser.add_argument("--out", type=str, default="data", help="output directory")
    args = parser.parse_args()
    generate(args.n, args.seed, args.out)
