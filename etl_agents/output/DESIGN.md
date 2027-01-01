# Warehouse design

**Approved by a person on 2026-12-31 13:52 UTC**

81 source tables: 16 dimensions, 29 facts, 28 folded into other tables, 8 left out. Designed by the Architect agent. Joins are worked out and tested by code: none of them changes the number of rows.

## Please look at

- dim_loan_account takes details from loan.collateral. Today there is at most one row per loan.loan_account, but the schema does not promise it.
- Folded, but not used by any table: card.card_limit_history, cust.customer_segment_history

## How the tables connect

```mermaid
graph LR
  dim_account --> dim_branch
  dim_account --> dim_product
  dim_atm_terminal --> dim_branch
  dim_beneficiary --> dim_account
  dim_beneficiary --> dim_customer
  dim_card --> dim_account
  dim_card --> dim_customer
  dim_card --> dim_product
  dim_card_statement --> dim_card
  dim_customer --> dim_branch
  dim_customer_contact --> dim_customer
  dim_fraud_case --> dim_customer
  dim_interest_rate_history --> dim_product
  dim_kyc_document --> dim_customer
  dim_loan_account --> dim_account
  dim_loan_account --> dim_customer
  dim_loan_account --> dim_product
  dim_payee --> dim_customer
  fct_account_balance_daily --> dim_account
  fct_account_fee --> dim_account
  fct_account_statement --> dim_account
  fct_account_status_history --> dim_account
  fct_aml_alert --> dim_account
  fct_aml_alert --> dim_customer
  fct_bill_payment --> dim_payee
  fct_card_charge --> dim_card_statement
  fct_card_payment --> dim_card_statement
  fct_card_status_history --> dim_card
  fct_card_transaction --> dim_card
  fct_card_transaction --> dim_merchant
  fct_fraud_alert --> dim_customer
  fct_fraud_alert --> dim_fraud_case
  fct_fraud_case_action --> dim_fraud_case
  fct_kyc_verification --> dim_kyc_document
  fct_large_cash_report --> dim_customer
  fct_ledger_entry --> dim_account
  fct_loan_application --> dim_branch
  fct_loan_application --> dim_customer
  fct_loan_application --> dim_product
  fct_loan_delinquency --> dim_loan_account
  fct_loan_payment --> dim_loan_account
  fct_loan_prepayment --> dim_loan_account
  fct_loan_schedule --> dim_loan_account
  fct_loan_status_history --> dim_loan_account
  fct_login_event --> dim_customer
  fct_overdraft_usage --> dim_account
  fct_sanctions_screening --> dim_customer
  fct_sanctions_screening --> dim_watchlist
  fct_teller_drawer_recon --> dim_branch
  fct_transaction --> dim_account
  fct_transaction --> dim_atm_terminal
  fct_transaction --> dim_branch
  fct_transfer --> dim_account
```

## Dimensions

### dim_account

A snapshot of active bank accounts including current balances, currency details, ownership structure, and the assigned relationship manager for reporting on account health and branch performance.

- One row per account (3,804 rows, from `acct.account`)
- Why: Current account state defines the entity for all other facts.
- From `acct.account`: account_id, product_id, branch_id, currency_code, account_status, opened_date, closed_date, current_balance, available_balance, last_transaction_date
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active
- From `acct.account_holder`: customer_id, ownership_percent, account_holder_added_date
- From `acct.overdraft_limit`: limit_amount
- From `ops.employee`: employee_number, job_title, hire_date

### dim_atm_terminal

A master registry of all ATM terminals detailing their physical location, operational status, and geographic context for analyzing network coverage, site performance, and risk exposure.

- One row per unique ATM terminal identified by its internal ID. (114 rows, from `ops.atm_terminal`)
- Why: decided by the reviewer
- From `ops.atm_terminal`: atm_id, terminal_code, branch_id, location_description, install_date, atm_status, is_cash_deposit_enabled
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_country_code, province_code, province_name
- From `ref.country`: iso3_code, country_name, country_is_high_risk

### dim_beneficiary

A dimension table listing designated beneficiaries, their relationship type, and ownership percentages for specific bank accounts to support reporting on estate planning, gift account distributions, and beneficiary status.

- One row per unique beneficiary record linked to a specific customer and optionally an account. (290 rows, from `cust.beneficiary`)
- Why: Beneficiaries are static attributes defining account ownership structure.
- From `cust.beneficiary`: beneficiary_id, customer_id, account_id, relationship, share_percent, is_active
- From `acct.account`: product_id, branch_id
- From `cust.customer`: home_branch_id

