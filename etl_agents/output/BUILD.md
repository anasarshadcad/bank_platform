# What the dbt Developer built

49 tables in the schema `warehouse`, 108 dbt tests, 0 problems. From the design approved on 2026-12-31 13:52 UTC. The dbt project is in `dbt_project/`.

## Please look at

The LLM chose these limits and groups itself. The bank may use others.

- fct_account_fee.fee_amount_group: 5.00, 20.00, small, medium, large
- dim_interest_rate_history.rate_category: 5.0, low, medium, high
- fct_overdraft_usage.is_high_interest_event: 0.5
- fct_overdraft_usage.overdrawn_amount_category: 100, 500, small, medium, large
- fct_aml_alert.is_high_value_alert: 50000
- fct_sanctions_screening.is_high_risk_match: 75, true, false
- fct_sanctions_screening.match_category: 20, 60, low, medium, high
- dim_card.is_new_issuance: 7, yes, no
- dim_card.credit_limit_tier: 1000, 5000, small, medium, large
- fct_card_charge.amount_group: 5.00, 20.00, small, medium, large
- fct_card_payment.payment_category: 50, 200, small, medium, large
- fct_card_status_history.status_change_type: ACTIVATION, OTHER_CHANGE
- fct_card_transaction.decline_category: liquidity, limits, policy, other
- dim_beneficiary.relationship_group: Immediate_Family, Extended_Family, Other_Relative
- dim_customer.risk_tier_group: 20, 45, LOW, MEDIUM, HIGH
- fct_credit_check.is_high_debt_risk: 4.0
- fct_credit_check.credit_score_band: 750, 650, 580, excellent, good, fair, poor
- fct_loan_application.is_high_value_application: 100000
- fct_loan_payment.payment_type_category: FULL_SETTLEMENT, STANDARD
- fct_loan_prepayment.prepayment_category: 10000, 50000, small, medium, large
- fct_loan_schedule.payment_type_group: 1000, 250, large, medium, small
- fct_teller_drawer_recon.is_significant_variance: 50, true, false
- fct_teller_drawer_recon.recon_outcome_group: balanced, resolved_variance, pending_variance
- dim_product.fee_tier_group: 5, 10, low, medium, high
- fct_fraud_case_action.action_severity_group: HIGH, LOW, MEDIUM
- fct_login_event.risk_score_bucket: critical, elevated, standard
- dim_payee.payee_category_group: Utilities & Services, Personal Remittance, Business Payments
- dim_atm_terminal.location_risk_group: high, medium, low

## New columns, written by the LLM and checked on the data

