"""Does the retriever find the views a question needs?   python catalog/eval.py

TUNE questions may be used to improve semantics.py. HELD_OUT questions may not: they show how it does on wording nobody tuned for.
If you change semantics.py because of a held-out miss, move that question to TUNE and write a new one.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from catalog.retriever import Retriever

TUNE = [
    ("Show the daily trend of money in and money out", {"daily_summary"}),
    ("Give me an overview of the bank", {"daily_summary"}),
    ("How many new customers joined each month?", {"dim_customer"}),
    ("Customers by segment and province", {"dim_customer"}),
    ("How many high risk customers do we have?", {"dim_customer"}),
    ("Total deposits by product type", {"dim_account"}),
    ("How many accounts are frozen?", {"dim_account"}),
    ("Deposit balance at the end of each month", {"fct_account_balance_daily"}),
    ("Transaction volume by channel", {"fct_transactions"}),
    ("How much salary was paid in last month?", {"fct_transactions"}),
    ("How many transactions failed yesterday?", {"fct_transactions"}),
    ("Card spending by merchant category", {"fct_card_transactions"}),
    ("Top 10 merchants by spend", {"fct_card_transactions"}),
    ("Card spending by customer segment", {"fct_card_transactions", "dim_customer"}),
    ("Card spending by age band", {"fct_card_transactions", "dim_customer"}),
    ("Why are cards being declined?", {"fct_card_transactions"}),
    ("Share of online versus in-person purchases", {"fct_card_transactions"}),
    ("Which customers are using more than 80% of their credit limit?", {"fct_card_statements"}),
    ("Overdue credit card statements by month", {"fct_card_statements"}),
    ("How do customers pay their credit card bill, full or minimum?", {"fct_card_payments"}),
    ("Loan approval rate by credit score", {"fct_loan_applications"}),
    ("Loan approval rate by branch", {"fct_loan_applications"}),
    ("Outstanding loan balance by product", {"fct_loans"}),
    ("Interest collected on loans each month", {"fct_loan_payments"}),
    ("Loan installments due in the next 30 days", {"fct_loan_installments"}),
    ("How many loans are past due by bucket?", {"fct_loan_delinquency"}),
    ("Delinquent loans by customer risk rating", {"fct_loan_delinquency", "dim_customer"}),
    ("Failed logins per day", {"fct_logins"}),
    ("Fraud alerts by rule", {"fct_fraud_alerts"}),
    ("Which fraud rule has the most false positives?", {"fct_fraud_alerts"}),
    ("Confirmed fraud losses by month", {"fct_fraud_cases"}),
    ("How long does it take to close a fraud case?", {"fct_fraud_cases"}),
    ("Fraud alerts by customer segment", {"fct_fraud_alerts", "dim_customer"}),
    ("AML alerts by severity", {"fct_aml_alerts"}),
    ("Structuring alerts in the last 90 days", {"fct_aml_alerts"}),
    ("How many LCTR and STR reports were filed?", {"fct_regulatory_reports"}),
    ("Wire transfers to high risk countries", {"fct_transfers"}),
    ("Monthly fee income and waived fees", {"fct_account_fees"}),
    ("Bank income versus expense by month", {"fct_gl_entries"}),
    ("Which branches have the largest cash variance?", {"fct_teller_recon"}),
]
HELD_OUT = [
    ("What did people spend on groceries in November?", {"fct_card_transactions"}),
    ("Are younger clients borrowing more than older ones?", {"fct_loans", "dim_customer"}),
    ("Which province holds the most savings?", {"dim_account"}),
    ("How much cash do people take out of ATMs each week?", {"fct_transactions"}),
    ("How much money left the country last quarter?", {"fct_transfers"}),
    ("Who has been overdrawn the longest?", {"fct_overdraft_usage"}),
    ("Are we making a profit?", {"fct_gl_entries"}),
    ("How many mortgage requests did we turn down?", {"fct_loan_applications"}),
    ("Number of people locked out of their account online", {"fct_logins"}),
    ("How much did we lose to scammers this year?", {"fct_fraud_cases"}),
    ("Which detection rules are too noisy?", {"fct_fraud_alerts"}),
    ("Were any government filings late?", {"fct_regulatory_reports"}),
    ("How many ID documents were rejected and why?", {"fct_kyc_verifications"}),
    ("Which teller drawers came up short?", {"fct_teller_recon"}),
    ("Is the data healthy, did any checks fail?", {"fct_data_quality_checks"}),
    ("Hydro and phone bills paid automatically", {"fct_bill_payments"}),
    ("Do premium customers use their credit cards more?", {"fct_card_transactions", "dim_customer"}),
    ("Borrowers who missed an installment in Ontario", {"fct_loan_delinquency", "dim_customer"}),
    ("How many cash machines are broken?", {"dim_atm"}),
    ("Compare e-Transfers and wires by month", {"fct_transfers"}),
]


def score(r: Retriever, name: str, questions: list) -> tuple[int, int]:
    ok = size = first = 0
    print(f"\n{name}")
    for q, need in questions:
        got = r.retrieve(q)["views"]
        size += len(got)
        first += got[0] in need
        if need <= set(got):
            ok += 1
        else:
            print(f"  MISSED {sorted(need - set(got))}  <- {q}\n         got {got}")
    n = len(questions)
    print(f"  all needed views found: {ok}/{n} ({100 * ok / n:.0f}%)   best match is a needed view: {first}/{n}   views returned on average: {size / n:.1f} of {len(r.views)}")
    return ok, n


def main() -> int:
    r = Retriever.load()
    unknown = {v for _, need in TUNE + HELD_OUT for v in need} - set(r.views)
    if unknown:
        sys.exit(f"Questions name views that do not exist: {sorted(unknown)}")
    score(r, "TUNE", TUNE)
    score(r, "HELD_OUT", HELD_OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