### dim_branch

A master dimension table containing the current operational status, geographic location details, and hierarchical region information for every active bank branch to support filtering by location, grouping by region/status, and aggregating metrics by city or province.

- One row per active bank branch. (58 rows, from `ops.branch`)
- Why: Branches are key entities analysts group transactions and accounts by.
- From `ops.branch`: branch_id, branch_code, branch_name, open_date, branch_status
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_country_code, province_code, province_name
- From `ref.country`: province_country_name
- From `ops.region`: region_code, region_name, region_country_code, region_level

### dim_card

A static dimension table containing current physical payment card attributes, lifecycle dates, and associated customer/product identifiers for reporting on card issuance volumes, active card counts by type/network, and credit limit snapshots.

- One row per active or recently issued physical payment card identified by a unique card_id. (2,140 rows, from `card.card`)
- Why: Stores current static card attributes used to filter and group facts.
- From `card.card`: card_id, card_last4, account_id, customer_id, product_id, card_type, card_network, card_status, issued_date, activated_date, expiry_date, credit_limit, replaced_card_id
- From `acct.account`: branch_id
- From `cust.customer`: home_branch_id

### dim_card_statement

A monthly snapshot of credit card billing cycles containing balance metrics, transaction totals, and payment statuses for financial reporting and trend analysis.

- One row per credit card statement period. (1,637 rows, from `card.card_statement`)
- Why: Snapshot of billing cycle details used to group and filter facts.
- From `card.card_statement`: statement_id, card_id, period_end, statement_date, previous_balance, purchases_total, payments_total, fees_total, interest_total, closing_balance, minimum_due, credit_limit, payment_status
- From `card.card`: account_id, customer_id, product_id

### dim_customer

A current master record for every bank customer containing their type, status, segment, risk rating, and key demographic/business attributes used for segmentation analysis, compliance filtering, and branch performance reporting.

- One row per unique customer identified by customer_id. (1,608 rows, from `cust.customer`)
- Why: Customers are the primary entity for all banking transactions and profiles.
- From `cust.customer`: customer_id, customer_number, customer_type, home_branch_id, customer_status, onboarding_date
- From `ref.channel`: channel_code, channel_name
- From `ref.customer_segment`: segment_code, segment_name
- From `aml.pep_flag`: pep_type, pep_flag_country_code, flagged_date
- From `ref.country`: pep_flag_country_iso3_code, pep_flag_country_name, pep_flag_country_is_high_risk, customer_individual_country_iso3_code, customer_individual_country_name
- From `ref.city`: city_name, postal_prefix, longitude
- From `ref.province`: province_country_code, province_name
- From `cust.customer_business`: incorporation_country_code, business_type, industry_code, annual_revenue_band
- From `cust.customer_individual`: citizenship_country_code, occupation, employment_status, annual_income_band, is_student
- From `cust.customer_risk_rating`: risk_rating, risk_score, customer_risk_rating_valid_from
- From `ops.rm_assignment`: rm_assignment_assigned_from, rm_assignment_assigned_to
- From `ops.employee`: rm_assignment_employee_number, rm_assignment_employee_job_title

### dim_customer_contact

Stores the current, verified contact methods (email, mobile, phone) for each customer along with their primary designation and associated home branch.

- One row per active contact method for a specific customer. (3,613 rows, from `cust.customer_contact`)
- Why: Contact methods are distinct attributes analysts filter by for communication preferences.
- From `cust.customer_contact`: contact_id, customer_id, contact_type, is_primary, is_verified, valid_from
- From `cust.customer`: home_branch_id

### dim_fraud_case

A dimensional table summarizing the current state and financial impact of every fraud investigation, enabling analysts to filter by status, priority, or date ranges, and to aggregate total losses by analyst, branch, or case type.

- One row per unique fraud investigation identified by a fraud_case_id. (201 rows, from `risk.fraud_case`)
- Why: Represents the current state of fraud investigations for filtering facts.
- From `risk.fraud_case`: fraud_case_id, case_number, customer_id, case_status, priority, opened_at, closed_at, total_fraud_amount
- From `ops.employee`: employee_number, branch_id, job_title
- From `cust.customer`: home_branch_id

### dim_interest_rate_history

A dimension table defining the historical pricing rules for banking products, where each row represents a specific interest rate policy (by product, rate type, and balance tier) active during a defined time period.