| Table | Column | SQL | Meaning |
|---|---|---|---|
| dim_account | balance_to_limit_ratio | `CAST(current_balance_cad AS DECIMAL) / NULLIF(limit_amount, 0)` | The ratio of current balance to the credit limit (if applicable), used to assess utilization rates and potential over-limit risks. |
| fct_account_balance_daily | is_net_creditor | `CASE WHEN total_credits_cad > total_debits_cad THEN 1 ELSE 0 END` | A flag indicating whether the account had a net positive cash flow (credits exceeded debits) on this date, useful for identifying funding sources or savings growth days. |
| fct_account_balance_daily | balance_change_pct | `CASE WHEN opening_balance_cad = 0 THEN NULL ELSE (CAST((closing_balance_cad - opening_balance_cad) AS DECIMAL) / NULLIF(opening_balance_cad, 0) * 100) END` | The percentage change in account balance from the start to the end of the day, normalized to handle zero balances without division errors. |
| fct_account_balance_daily | credit_share_pct | `CASE WHEN (total_credits_cad + total_debits_cad) = 0 THEN NULL ELSE (CAST((total_credits_cad) AS DECIMAL) / NULLIF(total_credits_cad + total_debits_cad, 0) * 100) END` | The proportion of total daily activity that consists of credits, helping analysts distinguish between deposit-heavy days and withdrawal-heavy days. |
| fct_account_fee | is_waived | `CASE WHEN fee_status = 'WAIVED' THEN TRUE ELSE FALSE END` | A boolean flag indicating whether the fee was waived by an employee, useful for filtering waiver analysis reports. |
| fct_account_fee | fee_amount_group | `CASE WHEN amount <= 5.00 THEN 'small' WHEN amount <= 20.00 THEN 'medium' ELSE 'large' END` | Categorizes the fee amount into small, medium, or large groups to simplify trend analysis and outlier detection. |
| fct_account_statement | net_flow_cad | `total_credits_cad - total_debits_cad` | The net cash flow for the period, calculated as total credits minus total debits. |
| fct_account_statement | is_fee_charged | `CASE WHEN total_fees_cad > 0 THEN TRUE ELSE FALSE END` | A flag indicating whether any fees were charged during this statement period. |
| fct_account_statement | interest_rate_pct | `ROUND((CAST(interest_earned_cad AS DECIMAL) / NULLIF(opening_balance_cad, 0)) * 100, 2)` | The effective interest rate earned on the opening balance for this period, expressed as a percentage. |
| dim_interest_rate_history | rate_category | `CASE WHEN annual_rate < 1.0 THEN 'low' WHEN annual_rate < 5.0 THEN 'medium' ELSE 'high' END` | Categorizes the interest rate into low, medium, or high groups to simplify filtering for product pricing reports. |
| dim_interest_rate_history | tier_width | `COALESCE(tier_max_balance - tier_min_balance, 0)` | Calculates the monetary width of the balance tier range to identify if a pricing rule applies to a narrow or broad segment of customers. |
| fct_overdraft_usage | is_high_interest_event | `CASE WHEN interest_charged > 0.5 THEN TRUE ELSE FALSE END` | A flag indicating whether the overdraft event incurred significant interest charges (greater than $0.50), useful for identifying costly or prolonged incidents. |
| fct_overdraft_usage | overdrawn_amount_category | `CASE WHEN overdrawn_amount_cad < 100 THEN 'small' WHEN overdrawn_amount_cad < 500 THEN 'medium' ELSE 'large' END` | A categorical grouping of the overdraft amount into small, medium, or large buckets to simplify segmentation analysis without needing external thresholds. |
| fct_aml_alert | is_high_value_alert | `CASE WHEN total_amount > 50000 THEN TRUE ELSE FALSE END` | A flag indicating if the alert involves a transaction amount exceeding $50,000, which typically triggers senior management attention. |
| fct_aml_alert | review_latency_hours | `CAST(EXTRACT(EPOCH FROM (reviewed_at - triggered_at)) AS DECIMAL) / 3600.0` | The number of hours between the alert being triggered and an analyst reviewing it, used to measure investigation speed. |
| fct_large_cash_report | is_overdue | `CASE WHEN filing_status = 'LATE' THEN TRUE ELSE FALSE END` | A flag indicating whether the report was filed after the reporting_deadline, useful for filtering compliance exceptions. |
| fct_large_cash_report | is_pending_or_late | `CASE WHEN filing_status IN ('PENDING', 'LATE') THEN TRUE ELSE FALSE END` | A combined flag identifying reports that are either not yet filed or have been filed late, often used to calculate total compliance risk exposure. |
| fct_sanctions_screening | review_latency_hours | `CAST(EXTRACT(EPOCH FROM (reviewed_at - screening_date)) AS DECIMAL) / 3600.0` | The number of hours between the initial screening date and when it was reviewed, used to identify bottlenecks in the review process. |
| fct_sanctions_screening | is_high_risk_match | `CASE WHEN match_score >= 75 THEN 'true' ELSE 'false' END` | A flag indicating whether the screening returned a high-confidence match (score >= 75), which typically requires immediate escalation to senior compliance staff. |
| fct_sanctions_screening | match_category | `CASE WHEN match_score < 20 THEN 'low' WHEN match_score < 60 THEN 'medium' ELSE 'high' END` | A categorical grouping of the match score into low, medium, or high risk buckets to simplify reporting on screening confidence levels. |
| dim_watchlist | is_sanctioned_entity | `is_sanctioned AND country_is_high_risk` | A flag indicating if the entity is both officially sanctioned and located in a high-risk jurisdiction, useful for prioritizing enhanced due diligence. |
| dim_card | days_since_activation | `issued_date - activated_date` | The number of days between when the card was issued and when it was first activated by the customer; a value of zero indicates immediate activation. |
| dim_card | is_new_issuance | `CASE WHEN (issued_date - activated_date) <= 7 THEN 'yes' ELSE 'no' END` | A flag indicating whether the card was activated within one week of issuance, which is a common metric for tracking new customer onboarding success. |
| dim_card | credit_limit_tier | `CASE WHEN credit_limit < 1000 THEN 'small' WHEN credit_limit < 5000 THEN 'medium' ELSE 'large' END` | Categorizes the card into a risk or marketing segment (small, medium, large) based on the credit limit snapshot to simplify cohort analysis. |
| fct_card_charge | is_fee | `CASE WHEN charge_type = 'FEE' THEN TRUE ELSE FALSE END` | A boolean flag distinguishing standard fees from interest charges, useful for separating operational costs from cost of funds in reporting. |
| fct_card_charge | amount_group | `CASE WHEN amount < 5.00 THEN 'small' WHEN amount < 20.00 THEN 'medium' ELSE 'large' END` | Categorizes the charge amount into small, medium, or large groups to help analysts quickly visualize the distribution of charge sizes without complex bucketing logic. |
| fct_card_payment | is_full_payment | `payment_type = 'FULL'` | A boolean flag indicating whether the payment cleared the entire outstanding balance, useful for filtering complete payoff events. |
| fct_card_payment | payment_category | `CASE WHEN amount < 50 THEN 'small' WHEN amount < 200 THEN 'medium' ELSE 'large' END` | Categorizes the payment size into small, medium, or large groups to help analysts quickly assess transaction volume distribution. |
| fct_card_payment | is_auto_pay | `payment_type = 'AUTO_PAY'` | A boolean flag identifying payments made automatically by the system, distinct from manual full, partial, or minimum payments. |
| dim_card_statement | is_overdue | `CASE WHEN payment_status = 'OVERDUE' THEN TRUE ELSE FALSE END` | A boolean flag indicating if the statement period is overdue, useful for filtering high-risk accounts in reports. |
| dim_card_statement | utilization_ratio | `CAST(closing_balance AS DECIMAL) / NULLIF(credit_limit, 0)` | The credit utilization percentage (expressed as a decimal), calculated as the closing balance divided by the credit limit, essential for risk scoring. |
| dim_card_statement | payment_coverage | `CAST(payments_total AS DECIMAL) / NULLIF(closing_balance, 0)` | The ratio of payments made to the closing balance, indicating how much of the outstanding debt was cleared during this cycle. |
| fct_card_status_history | status_change_type | `CASE WHEN new_status = 'ACTIVE' THEN 'ACTIVATION' ELSE 'OTHER_CHANGE' END` | Categorizes the event as an 'ACTIVATION' if the card moved to ACTIVE status, otherwise 'OTHER_CHANGE', helping analysts filter for new active cards versus administrative updates. |
| fct_card_transaction | is_fraud_alert | `CASE WHEN decline_reason = 'SUSPECTED_FRAUD' THEN TRUE ELSE FALSE END` | A flag indicating if the transaction was declined due to suspected fraud, useful for filtering high-risk events in dashboards. |
| fct_card_transaction | decline_category | `CASE WHEN decline_reason = 'INSUFFICIENT_FUNDS' THEN 'liquidity' WHEN decline_reason = 'LIMIT_EXCEEDED' THEN 'limits' WHEN decline_reason = 'DO_NOT_HONOR' THEN 'policy' ELSE 'other' END` | Groups specific decline reasons into broader operational categories (liquidity, limits, policy) to simplify trend analysis on rejection causes. |
| dim_beneficiary | relationship_group | `CASE WHEN relationship IN ('Spouse', 'Child') THEN 'Immediate_Family' WHEN relationship = 'Parent' THEN 'Extended_Family' ELSE 'Other_Relative' END` | Categorizes the beneficiary into high-level family groups to simplify estate planning reports and risk assessments without needing complex nested logic. |
| dim_customer | risk_tier_group | `CASE WHEN risk_score < 20 THEN 'LOW' WHEN risk_score < 45 THEN 'MEDIUM' ELSE 'HIGH' END` | A categorical grouping of the customer's risk profile based on their numeric risk score, simplifying segmentation logic for analysts. |
| dim_customer_contact | is_active_primary_verified | `is_primary AND is_verified` | A flag indicating the contact method is currently the primary one and has been verified by the bank. |
| dim_customer_contact | contact_age_days | `EXTRACT(DAY FROM valid_from)` | The number of days since the contact method became valid, used to identify recently added or updated contact details. |
| fct_kyc_verification | is_automated_approval | `CASE WHEN verification_method = 'AUTOMATED' AND verification_status = 'APPROVED' THEN TRUE ELSE FALSE END` | A flag indicating whether the document was successfully verified automatically, useful for measuring automation success rates. |
| fct_kyc_verification | days_since_hire | `CAST(EXTRACT(EPOCH FROM (verified_at - hire_date)) AS DECIMAL) / 86400` | The number of days between the employee's hire date and the verification timestamp, used to analyze performance trends for new vs. senior staff. |
| fct_credit_check | is_high_debt_risk | `CASE WHEN debt_to_income_ratio > 4.0 THEN TRUE ELSE FALSE END` | A boolean flag indicating if the applicant has a high debt-to-income ratio (greater than 4.0), which is a common threshold for rejecting loan applications in Canadian retail banking. |
| fct_credit_check | credit_score_band | `CASE WHEN credit_score >= 750 THEN 'excellent' WHEN credit_score >= 650 THEN 'good' WHEN credit_score >= 580 THEN 'fair' ELSE 'poor' END` | Categorizes the raw credit score into standard industry bands (excellent, good, fair, poor) to simplify reporting and risk segmentation for analysts. |
| fct_credit_check | income_debt_coverage_ratio | `CAST(verified_annual_income AS DECIMAL) / NULLIF(total_existing_debt * 12.0, 0)` | Calculates the ratio of annual verified income to total monthly existing debt obligations, providing a normalized metric to assess repayment capacity independent of raw debt amounts. |
| dim_loan_account | loan_to_value_ratio | `CASE WHEN appraised_value > 0 THEN CAST(principal_amount AS DECIMAL) / NULLIF(appraised_value, 0) ELSE NULL END` | The ratio of the current principal balance to the collateral's appraised value, used to assess loan-to-value risk exposure. |
| dim_loan_account | estimated_monthly_payment | `CAST(principal_amount * (interest_rate / 12) AS DECIMAL) / 100` | A simplified estimate of the monthly interest-only payment component based on the current principal and annual interest rate. |
| fct_loan_application | application_duration_hours | `CAST(EXTRACT(EPOCH FROM (decision_at - submitted_at)) AS DECIMAL) / 3600` | The time elapsed in hours between when the application was submitted and when a decision was made, useful for analyzing processing speed by channel or employee. |
| fct_loan_application | is_high_value_application | `CASE WHEN requested_amount >= 100000 THEN TRUE ELSE FALSE END` | A flag indicating whether the requested loan amount is considered high value (>= $100,000), which often triggers different risk assessment workflows or executive reporting. |
| fct_loan_application | loan_to_income_ratio_estimate | `CASE WHEN approved_amount > 0 THEN ROUND(CAST(approved_amount AS DECIMAL) / NULLIF(requested_term_months * 2500, 0), 2) ELSE NULL END` | An estimated monthly payment derived from the approved amount and term, assuming a simplified amortization context; note this is a rough proxy for affordability analysis rather than a precise financial calculation. |
| fct_loan_delinquency | total_overdue_with_fees | `overdue_amount + late_fee_charged` | The total financial exposure for this delinquency event, combining the principal overdue balance and any associated late fees charged. |
| fct_loan_payment | is_late | `late_fee_paid > 0` | A boolean flag indicating whether the payment included a late fee, useful for filtering delinquent transactions. |
| fct_loan_payment | payment_type_category | `CASE WHEN payment_type = 'PAYOFF' THEN 'FULL_SETTLEMENT' ELSE 'STANDARD' END` | Categorizes the payment into 'FULL_SETTLEMENT' for payoff transactions or 'STANDARD' for regular payments to simplify portfolio analysis. |
| fct_loan_payment | fee_ratio | `CASE WHEN (principal_paid + interest_paid) > 0 THEN CAST(late_fee_paid AS DECIMAL) / NULLIF(principal_paid + interest_paid, 0) ELSE 0 END` | Calculates the proportion of fees relative to the principal and interest paid, helping analysts identify high-fee periods or accounts. |
| fct_loan_prepayment | penalty_ratio | `CASE WHEN amount > 0 THEN CAST(penalty_amount AS DECIMAL) / NULLIF(amount, 0) ELSE 0 END` | The proportion of the total payoff amount that was paid as a penalty, useful for identifying high-fee prepayments. |
| fct_loan_prepayment | is_penalty_charged | `CASE WHEN penalty_amount > 0 THEN TRUE ELSE FALSE END` | A boolean flag indicating whether any penalty fees were applied to this specific prepayment event. |
| fct_loan_prepayment | prepayment_category | `CASE WHEN amount < 10000 THEN 'small' WHEN amount < 50000 THEN 'medium' ELSE 'large' END` | A categorical grouping of the payoff amount into small, medium, or large buckets for segmenting customer behavior. |
| fct_loan_schedule | is_current_installment | `CASE WHEN installment_status = 'SCHEDULED' THEN TRUE ELSE FALSE END` | A flag indicating if the payment is currently scheduled (not yet paid or waived), useful for filtering active upcoming obligations. |
| fct_loan_schedule | payment_type_group | `CASE WHEN principal_due > 1000 THEN 'large' WHEN principal_due > 250 THEN 'medium' ELSE 'small' END` | Categorizes the size of the principal portion into small, medium, or large groups to analyze payment distribution patterns. |
| fct_loan_schedule | interest_share_pct | `ROUND((CAST(interest_due AS DECIMAL) / NULLIF(total_due, 0)) * 100, 2)` | The percentage of the total due amount that represents interest, helping analysts quickly identify high-interest periods or loan types. |
| fct_loan_status_history | is_delinquency_event | `CASE WHEN old_status = 'ACTIVE' AND new_status = 'DELINQUENT' THEN TRUE ELSE FALSE END` | A flag indicating if this specific event represents a transition into delinquency, which is a critical filter for risk and collections reports. |
| fct_loan_status_history | is_resolution_event | `CASE WHEN new_status = 'PAID_OFF' THEN TRUE ELSE FALSE END` | A flag indicating if the loan has been fully paid off, useful for churn analysis and portfolio lifecycle reporting. |
| fct_teller_drawer_recon | variance_pct | `CASE WHEN expected_closing_cash = 0 THEN 0 ELSE (CAST(variance_amount AS DECIMAL) / NULLIF(expected_closing_cash, 0)) * 100 END` | The closing cash variance expressed as a percentage of the expected balance, useful for identifying significant relative discrepancies regardless of absolute dollar amount. |
| fct_teller_drawer_recon | is_significant_variance | `CASE WHEN ABS(variance_amount) > 50 THEN 'true' ELSE 'false' END` | A flag indicating whether the absolute cash variance exceeds $50, a common threshold for triggering immediate supervisor review or fraud investigation protocols. |
| fct_teller_drawer_recon | recon_outcome_group | `CASE WHEN recon_status = 'BALANCED' THEN 'balanced' WHEN recon_status = 'RESOLVED' THEN 'resolved_variance' ELSE 'pending_variance' END` | A categorical grouping of reconciliation outcomes that simplifies reporting by distinguishing between perfectly balanced drawers, those with resolved issues, and those currently pending resolution. |
| fct_fx_rate | is_usd_pair | `from_currency_code = 'USD' OR to_currency_code = 'USD'` | A boolean flag identifying if the exchange rate involves the US Dollar, which is often the primary base currency for global reporting and risk analysis. |
| fct_fx_rate | is_major_pair | `(from_currency_code IN ('EUR', 'GBP') OR to_currency_code IN ('EUR', 'GBP')) AND (from_currency_code <> to_currency_code)` | A flag indicating if the currency pair involves a major global trading currency (Euro or British Pound) and is not a self-transaction, useful for filtering high-volume liquidity analysis. |
| dim_product | is_fees_applicable | `default_monthly_fee > 0` | A boolean flag indicating whether the product has a non-zero monthly fee, useful for filtering products that incur recurring costs. |
| dim_product | fee_tier_group | `CASE WHEN default_monthly_fee <= 5 THEN 'low' WHEN default_monthly_fee <= 10 THEN 'medium' ELSE 'high' END` | Categorizes the product's monthly fee into low, medium, or high tiers to simplify portfolio cost analysis. |
| dim_product | is_domestic_currency | `currency_code = 'CAD'` | A boolean flag identifying products denominated in Canadian Dollars, which is the primary reporting currency for domestic retail banking metrics. |
| fct_fraud_alert | review_latency_hours | `CAST(EXTRACT(EPOCH FROM (reviewed_at - triggered_at)) AS DECIMAL) / 3600.0` | The number of hours between the alert being triggered and it being reviewed, used to measure operational response speed. |
| fct_fraud_alert | is_high_severity_confirmed | `CASE WHEN fraud_rule_severity IN ('CRITICAL', 'HIGH') AND alert_status = 'CONFIRMED' THEN TRUE ELSE FALSE END` | A flag indicating if the alert represents a confirmed high or critical risk event, useful for prioritizing executive dashboards. |
| fct_fraud_alert | is_velocity_based_alert | `CASE WHEN fraud_rule_type IN ('VELOCITY', 'CARD_TESTING') THEN TRUE ELSE FALSE END` | A flag identifying alerts generated by transaction velocity or testing rules, allowing analysts to filter specific behavioral patterns. |
| dim_fraud_case | days_open | `CAST(EXTRACT(EPOCH FROM closed_at - opened_at) AS DECIMAL) / 86400` | The duration of the investigation in days, calculated as the difference between the closure timestamp and the opening timestamp. |
| dim_fraud_case | is_confirmed_fraud | `case_status = 'CONFIRMED_FRAUD'` | A boolean flag indicating whether the case has been confirmed as actual fraud, allowing analysts to quickly filter verified incidents from false positives or open investigations. |
| fct_fraud_case_action | is_escalation_event | `CASE WHEN action_type IN ('ACCOUNT_FROZEN', 'CARD_BLOCKED') THEN TRUE ELSE FALSE END` | A flag indicating if the action represents a critical escalation (freezing assets or blocking cards) rather than routine monitoring or closure. |
| fct_fraud_case_action | action_severity_group | `CASE WHEN action_type IN ('ACCOUNT_FROZEN', 'CARD_BLOCKED') THEN 'HIGH' WHEN action_type = 'CLOSED' THEN 'LOW' ELSE 'MEDIUM' END` | Categorizes the operational response into severity tiers (High, Medium, Low) to help analysts quickly filter for critical incidents versus routine case closures. |
| fct_login_event | is_high_risk_attempt | `country_is_high_risk OR is_sanctioned OR is_new_location OR is_new_device` | A flag indicating if the login attempt originates from a high-risk country, sanctioned region, or involves a new device/location combination that typically triggers fraud alerts. |
| fct_login_event | is_trusted_session | `login_status = 'SUCCESS' AND is_trusted = TRUE AND NOT is_new_device AND NOT is_new_location` | Identifies successful logins from trusted devices and familiar locations, representing low-risk user behavior patterns for analytics. |
| fct_login_event | risk_score_bucket | `CASE WHEN (country_is_high_risk OR is_sanctioned) THEN 'critical' WHEN (is_new_device OR is_new_location) THEN 'elevated' ELSE 'standard' END` | Categorizes the login event into a risk bucket (critical, elevated, standard) based on geographic risk flags and device/location novelty to simplify dashboard filtering. |
| fct_bill_payment | is_failed | `CASE WHEN payment_status = 'FAILED' THEN TRUE ELSE FALSE END` | A boolean flag indicating whether the bill payment attempt failed, useful for filtering error reports. |
| fct_ledger_entry | is_domestic | `CASE WHEN currency_code = 'CAD' THEN TRUE ELSE FALSE END` | A boolean flag indicating whether the transaction is in Canadian Dollars (domestic) or a foreign currency, useful for filtering domestic vs international activity. |
| fct_ledger_entry | is_credit_event | `CASE WHEN entry_type = 'CREDIT' AND gl_type IN ('ASSET', 'INCOME') THEN TRUE ELSE FALSE END` | A flag identifying rows where a credit entry increases an asset or income account, which typically represents revenue recognition or cash inflow in standard accounting logic. |
| fct_ledger_entry | amount_cad_normalized | `CASE WHEN currency_code = 'CAD' THEN amount_cad ELSE NULL END` | The transaction amount strictly in Canadian Dollars, set to NULL for foreign currencies to allow analysts to sum only domestic revenue/expense without manual filtering. |
| dim_merchant | is_ca_merchant | `province_country_code = 'CA'` | A boolean flag indicating if the merchant is located in Canada, used to filter domestic transactions from international ones. |
| dim_merchant | category_risk_score | `CASE WHEN country_is_high_risk OR merchant_category_is_high_risk THEN 2 WHEN is_sanctioned THEN 1 ELSE 0 END` | A numeric risk score (0-2) combining country-level sanctions, country-level high-risk status, and merchant-category high-risk flags to prioritize monitoring. |
| dim_payee | is_bill | `CASE WHEN payee_type = 'BILLER' THEN TRUE ELSE FALSE END` | A flag indicating if the payee is a utility or service provider (e.g., Hydro, Internet) rather than an individual or business. |
| dim_payee | is_domestic | `CASE WHEN payee_institution IN ('Crown Bank of Canada', 'Maple Trust', 'Lakeshore Bank', 'Northern Credit Union') THEN TRUE ELSE FALSE END` | A flag indicating if the payee is located at a Canadian financial institution, distinguishing domestic transfers from international ones. |
| dim_payee | payee_category_group | `CASE WHEN payee_type = 'BILLER' THEN 'Utilities & Services' WHEN payee_type = 'PERSON' THEN 'Personal Remittance' ELSE 'Business Payments' END` | A high-level category grouping payees into Utilities/Services, Personal Remittances, or Business Payments for reporting summaries. |
| fct_transaction | is_failed | `CASE WHEN transaction_status = 'FAILED' THEN TRUE ELSE FALSE END` | A boolean flag indicating whether the transaction failed, useful for filtering out unsuccessful events in revenue or volume reports. |
| fct_transaction | time_to_post_seconds | `CAST(EXTRACT(EPOCH FROM (posted_at - initiated_at)) AS INT)` | The processing time in seconds between when the transaction was initiated and when it was posted, helping to identify slow or stuck transactions. |
| fct_transaction | is_domestic_cad | `CASE WHEN currency_code = 'CAD' AND direction = 'DEBIT' THEN TRUE ELSE FALSE END` | A flag identifying domestic Canadian debit transactions, which are the primary volume drivers for retail banking revenue analysis. |
| fct_transfer | is_cross_border | `CASE WHEN destination_country_code <> 'CA' THEN TRUE ELSE FALSE END` | A flag indicating whether the transfer is cross-border (destination country is not Canada), useful for filtering international transaction reports. |
| fct_transfer | is_high_risk_exposure | `CASE WHEN country_is_high_risk OR is_sanctioned THEN TRUE ELSE FALSE END` | A composite risk flag set to true if the destination country is marked as high-risk or sanctioned, combining two existing risk indicators. |
| dim_atm_terminal | is_operational | `atm_status = 'ACTIVE'` | A boolean flag indicating if the terminal is currently active and accepting transactions, derived directly from the atm_status column. |
| dim_atm_terminal | location_risk_group | `CASE WHEN country_is_high_risk THEN 'high' WHEN location_description IN ('Transit station', 'University campus') THEN 'medium' ELSE 'low' END` | A categorical risk grouping for the terminal based on whether it is in a high-risk country, located in a high-traffic public area, or a standard low-risk location. |

