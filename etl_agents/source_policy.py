"""What the ETL agents may read. Everything they build goes on to analysts and dashboards, so personal data is cut off at the source.

The list is turned into column-level GRANTs by install.py. PostgreSQL itself refuses a blocked column, whatever SQL an LLM writes.
"""
import re

SCHEMAS = ["ref", "ops", "cust", "acct", "txn", "card", "loan", "risk", "aml"]
# Not a source: `audit` holds the bank's own logs (with old and new row values), `mart` is the hand-written answer key the agents are scored against.

PERSONAL, SECRET, FREE_TEXT = "identifies a person", "secret or account identifier", "free text typed by staff or a system"
GROUND_TRUTH = "marks the simulated fraud cases, so it would give the answer away"

BLOCKED = {
    "cust.customer": {"closure_reason": FREE_TEXT},
    "cust.customer_individual": dict.fromkeys(["first_name", "middle_name", "last_name", "date_of_birth", "sin_encrypted"], PERSONAL),
    "cust.customer_business": dict.fromkeys(["legal_name", "operating_name", "business_number", "primary_contact_name"], PERSONAL),
    "cust.customer_contact": {"contact_value": PERSONAL},
    "cust.customer_address": dict.fromkeys(["address_line1", "address_line2", "postal_code"], PERSONAL),
    "cust.customer_device": {"device_fingerprint": PERSONAL},
    "cust.beneficiary": dict.fromkeys(["full_name", "date_of_birth", "contact_phone"], PERSONAL),
    "cust.kyc_document": dict.fromkeys(["document_number_encrypted", "file_reference"], PERSONAL),
    "cust.kyc_verification": {"rejection_reason": FREE_TEXT},
    "cust.customer_risk_rating": {"rating_reason": FREE_TEXT},
    "acct.account": {"account_number": SECRET},
    "acct.account_fee": {"waiver_reason": FREE_TEXT},
    "acct.account_status_history": {"change_reason": FREE_TEXT},
    "card.card": {"card_token": SECRET, "cardholder_name": PERSONAL},
    "card.card_charge": {"description": FREE_TEXT},
    "card.card_dispute": {"resolution_notes": FREE_TEXT},
    "card.card_limit_history": {"change_reason": FREE_TEXT},
    "card.card_status_history": {"change_reason": FREE_TEXT},
    "card.card_transaction": {"ip_address": PERSONAL, "auth_code": SECRET},
    "loan.collateral": {"description": FREE_TEXT, "registration_number": PERSONAL},
    "loan.loan_application": {"decision_reason": FREE_TEXT},
    "loan.loan_status_history": {"change_reason": FREE_TEXT},
    "ops.branch": dict.fromkeys(["address_line", "postal_code", "phone"], "contact detail"),
    "ops.employee": dict.fromkeys(["first_name", "last_name", "email"], PERSONAL),
    "ops.rm_assignment": {"assignment_reason": FREE_TEXT},
    "ops.service_ticket": dict.fromkeys(["subject", "description"], FREE_TEXT),
    "risk.login_event": {"ip_address": PERSONAL},
    "risk.fraud_alert": {"alert_reason": FREE_TEXT},
    "risk.fraud_case": {"resolution_notes": FREE_TEXT},
    "risk.fraud_case_action": {"action_notes": FREE_TEXT},
    "aml.aml_alert": {"review_notes": FREE_TEXT},
    "aml.pep_flag": {"position_held": PERSONAL},
    "aml.suspicious_txn_report": {"suspicion_summary": FREE_TEXT},
    "aml.watchlist": dict.fromkeys(["entity_name", "aliases", "date_of_birth"], PERSONAL),
    "txn.transaction": {"description": "holds people's names", "source_system_id": GROUND_TRUTH},
    "txn.pending_transaction": {"description": "holds people's names"},
    "txn.transaction_reversal": {"reason": FREE_TEXT},
    "txn.payee": {"payee_name": PERSONAL, "payee_account_ref": SECRET},
    "txn.bill_payment": {"bill_reference": SECRET},
    "txn.transfer": {"external_recipient_name": PERSONAL, "external_account_ref": SECRET, "interac_reference": SECRET},
}

# A column that sounds personal must be blocked above or listed here on purpose. Otherwise install.py stops, so that a column
# added to the bank next month is not handed to the agents by accident.
SOUNDS_PERSONAL = re.compile(r"(name|birth|email|phone|address|(^|_)ip(_|$)|encrypted|token|note|description|reason|summary|alias|contact_value|fingerprint|"
                             r"account_number|account_ref|source_system)")
REVIEWED = {
    "aml.aml_rule.rule_name", "aml.aml_rule.description", "aml.watchlist.list_name", "card.card_dispute.reason_code", "card.card_transaction.decline_reason",
    "cust.customer_address.address_id", "cust.customer_address.address_type", "cust.customer_device.os_name", "loan.credit_check.bureau_name",
    "ops.atm_terminal.location_description", "ops.branch.branch_name", "ops.region.region_name", "ref.channel.channel_name", "ref.city.city_name",
    "ref.country.country_name", "ref.currency.currency_name", "ref.customer_segment.segment_name", "ref.customer_segment.description",
    "ref.fee_type.fee_name", "ref.kyc_document_type.type_name", "ref.merchant_category.mcc_description", "ref.product.product_name",
    "ref.province.province_name", "ref.transaction_type.type_name", "risk.fraud_rule.rule_name", "risk.fraud_rule.description",
    "risk.login_event.failure_reason", "txn.gl_account.gl_name", "txn.merchant.merchant_name",
}


def allowed_columns(columns: dict[str, list[str]]) -> dict[str, list[str]]:
    """{table: its columns} as they are in the database -> the columns to grant. Raises when the policy and the database disagree."""
    problems = [f"{t}.{c} is blocked but does not exist" for t, cs in BLOCKED.items() for c in cs if c not in columns.get(t, [])]
    problems += [f"{t}.{c} sounds personal: add it to BLOCKED or REVIEWED" for t, cs in columns.items() for c in cs
                 if SOUNDS_PERSONAL.search(c) and c not in BLOCKED.get(t, {}) and f"{t}.{c}" not in REVIEWED]
    if problems:
        raise RuntimeError("source_policy.py does not match the database:\n  " + "\n  ".join(problems))
    return {t: [c for c in cs if c not in BLOCKED.get(t, {})] for t, cs in columns.items()}