- One row per unique combination of a product, rate type, and minimum balance tier defining a specific pricing rule valid during a time period. (48 rows, from `acct.interest_rate_history`)
- Why: Historical pricing rules define the context for calculating interest facts.
- From `acct.interest_rate_history`: rate_id, product_id, rate_type, annual_rate, tier_min_balance, tier_max_balance, valid_from, valid_to, is_current

### dim_kyc_document

A dimensional table storing the validity periods, submission metadata, and risk classification attributes for every unique Know Your Customer (KYC) document uploaded by customers to support compliance reporting and dashboard analysis.

- One row per unique KYC document associated with a specific customer. (3,216 rows, from `cust.kyc_document`)
- Why: KYC documents are distinct entities analysts filter by for compliance reporting.
- From `cust.kyc_document`: kyc_document_id, customer_id, issuing_country_code, issue_date, expiry_date, submitted_at
- From `cust.customer`: home_branch_id
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned
- From `ref.kyc_document_type`: kyc_document_type_code, kyc_document_type_name, document_purpose, kyc_document_type_applies_to, has_expiry, kyc_document_type_is_active

### dim_loan_account

A snapshot of every active and closed loan account showing current principal, interest terms, collateral details, and geographic location for reporting on portfolio performance, risk exposure, and branch productivity.

- One row per unique loan account identified by loan_account_id. (335 rows, from `loan.loan_account`)
- Why: Loan accounts are the primary entities that other facts describe and filter by.
- From `loan.loan_account`: loan_account_id, loan_number, application_id, customer_id, product_id, account_id, principal_amount, interest_rate, rate_type, term_months, payment_frequency, disbursement_date, first_payment_date, maturity_date, outstanding_principal, loan_status
- From `acct.account`: branch_id
- From `cust.customer`: home_branch_id
- From `loan.collateral`: collateral_type, appraised_value, appraisal_date, lien_registered
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_country_code, province_code, province_name
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned

### dim_merchant

A master reference table containing unique merchant entities with their identifiers, names, risk classifications, and geographic locations for aggregating transaction volumes by category, region, or risk status.

- One row per unique merchant entity as of its last update. (490 rows, from `txn.merchant`)
- Why: Merchants are entities analysts group by to filter transaction details.
- From `txn.merchant`: merchant_id, merchant_name, mcc_code
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_country_code, province_code, province_name
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned
- From `ref.merchant_category`: mcc_description, category_group, merchant_category_is_high_risk

### dim_payee

A master reference table defining the classification, active status, and linked financial institution for every unique payment recipient associated with bank customers.

- One row per unique payee identified by a payee_id. (3,336 rows, from `txn.payee`)
- Why: Payees are entities analysts group by to filter payment details.
- From `txn.payee`: payee_id, customer_id, payee_type, payee_institution, is_active
- From `cust.customer`: home_branch_id

### dim_product

A master catalog defining every unique financial product offered by the bank, including its name, category, type, supported currency details, and standard pricing parameters for reporting on product portfolios.

- One row per unique financial product definition. (14 rows, from `ref.product`)
- Why: Products define the entity being measured and grouped across many fact tables.
- From `ref.product`: product_id, product_code, product_name, product_category, product_type, currency_code, default_monthly_fee, is_active
- From `ref.currency`: currency_name, currency_symbol

### dim_watchlist

A dimension table containing current active status and metadata for persons or organizations listed on specific Anti-Money Laundering watchlists, enabling analysts to filter by list type, entity details, listing dates, and high-risk country attributes.

- One row per unique entity entry on a specific watchlist. (200 rows, from `aml.watchlist`)
- Why: Active watchlist entities are a core dimension for filtering screening results.
- From `aml.watchlist`: watchlist_id, list_name, list_source_id, entity_type, country_code, listed_date, delisted_date, is_active
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned

## Facts

### fct_account_balance_daily

A daily snapshot of account financial activity and balances, optimized for analysts to calculate revenue trends, monitor liquidity by product or branch, and analyze transaction volume patterns.

- One row per account per balance date. (370,982 rows, from `acct.account_balance_daily`)
- Why: Daily snapshots are measured over time and summed by analysts.
- From `acct.account_balance_daily`: account_id, balance_date, opening_balance, closing_balance, total_credits, total_debits, txn_count
- From `acct.account`: product_id, branch_id

### fct_account_fee