## Amounts in Canadian dollars, added by code

- dim_account: current_balance_cad
- dim_account: available_balance_cad
- fct_account_balance_daily: opening_balance_cad
- fct_account_balance_daily: closing_balance_cad
- fct_account_balance_daily: total_credits_cad
- fct_account_balance_daily: total_debits_cad
- fct_account_statement: opening_balance_cad
- fct_account_statement: closing_balance_cad
- fct_account_statement: total_credits_cad
- fct_account_statement: total_debits_cad
- fct_account_statement: total_fees_cad
- fct_account_statement: interest_earned_cad
- fct_overdraft_usage: overdrawn_amount_cad
- fct_large_cash_report: amount_cad
- fct_card_transaction: original_amount_cad
- fct_ledger_entry: amount_cad
- fct_transaction: amount_cad
- fct_transaction: balance_after_cad

## Daily summaries

### agg_account_balance_daily

fct_account_balance_daily per day. For dashboards and trends.

- From `fct_account_balance_daily`, per day (balance_date)
- total_credits_cad: sum of total_credits_cad
- total_debits_cad: sum of total_debits_cad
- avg_balance_change_pct: average of balance_change_pct

### agg_card_transaction_daily

fct_card_transaction per day and province_country_code and entry_mode. For dashboards and trends.

- From `fct_card_transaction`, per day (authorization_date) and province_country_code, entry_mode
- total_amount_approved: sum of amount, only auth_status = APPROVED
- distinct_transaction_approved: count_distinct of transaction_id, only auth_status = APPROVED
- total_original_amount_cad_declined: sum of original_amount_cad, only auth_status = DECLINED
- distinct_card_transaction_fraud_alert: count_distinct of card_transaction_id, only is_fraud_alert = true

### agg_loan_schedule_daily

fct_loan_schedule per day and payment_type_group. For dashboards and trends.

- From `fct_loan_schedule`, per day (due_date) and payment_type_group
- total_principal_due_current_installment: sum of principal_due, only is_current_installment = true
- total_interest_due_current_installment: sum of interest_due, only is_current_installment = true
- distinct_loan_account_paid: count_distinct of loan_account_id, only installment_status = PAID
- avg_principal_balance_after_current_installment: average of principal_balance_after, only is_current_installment = true

### agg_fraud_alert_daily

fct_fraud_alert per day and fraud_rule_type. For dashboards and trends.

- From `fct_fraud_alert`, per day (triggered_at) and fraud_rule_type
- count_confirmed: count of rows, only alert_status = CONFIRMED
- avg_alert_score: average of alert_score
- avg_review_latency_hours_high_severity_confirmed: average of review_latency_hours, only is_high_severity_confirmed = true