A fact table recording every fee assessment event per account, capturing the charged or waived amount, currency, fee type/category/status, and the responsible employee for waiver analysis.

- One row per individual fee assessment event associated with a specific account. (4,680 rows, from `acct.account_fee`)
- Why: Fee events are discrete transactions counted and aggregated.
- From `acct.account_fee`: account_fee_id, account_id, fee_date, amount, currency_code, fee_status, transaction_id, transaction_date
- From `acct.account`: product_id, branch_id
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active
- From `ref.fee_type`: fee_code, fee_name, fee_category, calculation_method, default_amount
- From `txn.transaction`: atm_id
- From `ops.employee`: employee_number, job_title, hire_date

### fct_account_statement

A fact table summarizing periodic financial activity and balance snapshots for bank accounts, optimized for analysts to filter by time, account type, or location, and to aggregate totals such as fees, interest, credits, and debits.

- One row per statement period for a specific account. (9,392 rows, from `acct.account_statement`)
- Why: Statement periods are time-bounded measurements of account activity.
- From `acct.account_statement`: statement_id, account_id, period_start, period_end, opening_balance, closing_balance, total_credits, total_debits, total_fees, interest_earned, delivery_method
- From `acct.account`: product_id, branch_id

### fct_account_status_history

Tracks the chronological history of account status changes to analyze trends in account activation, identify which employees handle specific status updates, and measure response times by branch or role.

- One row per account status change event. (3,804 rows, from `acct.account_status_history`)
- Why: Status changes are discrete events tracked over the account lifecycle.
- From `acct.account_status_history`: history_id, account_id, new_status, changed_at
- From `acct.account`: product_id, branch_id
- From `ops.employee`: employee_number, job_title, role_type, hire_date, termination_date, employee_is_active

### fct_aml_alert

A fact table summarizing Anti-Money Laundering (AML) alert instances by rule, customer, and account to track suspicious activity volumes, financial exposure, investigation statuses, and the roles of analysts who reviewed or approved each alert.

- One row per unique AML alert instance identified by a rule for a specific customer/account/transaction combination within a defined time window. (271 rows, from `aml.aml_alert`)
- Why: Records discrete AML alert events for counting and trend analysis.
- From `aml.aml_alert`: aml_alert_id, customer_id, account_id, transaction_id, transaction_date, alert_period_start, alert_period_end, total_amount, txn_count, alert_status, triggered_at, reviewed_at
- From `acct.account`: product_id, branch_id
- From `aml.aml_rule`: aml_rule_code, aml_rule_name, aml_rule_type, aml_rule_description, aml_rule_severity, threshold_amount, lookback_days, aml_rule_threshold_params, aml_rule_is_active, aml_rule_effective_from, aml_rule_effective_to
- From `ops.employee`: employee_number, job_title, role_type, hire_date, termination_date, employee_is_active, approved_by_employee_number, approved_by_employee_job_title, approved_by_employee_role_type, approved_by_employee_hire_date, approved_by_employee_termination_date, approved_by_employee_is_active, prepared_by_employee_number, prepared_by_employee_job_title, prepared_by_employee_role_type, prepared_by_employee_hire_date, prepared_by_employee_termination_date, prepared_by_employee_is_active
- From `cust.customer`: home_branch_id
- From `txn.transaction`: atm_id
- From `aml.suspicious_txn_report`: suspicious_txn_report_total_amount, str_status, suspicious_txn_report_filed_at, suspicious_txn_report_fintrac_reference

### fct_bill_payment

A fact table summarizing the execution outcome and financial details of individual bill payment attempts, enabling analysts to filter by status, date, and customer, while grouping or summing amounts by payee, account, branch, or ATM.

- One row per specific bill payment attempt identified by a unique payment ID. (2,250 rows, from `txn.bill_payment`)
- Why: Records individual payment events analysts will sum and monitor over time.
- From `txn.bill_payment`: bill_payment_id, transaction_id, transaction_date, payee_id, scheduled_date, confirmation_number, payment_status
- From `txn.payee`: customer_id
- From `txn.transaction`: account_id, atm_id, branch_id

### fct_card_charge

A fact table recording every individual fee and interest charge applied to credit card statements, enabling analysts to sum amounts by date, filter by charge type or category, and analyze trends across currencies and customer cards.

- One row per unique charge transaction identified by a charge_id. (864 rows, from `card.card_charge`)
- Why: Records individual financial charges applied to statements for analysis.
- From `card.card_charge`: charge_id, card_statement_id, charge_type, amount, charge_date
- From `card.card_statement`: card_id
- From `ref.fee_type`: fee_code, fee_name, fee_category, calculation_method, default_amount, fee_type_currency_code
- From `ref.currency`: currency_name, currency_symbol

### fct_card_payment

Records the specific payment events applied to credit card transactions, capturing the payment amount, date, type (full/partial/minimum/auto), and associated account or ATM location for financial reporting.

- One row per unique combination of a specific transaction and its corresponding payment event. (1,481 rows, from `card.card_payment`)
- Why: Records specific payment events made against individual credit card transactions.
- From `card.card_payment`: card_payment_id, card_statement_id, transaction_id, transaction_date, amount, payment_date, payment_type
- From `card.card_statement`: card_id
- From `txn.transaction`: account_id, atm_id, branch_id

### fct_card_status_history

Tracks the chronological history of credit card status transitions, linking each change event to the specific customer, account, and the employee who processed the action.

- One row per recorded status change event for a specific card. (4,124 rows, from `card.card_status_history`)
- Why: Records chronological status change events for individual cards over time.
- From `card.card_status_history`: history_id, card_id, old_status, new_status, changed_at
- From `card.card`: account_id, customer_id, product_id
- From `ops.employee`: employee_number, job_title, role_type, hire_date, termination_date, employee_is_active

### fct_card_transaction

A fact table recording real-time card authorization events with transaction amounts, approval status, decline reasons, and geographic location details to support dashboards on revenue, fraud detection, and regional transaction volume.

- One row per unique card transaction authorization event identified by a composite key of transaction ID and date (or card transaction ID). (23,520 rows, from `card.card_transaction`)
- Why: Records real-time authorization events for debit and credit card transactions.
- From `card.card_transaction`: card_transaction_id, authorization_date, card_id, merchant_id, transaction_id, transaction_date, amount, currency_code, original_amount, original_currency_code, entry_mode, is_international, is_online, auth_status, decline_reason, authorized_at, settled_at
- From `card.card`: account_id, customer_id, product_id
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active, original_currency_name, original_currency_symbol, original_currency_decimal_places, original_currency_is_active
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_country_code, province_code, province_name
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned
- From `txn.transaction`: atm_id, branch_id

### fct_credit_check

A fact table summarizing credit bureau evaluation outcomes for each loan application, enabling analysts to filter by date and location, group by risk grade or bureau source, and aggregate financial metrics like income, debt, and scores.

- One row per unique credit check event associated with a specific loan application. (502 rows, from `loan.credit_check`)
- Why: Credit checks are discrete events with metrics analysts must sum and analyze over time.
- From `loan.credit_check`: credit_check_id, application_id, bureau_name, credit_score, debt_to_income_ratio, total_existing_debt, verified_annual_income, risk_grade, checked_at
- From `loan.loan_application`: customer_id, product_id, branch_id

### fct_fraud_alert

A fact table summarizing real-time fraud detection events by tracking alert scores, investigation statuses, triggered rules, and associated customer/transaction contexts for executive dashboards and operational reporting.

- One row per unique fraud alert event identified by the system. (271 rows, from `risk.fraud_alert`)
- Why: Records unique fraud alert events for counting and trend analysis.
- From `risk.fraud_alert`: fraud_alert_id, fraud_case_id, customer_id, transaction_id, transaction_date, card_transaction_id, authorization_date, login_event_id, login_event_at, alert_score, alert_status, triggered_at, reviewed_at
- From `card.card_transaction`: card_id, merchant_id
- From `cust.customer`: home_branch_id
- From `risk.fraud_rule`: fraud_rule_code, fraud_rule_name, fraud_rule_type, fraud_rule_description, fraud_rule_severity, fraud_rule_threshold_params, fraud_rule_is_active, fraud_rule_effective_from, fraud_rule_effective_to
- From `txn.transaction`: account_id, atm_id, branch_id

### fct_fraud_case_action

One row per operational response taken by a specific employee on a specific fraud case, enabling analysts to track action volumes, timelines, and staff performance across different roles and branches.

- One row per unique action taken on a specific fraud case by a specific employee at a specific moment in time. (661 rows, from `risk.fraud_case_action`)
- Why: Records unique operational actions taken on cases as measurable events.
- From `risk.fraud_case_action`: action_id, fraud_case_id, action_type, action_at
- From `ops.employee`: employee_number, branch_id, job_title, role_type
- From `risk.fraud_case`: customer_id