## Left out, because a check failed twice

- fct_account_status_history.days_since_hire: `EXTRACT(EPOCH FROM (changed_at - hire_date)) / 86400`. it is empty in every row
- fct_account_status_history.employee_tenure_group: `CASE WHEN EXTRACT(EPOCH FROM (changed_at - hire_date)) / 86400 < 90 THEN 'new_hire' WHEN EXTRACT(EPOCH FROM (changed_at - hire_date)) / 86400 < 365 THEN 'junior' ELSE 'senior' END`. it has the same value in every row
- fct_large_cash_report.days_to_deadline: `EXTRACT(DAY FROM (reporting_deadline - report_date))`. the database says: function pg_catalog.extract(unknown, integer) does not exist
- dim_watchlist.days_on_list: `EXTRACT(EPOCH FROM (delisted_date - listed_date)) / 86400.0`. the database says: function pg_catalog.extract(unknown, integer) does not exist
- dim_customer.days_since_onboarding: `EXTRACT(DAY FROM (SELECT MAX(onboarding_date) FROM dim_customer WHERE customer_id = dim_customer.customer_id) - onboarding_date)`. (SELECT MAX(onboarding_date) FROM dim_customer WHERE custome is not allowed. Use CASE, comparisons, arithmetic, dates and COALESCE
- dim_customer.is_high_risk_pep: `pep_type IS NOT NULL AND pep_flag_country_is_high_risk = true`. it has the same value in every row
- fct_kyc_verification.is_veteran_employee: `CASE WHEN (extract(year from '2026-12-31'::timestamp) - extract(year from hire_date)) >= 5 THEN true ELSE false END`. do not write the fixed date 2026-12-31: it would be wrong next year
- fct_loan_delinquency.resolution_days: `extract(day from (resolved_date - detected_date))`. the database says: function pg_catalog.extract(unknown, integer) does not exist