### fct_fx_rate

Stores historical and current simulated foreign exchange conversion rates between supported currencies for financial calculations, enabling analysts to analyze rate trends, calculate converted amounts by date, and filter by currency pairs or validity status.

- One row per unique combination of a source currency, a target currency, and a specific date on which that rate was valid. (6,588 rows, from `ref.fx_rate`)
- Why: Historical FX rates are time-series measurements analysts must sum or average.
- From `ref.fx_rate`: fx_rate_id, from_currency_code, to_currency_code, rate_date, rate
- From `ref.currency`: from_currency_name, from_currency_symbol, to_currency_name, to_currency_symbol, to_currency_is_active

### fct_kyc_verification

Records the outcome and processing details of every KYC document verification attempt, enabling analysts to track approval rates, review manual vs. automated performance by role, and analyze rejection trends over time.

- One row per unique KYC document verification attempt. (3,216 rows, from `cust.kyc_verification`)
- Why: Verification attempts are discrete events counted and audited over time.
- From `cust.kyc_verification`: verification_id, kyc_document_id, verification_status, verification_method, verified_at
- From `cust.kyc_document`: customer_id
- From `ops.employee`: employee_number, branch_id, job_title, hire_date

### fct_large_cash_report

A fact table summarizing FINTRAC-reported cash transactions by amount, date, and filing status to support compliance dashboards and risk analysis.

- One row per unique cash transaction report identified by a generated lctr_id. (203 rows, from `aml.large_cash_report`)
- Why: Records discrete cash report filing events for compliance tracking.
- From `aml.large_cash_report`: lctr_id, transaction_id, transaction_date, customer_id, amount, currency_code, report_date, reporting_deadline, filing_status, filed_at, fintrac_reference
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active
- From `cust.customer`: home_branch_id
- From `txn.transaction`: account_id, atm_id, branch_id

### fct_ledger_entry

A fact table summarizing individual accounting entries by transaction date and account to analyze revenue, expense, asset/liability movements, and currency exposure across branches and products.

- One row per unique ledger entry identified by a combination of transaction ID, date, and sequence number. (117,909 rows, from `txn.ledger_entry`)
- Why: Records individual accounting events analysts will sum and monitor over time.
- From `txn.ledger_entry`: ledger_entry_id, transaction_id, transaction_date, entry_seq, account_id, entry_type, amount, currency_code
- From `acct.account`: product_id, branch_id
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active
- From `txn.gl_account`: gl_code, gl_name, gl_type, gl_account_is_active
- From `txn.transaction`: atm_id

### fct_loan_application

A fact table capturing the lifecycle of every loan application, including requested terms, final approval decisions, amounts, rates, submission timestamps, and the specific channel and employee involved in each interaction.

- One row per unique loan application identified by application_id. (502 rows, from `loan.loan_application`)
- Why: Applications represent discrete submission events with outcomes analysts will count and trend.
- From `loan.loan_application`: application_id, application_number, customer_id, product_id, branch_id, requested_amount, requested_term_months, purpose, application_status, submitted_at, decision_at, approved_amount, approved_rate
- From `ref.channel`: channel_code, channel_name
- From `cust.customer`: home_branch_id
- From `ops.employee`: employee_number, job_title

### fct_loan_delinquency

A fact table recording every unique instance of a loan account falling into arrears, capturing the duration of delinquency, outstanding overdue balance, associated fees, and the timeline of detection and resolution for each event.

- One row per unique delinquency event identified on a specific loan account schedule. (45 rows, from `loan.loan_delinquency`)
- Why: Delinquency records are specific event instances capturing overdue balances and durations.
- From `loan.loan_delinquency`: delinquency_id, loan_account_id, schedule_id, days_past_due, overdue_amount, delinquency_bucket, is_npa, late_fee_charged, detected_date, resolved_date
- From `loan.loan_account`: customer_id, product_id

### fct_loan_payment

A fact table summarizing every loan payment transaction, detailing the monetary breakdown of principal, interest, and fees alongside payment dates and types to support financial reporting, customer portfolio analysis, and revenue recognition.

- One row per payment transaction recorded in the system. (981 rows, from `loan.loan_payment`)
- Why: Payments are discrete monetary transactions that analysts will sum to calculate totals.
- From `loan.loan_payment`: loan_payment_id, loan_account_id, schedule_id, transaction_id, transaction_date, payment_date, amount_paid, principal_paid, interest_paid, late_fee_paid, payment_type
- From `loan.loan_account`: customer_id, product_id, account_id

### fct_loan_prepayment

Records every instance where a loan was fully paid off early, capturing the payoff date, total amount settled, any penalties charged, and the updated maturity status for financial reporting and customer lifecycle analysis.

- One row per unique prepayment event identified by prepayment_id. (6 rows, from `loan.loan_prepayment`)
- Why: Prepayments are specific events marking the early closure of a loan account.
- From `loan.loan_prepayment`: prepayment_id, loan_account_id, loan_payment_id, prepayment_type, prepayment_date, amount, penalty_amount, new_maturity_date, is_foreclosure
- From `loan.loan_account`: customer_id, product_id

### fct_loan_schedule

A detailed fact table recording every scheduled or historical loan installment, enabling analysts to analyze payment performance, calculate interest/principal splits by date, and track account status trends.

- One row per scheduled or historical payment installment for a specific loan account. (25,580 rows, from `loan.loan_schedule`)
- Why: decided by the reviewer
- From `loan.loan_schedule`: schedule_id, loan_account_id, installment_number, due_date, principal_due, interest_due, total_due, principal_balance_after, installment_status
- From `loan.loan_account`: customer_id, product_id, account_id

### fct_loan_status_history

One row per recorded status change event for a specific loan account, capturing the transition between states (e.g., ACTIVE to DELINQUENT) along with the employee who processed the change and relevant customer/product identifiers.

- One row per recorded status change event for a specific loan account. (431 rows, from `loan.loan_status_history`)
- Why: Status history tracks discrete state change events over time for trend analysis.
- From `loan.loan_status_history`: history_id, loan_account_id, old_status, new_status, changed_at
- From `ops.employee`: employee_number, branch_id, job_title
- From `loan.loan_account`: customer_id, product_id, account_id

### fct_login_event

A fact table recording every customer authentication attempt across all channels, capturing success/failure outcomes, device context, and geographic location to analyze login security trends, fraud patterns, and channel adoption.

- One row per individual login attempt identified by a unique event ID. (44,757 rows, from `risk.login_event`)
- Why: Records every individual login attempt event for security analysis.
- From `risk.login_event`: login_event_id, login_at, customer_id, country_code, login_status, failure_reason, is_new_device, is_new_location
- From `ref.channel`: channel_code, channel_name
- From `ref.city`: city_name, postal_prefix, latitude, longitude
- From `ref.province`: province_name
- From `ref.country`: province_country_name, country_name, country_is_high_risk, is_sanctioned
- From `cust.customer`: home_branch_id
- From `cust.customer_device`: device_type, os_name, last_seen_at, is_trusted

### fct_overdraft_usage

Records every distinct overdraft event per account, capturing the transaction amount, duration of the overdrawn state, and interest charged to support analysis of overdraft frequency, total exposure by date or product, and resolution timelines.

- One row per distinct overdraft event recorded for a specific account on a specific date. (2,349 rows, from `acct.overdraft_usage`)
- Why: Overdraft events are discrete occurrences counted and analyzed over time.
- From `acct.overdraft_usage`: usage_id, account_id, usage_date, overdrawn_amount, days_overdrawn, interest_charged, resolved_date
- From `acct.account`: product_id, branch_id

### fct_sanctions_screening

A fact table recording the outcome of automated sanctions screening checks performed during customer onboarding, enabling analysts to filter by date and status, group by branch or employee role, and sum match scores or count false positives.

- One row per unique screening event identified by a screening_id. (1,608 rows, from `aml.sanctions_screening`)
- Why: Records discrete screening check events for volume and success rate analysis.
- From `aml.sanctions_screening`: screening_id, customer_id, watchlist_id, screening_date, screening_type, match_score, screening_result, reviewed_at
- From `cust.customer`: home_branch_id
- From `ops.employee`: job_title, role_type

### fct_teller_drawer_recon

A daily fact table summarizing teller drawer reconciliation outcomes, including cash movements, balance variances, and resolution status for active employees across all branches.

- One row per teller drawer reconciliation record for a specific branch, employee, and date. (7,017 rows, from `ops.teller_drawer_recon`)
- Why: Daily reconciliation results are measured events analysts sum and trend.
- From `ops.teller_drawer_recon`: recon_id, branch_id, recon_date, opening_cash, cash_in, cash_out, expected_closing_cash, actual_closing_cash, variance_amount, recon_status
- From `ops.employee`: employee_number, job_title, employee_is_active

### fct_transaction

A comprehensive fact table recording every financial event with its monetary value, timing, status, and contextual details like channel, currency, and transaction type for reporting on revenue, volume, and customer behavior.

- One row per unique transaction identified by a transaction_id. (58,512 rows, from `txn.transaction`)
- Why: Records every financial transaction event analysts will sum and monitor over time.
- From `txn.transaction`: transaction_id, transaction_date, account_id, amount, currency_code, direction, transaction_status, initiated_at, posted_at, balance_after, atm_id, branch_id
- From `acct.account`: product_id
- From `ref.channel`: channel_code, channel_name
- From `ref.currency`: currency_name, currency_symbol
- From `ref.transaction_type`: transaction_type_code, transaction_type_name, type_category, transaction_type_direction, is_cash

### fct_transfer

A fact table recording every money transfer event with financial metrics, timing, and destination risk profiles for analyzing transfer volume, value, speed, and cross-border risk exposure.

- One row per unique transfer event identified by a distinct transfer_id. (2,356 rows, from `txn.transfer`)
- Why: Records individual transfer events analysts will sum and monitor over time.
- From `txn.transfer`: transfer_id, transfer_type, from_account_id, to_account_id, debit_transaction_id, debit_transaction_date, credit_transaction_id, credit_transaction_date, external_institution, destination_country_code, amount, currency_code, transfer_status, initiated_at, completed_at
- From `ref.currency`: currency_name, currency_symbol, decimal_places, currency_is_active
- From `ref.country`: iso3_code, country_name, country_is_high_risk, is_sanctioned

## Folded into other tables

- `acct.account_holder`: Holder details describe the account dimension; no separate fact table needed.
- `acct.overdraft_limit`: Overdraft limits describe the account dimension; no separate fact table needed.
- `aml.aml_rule`: Static rule definitions are small lookups folded into the alert fact.
- `aml.pep_flag`: Current PEP status is a small lookup folded into the customer dimension.
- `aml.suspicious_txn_report`: Final disposition is a small lookup folded into the alert fact table.
- `card.card_limit_history`: History columns move into the main card dimension as current limit.
- `cust.customer_address`: Addresses are current/historical details that join directly to the customer dimension.
- `cust.customer_business`: Business attributes are static details attached directly to the customer record.
- `cust.customer_device`: Device details are transient attributes joining directly to the customer dimension.
- `cust.customer_individual`: Individual demographics are static details attached directly to the customer record.
- `cust.customer_risk_rating`: Risk ratings are current/historical attributes joining directly to the customer dimension.
- `cust.customer_segment_history`: Segment history is a timeline attribute joining directly to the customer dimension.
- `loan.collateral`: Collateral details are static attributes of the loan account, not independent events.
- `ops.employee`: Current employee state is a lookup attribute for other fact tables.
- `ops.region`: Static region definitions are small lookups embedded in branch facts.
- `ops.rm_assignment`: Current assignment is a sparse lookup attribute for customer facts.
- `ref.channel`: Static channel definitions are small lookups best embedded in fact tables.
- `ref.city`: City geography is a small lookup table suitable for embedding in facts.
- `ref.country`: Country codes are tiny static lookups best embedded directly into facts.
- `ref.currency`: Currency definitions are small static lookups best embedded in transaction facts.
- `ref.customer_segment`: Customer segment definitions are small static lookups best embedded in facts.
- `ref.fee_type`: Fee type catalog is a small lookup table best embedded in fee facts.
- `ref.kyc_document_type`: KYC document types are small static lookups best embedded in KYC facts.
- `ref.merchant_category`: Merchant categories are small static lookups best embedded in transaction facts.
- `ref.province`: Province mappings are tiny static lookups best embedded in address facts.
- `ref.transaction_type`: Transaction types are small static lookups best embedded in transaction facts.
- `risk.fraud_rule`: Small lookup table of rule definitions; columns move to alert fact.
- `txn.gl_account`: Static GL reference data fits better inside the ledger entry fact table.

## Left out

- `card.card_dispute`: no rows yet
- `card.rewards_ledger`: no rows yet
- `loan.guarantor`: no rows yet
- `ops.service_ticket`: no rows yet
- `txn.fx_transaction`: no rows yet
- `txn.pending_transaction`: no rows yet
- `txn.standing_instruction`: no rows yet
- `txn.transaction_reversal`: no rows yet
