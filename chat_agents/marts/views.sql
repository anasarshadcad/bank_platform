-- Step 15: the `mart` schema. This is the ONLY thing the chat agents can see.
--
-- Rules every view follows:
--   * No direct identifiers: no names, SIN, date of birth, address, phone, email, IP, device fingerprint, full account or card token.
--   * No free text (transaction description, notes, reasons typed by staff): the simulator writes people's names there
--     ("e-Transfer to <name>"), so a masked name column alone would not be enough.
--   * No simulator ground truth: txn.transaction.source_system_id carries the SCN-... fraud labels. An agent that could read it
--     would "find" fraud by reading the answer key.
--   * Codes are already joined to readable values, so most questions need one or two views.
--   * The views run with their owner's rights, so the agent role needs no access to the tables underneath.
--
-- Timestamps are UTC; transaction_date is the UTC date, exactly as the simulator writes it.
-- Installed by marts/install.py, which drops and recreates the schema in one DB transaction.

-- ============================================================ dimensions
CREATE VIEW mart.dim_customer AS
SELECT c.customer_id, c.customer_number, c.customer_type, s.segment_code AS segment, c.customer_status,
       c.onboarding_date, c.closed_date, c.last_activity_date, och.channel_code AS onboarding_channel,
       c.home_branch_id, br.branch_name AS home_branch, ci.city_name AS city, pr.province_code,
       CASE WHEN i.date_of_birth IS NULL THEN NULL
            WHEN age(i.date_of_birth) < INTERVAL '25 years' THEN 'Under 25'
            WHEN age(i.date_of_birth) < INTERVAL '35 years' THEN '25-34'
            WHEN age(i.date_of_birth) < INTERVAL '45 years' THEN '35-44'
            WHEN age(i.date_of_birth) < INTERVAL '55 years' THEN '45-54'
            WHEN age(i.date_of_birth) < INTERVAL '65 years' THEN '55-64'
            ELSE '65+' END AS age_band,
       i.employment_status, i.annual_income_band, b.business_type, b.annual_revenue_band,
       rr.risk_rating, rr.risk_score,
       EXISTS (SELECT 1 FROM aml.pep_flag p WHERE p.customer_id = c.customer_id AND p.is_current) AS is_pep
FROM cust.customer c
JOIN ref.customer_segment s ON s.segment_id = c.segment_id
JOIN ref.channel och ON och.channel_id = c.onboarding_channel_id
JOIN ops.branch br ON br.branch_id = c.home_branch_id
LEFT JOIN cust.customer_individual i ON i.customer_id = c.customer_id
LEFT JOIN cust.customer_business b ON b.customer_id = c.customer_id
LEFT JOIN (SELECT DISTINCT ON (customer_id) customer_id, city_id FROM cust.customer_address
           WHERE is_current ORDER BY customer_id, (address_type = 'MAILING'), address_id DESC) ad ON ad.customer_id = c.customer_id
LEFT JOIN ref.city ci ON ci.city_id = COALESCE(ad.city_id, br.city_id)
LEFT JOIN ref.province pr ON pr.province_id = ci.province_id
LEFT JOIN (SELECT DISTINCT ON (customer_id) customer_id, risk_rating, risk_score FROM cust.customer_risk_rating
           WHERE is_current ORDER BY customer_id, rating_id DESC) rr ON rr.customer_id = c.customer_id;
COMMENT ON VIEW mart.dim_customer IS 'One row per customer (individual or business), with segment, status, city, age band, income band and current risk rating. No names or contact details: use customer_number as the label.';
COMMENT ON COLUMN mart.dim_customer.age_band IS 'Age group of an individual. NULL for businesses.';
COMMENT ON COLUMN mart.dim_customer.annual_revenue_band IS 'Business customers only. For individuals use annual_income_band.';
COMMENT ON COLUMN mart.dim_customer.is_pep IS 'Currently flagged as a politically exposed person.';

CREATE VIEW mart.dim_account AS
SELECT a.account_id, '****' || right(a.account_number, 4) AS account_masked, h.customer_id,
       p.product_code, p.product_name, p.product_type,
       CASE WHEN p.product_type = 'CREDIT_CARD' THEN 'CREDIT_CARD' ELSE 'DEPOSIT' END AS account_class,
       a.currency_code, a.account_status, a.opened_date, a.closed_date, a.branch_id, br.branch_name, pr.province_code,
       a.current_balance, a.available_balance, round(a.current_balance * fx.rate, 2) AS current_balance_cad,
       COALESCE(o.limit_amount, 0) AS overdraft_limit, a.last_transaction_date
FROM acct.account a
JOIN ref.product p ON p.product_id = a.product_id
JOIN ops.branch br ON br.branch_id = a.branch_id
JOIN ref.city ci ON ci.city_id = br.city_id
JOIN ref.province pr ON pr.province_id = ci.province_id
LEFT JOIN (SELECT DISTINCT ON (account_id) account_id, customer_id FROM acct.account_holder
           WHERE holder_role = 'PRIMARY' ORDER BY account_id, removed_date DESC NULLS FIRST, account_holder_id) h ON h.account_id = a.account_id
LEFT JOIN (SELECT DISTINCT ON (account_id) account_id, limit_amount FROM acct.overdraft_limit
           WHERE is_current ORDER BY account_id, overdraft_limit_id DESC) o ON o.account_id = a.account_id
LEFT JOIN (SELECT 'CAD'::text AS currency, 1::numeric AS rate
           UNION ALL
           (SELECT DISTINCT ON (from_currency_code) from_currency_code::text, rate FROM ref.fx_rate
            WHERE to_currency_code = 'CAD' AND from_currency_code <> 'CAD' ORDER BY from_currency_code, rate_date DESC)) fx ON fx.currency = a.currency_code::text;
COMMENT ON VIEW mart.dim_account IS 'One row per account with its product, status, branch and balance right now. customer_id is the primary holder. For balances on past days use fct_account_balance_daily.';
COMMENT ON COLUMN mart.dim_account.account_class IS 'DEPOSIT = the customer''s money (chequing, savings, TFSA, RRSP, business). CREDIT_CARD = money owed to the bank. Never add the two together.';
COMMENT ON COLUMN mart.dim_account.current_balance IS 'In the account''s own currency. Negative = overdrawn, or money owed on a credit card account.';
COMMENT ON COLUMN mart.dim_account.current_balance_cad IS 'current_balance converted to CAD at the latest rate. Use this when summing across accounts.';

CREATE VIEW mart.dim_branch AS
SELECT b.branch_id, b.branch_code, b.branch_name, r.region_name, ci.city_name AS city, pr.province_code, pr.province_name,
       b.branch_status, b.open_date, b.close_date,
       (SELECT count(*) FROM ops.employee e WHERE e.branch_id = b.branch_id AND e.is_active) AS active_employees,
       (SELECT count(*) FROM ops.atm_terminal t WHERE t.branch_id = b.branch_id AND t.atm_status = 'ACTIVE') AS active_atms
FROM ops.branch b
JOIN ops.region r ON r.region_id = b.region_id
JOIN ref.city ci ON ci.city_id = b.city_id
JOIN ref.province pr ON pr.province_id = ci.province_id;
COMMENT ON VIEW mart.dim_branch IS 'One row per branch, with region, city, province, active staff and ATM counts.';

CREATE VIEW mart.dim_atm AS
SELECT t.atm_id, t.terminal_code, t.branch_id, ci.city_name AS city, pr.province_code, t.atm_status, t.is_cash_deposit_enabled, t.install_date
FROM ops.atm_terminal t
JOIN ref.city ci ON ci.city_id = t.city_id
JOIN ref.province pr ON pr.province_id = ci.province_id;
COMMENT ON VIEW mart.dim_atm IS 'One row per ATM. branch_id is NULL for off-site machines.';

CREATE VIEW mart.dim_merchant AS
SELECT m.merchant_id, m.merchant_name, m.mcc_code, mc.mcc_description, mc.category_group, mc.is_high_risk AS is_high_risk_category,
       ci.city_name AS city, pr.province_code, pr.country_code
FROM txn.merchant m
JOIN ref.merchant_category mc ON mc.mcc_code = m.mcc_code
JOIN ref.city ci ON ci.city_id = m.city_id
JOIN ref.province pr ON pr.province_id = ci.province_id;
COMMENT ON VIEW mart.dim_merchant IS 'One row per merchant (shop), with its category and location.';

CREATE VIEW mart.dim_card AS
SELECT k.card_id, '****' || k.card_last4 AS card_masked, k.account_id, k.customer_id, p.product_code, p.product_name,
       k.card_type, k.card_network, k.card_status, k.issued_date, k.activated_date, k.expiry_date, k.credit_limit
FROM card.card k
JOIN ref.product p ON p.product_id = k.product_id;
COMMENT ON VIEW mart.dim_card IS 'One row per debit or credit card. credit_limit is filled for credit cards only.';

-- ============================================================ money movement
CREATE VIEW mart.fct_transactions AS
SELECT t.transaction_id, t.transaction_date, t.initiated_at, t.account_id, a.customer_id, a.product_type, a.account_class,
       tt.type_code AS transaction_type, tt.type_category AS transaction_category, tt.is_cash,
       ch.channel_code AS channel, t.direction, t.transaction_status, t.amount, t.currency_code,
       round(t.amount * CASE WHEN t.currency_code = 'CAD' THEN 1 ELSE COALESCE(
             (SELECT f.rate FROM ref.fx_rate f WHERE f.from_currency_code = t.currency_code AND f.to_currency_code = 'CAD'
              AND f.rate_date <= t.transaction_date ORDER BY f.rate_date DESC LIMIT 1),
             (SELECT f.rate FROM ref.fx_rate f WHERE f.from_currency_code = t.currency_code AND f.to_currency_code = 'CAD'
              ORDER BY f.rate_date LIMIT 1)) END, 2) AS amount_cad,
       t.balance_after, t.atm_id, t.branch_id
FROM txn.transaction t
JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id
JOIN ref.channel ch ON ch.channel_id = t.channel_id
JOIN (SELECT ac.account_id, h.customer_id, p.product_type,
             CASE WHEN p.product_type = 'CREDIT_CARD' THEN 'CREDIT_CARD' ELSE 'DEPOSIT' END AS account_class
      FROM acct.account ac JOIN ref.product p ON p.product_id = ac.product_id
      LEFT JOIN (SELECT DISTINCT ON (account_id) account_id, customer_id FROM acct.account_holder
                 WHERE holder_role = 'PRIMARY' ORDER BY account_id, removed_date DESC NULLS FIRST, account_holder_id) h ON h.account_id = ac.account_id
     ) a ON a.account_id = t.account_id;
COMMENT ON VIEW mart.fct_transactions IS 'One row per account transaction of any kind: deposits, salary, purchases, transfers, bills, fees, interest. Filter transaction_status = ''POSTED'' for money that really moved.';
COMMENT ON COLUMN mart.fct_transactions.amount IS 'Always positive, in the account''s own currency. The sign is in direction: CREDIT = money in, DEBIT = money out.';
COMMENT ON COLUMN mart.fct_transactions.amount_cad IS 'amount converted to CAD at that day''s rate. Use this when summing.';
COMMENT ON COLUMN mart.fct_transactions.transaction_status IS 'POSTED, FAILED (did not happen, balance unchanged), PENDING or REVERSED.';
COMMENT ON COLUMN mart.fct_transactions.transaction_type IS 'For example SALARY_CREDIT, DEPOSIT_CASH, ATM_WITHDRAWAL, POS_PURCHASE, ONLINE_PURCHASE, ETRANSFER_OUT, INTERNAL_IN, INTERNAL_OUT. A transfer between a customer''s own accounts is two rows (INTERNAL_OUT and INTERNAL_IN).';
COMMENT ON COLUMN mart.fct_transactions.customer_id IS 'Primary holder of the account.';

CREATE VIEW mart.fct_transfers AS
SELECT t.transfer_id, (t.initiated_at AT TIME ZONE 'UTC')::date AS transfer_date, t.initiated_at, t.completed_at, t.transfer_type, t.transfer_status,
       t.from_account_id, t.to_account_id, (t.to_account_id IS NULL) AS is_external,
       t.destination_country_code, co.country_name AS destination_country,
       co.is_high_risk AS is_high_risk_country, co.is_sanctioned AS is_sanctioned_country, t.amount, t.currency_code
FROM txn.transfer t
LEFT JOIN ref.country co ON co.country_code = t.destination_country_code;
COMMENT ON VIEW mart.fct_transfers IS 'One row per outgoing or internal transfer: INTERNAL, ETRANSFER, WIRE or EFT. Incoming e-Transfers are only in fct_transactions (transaction_type ETRANSFER_IN). Recipient names are not exposed.';
COMMENT ON COLUMN mart.fct_transfers.destination_country_code IS 'Filled mainly for wires. NULL means domestic or internal.';

CREATE VIEW mart.fct_bill_payments AS
SELECT b.bill_payment_id, b.transaction_id, b.transaction_date, t.account_id,
       CASE WHEN p.payee_type = 'BILLER' THEN p.payee_name END AS biller_name, p.payee_type,
       t.amount, t.currency_code, b.payment_status, (b.standing_instruction_id IS NOT NULL) AS is_automatic
FROM txn.bill_payment b
JOIN txn.transaction t ON t.transaction_id = b.transaction_id AND t.transaction_date = b.transaction_date
JOIN txn.payee p ON p.payee_id = b.payee_id;
COMMENT ON VIEW mart.fct_bill_payments IS 'One row per bill payment, paid or failed. biller_name is shown for companies only and is NULL when the payee is a person.';

CREATE VIEW mart.fct_account_balance_daily AS
SELECT b.balance_date, b.account_id, p.product_type, CASE WHEN p.product_type = 'CREDIT_CARD' THEN 'CREDIT_CARD' ELSE 'DEPOSIT' END AS account_class,
       a.currency_code, b.opening_balance, b.closing_balance, b.total_credits, b.total_debits, b.txn_count
FROM acct.account_balance_daily b
JOIN acct.account a ON a.account_id = b.account_id
JOIN ref.product p ON p.product_id = a.product_id;
COMMENT ON VIEW mart.fct_account_balance_daily IS 'One row per account per day: a snapshot. Never sum closing_balance over several days: pick one balance_date (for example the last day of each month) and sum over accounts.';
COMMENT ON COLUMN mart.fct_account_balance_daily.closing_balance IS 'In the account''s own currency. Group by currency_code, or filter currency_code = ''CAD''.';

CREATE VIEW mart.fct_account_fees AS
SELECT f.account_fee_id, f.fee_date, f.account_id, ft.fee_code, ft.fee_name, ft.fee_category, f.amount, f.currency_code, f.fee_status
FROM acct.account_fee f
JOIN ref.fee_type ft ON ft.fee_type_id = f.fee_type_id;
COMMENT ON VIEW mart.fct_account_fees IS 'One row per account fee. fee_status CHARGED is real income; WAIVED and REVERSED fees were not collected.';

CREATE VIEW mart.fct_overdraft_usage AS
SELECT u.usage_id, u.usage_date, u.account_id, u.overdrawn_amount, u.days_overdrawn, u.interest_charged, u.resolved_date
FROM acct.overdraft_usage u;
COMMENT ON VIEW mart.fct_overdraft_usage IS 'One row per account per day spent overdrawn. days_overdrawn counts the consecutive days so far.';

CREATE VIEW mart.fct_gl_entries AS
SELECT e.ledger_entry_id, e.transaction_date, e.transaction_id, g.gl_code, g.gl_name, g.gl_type, e.entry_type, e.amount, e.currency_code,
       CASE WHEN (g.gl_type IN ('ASSET','EXPENSE')) = (e.entry_type = 'DEBIT') THEN e.amount ELSE -e.amount END AS net_amount
FROM txn.ledger_entry e
JOIN txn.gl_account g ON g.gl_account_id = e.gl_account_id;
COMMENT ON VIEW mart.fct_gl_entries IS 'The bank''s own side of the double-entry ledger. Use it for the bank''s income and expense: sum net_amount where gl_type is INCOME or EXPENSE.';
COMMENT ON COLUMN mart.fct_gl_entries.net_amount IS 'Signed so that positive always means the GL account grew (more income, more expense, more asset).';

-- ============================================================ cards
CREATE VIEW mart.fct_card_transactions AS
SELECT ct.card_transaction_id, ct.authorization_date, ct.authorized_at, ct.card_id, k.card_type, k.card_network, k.customer_id, k.account_id,
       CASE WHEN ct.merchant_id IS NULL THEN 'ATM_CASH' ELSE 'PURCHASE' END AS usage_type,
       ct.merchant_id, m.merchant_name, mc.category_group AS merchant_category, mc.mcc_description, mc.is_high_risk AS is_high_risk_category,
       ci.city_name AS terminal_city, pr.province_code AS terminal_province, ct.amount, ct.currency_code,
       ct.entry_mode, ct.is_online, ct.is_international, ct.auth_status, ct.decline_reason, ct.transaction_id
FROM card.card_transaction ct
JOIN card.card k ON k.card_id = ct.card_id
LEFT JOIN txn.merchant m ON m.merchant_id = ct.merchant_id
LEFT JOIN ref.merchant_category mc ON mc.mcc_code = m.mcc_code
LEFT JOIN ref.city ci ON ci.city_id = ct.terminal_city_id
LEFT JOIN ref.province pr ON pr.province_id = ci.province_id;
COMMENT ON VIEW mart.fct_card_transactions IS 'One row per card authorization, approved or declined. For card spending filter usage_type = ''PURCHASE'' and auth_status = ''APPROVED''.';
COMMENT ON COLUMN mart.fct_card_transactions.usage_type IS 'PURCHASE at a merchant, or ATM_CASH (cash machine use, which includes deposits as well as withdrawals, so it is not spending).';
COMMENT ON COLUMN mart.fct_card_transactions.amount IS 'Billing amount in CAD.';
COMMENT ON COLUMN mart.fct_card_transactions.terminal_city IS 'Where the card was physically used. NULL for online purchases.';

CREATE VIEW mart.fct_card_statements AS
SELECT s.statement_id, s.card_id, k.customer_id, s.period_start, s.period_end, s.statement_date, s.due_date, s.previous_balance, s.purchases_total,
       s.payments_total, s.fees_total, s.interest_total, s.closing_balance, s.minimum_due, s.credit_limit,
       round(100 * s.closing_balance / NULLIF(s.credit_limit, 0), 2) AS utilization_pct, s.payment_status
FROM card.card_statement s
JOIN card.card k ON k.card_id = s.card_id;
COMMENT ON VIEW mart.fct_card_statements IS 'One row per monthly credit card statement. closing_balance is what the customer owes (positive).';
COMMENT ON COLUMN mart.fct_card_statements.utilization_pct IS 'closing_balance as a percentage of the credit limit.';

CREATE VIEW mart.fct_card_payments AS
SELECT p.card_payment_id, p.payment_date, p.card_statement_id AS statement_id, s.card_id, p.amount, p.payment_type
FROM card.card_payment p
JOIN card.card_statement s ON s.statement_id = p.card_statement_id;
COMMENT ON VIEW mart.fct_card_payments IS 'One row per payment a customer made towards a credit card statement.';

-- ============================================================ loans
CREATE VIEW mart.fct_loan_applications AS
SELECT l.application_id, (l.submitted_at AT TIME ZONE 'UTC')::date AS submitted_date, l.submitted_at, l.decision_at, l.customer_id, p.product_code, p.product_type,
       br.branch_id, br.branch_name, ch.channel_code AS channel, l.requested_amount, l.requested_term_months, l.application_status,
       l.approved_amount, l.approved_rate, cc.credit_score, cc.risk_grade, cc.debt_to_income_ratio
FROM loan.loan_application l
JOIN ref.product p ON p.product_id = l.product_id
JOIN ops.branch br ON br.branch_id = l.branch_id
JOIN ref.channel ch ON ch.channel_id = l.channel_id
LEFT JOIN (SELECT DISTINCT ON (application_id) application_id, credit_score, risk_grade, debt_to_income_ratio
           FROM loan.credit_check ORDER BY application_id, checked_at DESC, credit_check_id DESC) cc ON cc.application_id = l.application_id;
COMMENT ON VIEW mart.fct_loan_applications IS 'One row per loan application with its decision and latest credit check. Approval rate = APPROVED / (APPROVED + REJECTED).';

CREATE VIEW mart.fct_loans AS
SELECT l.loan_account_id, l.loan_number, l.application_id, l.customer_id, l.account_id, p.product_code, p.product_type, l.principal_amount, l.interest_rate,
       l.rate_type, l.term_months, l.payment_frequency, l.disbursement_date, l.maturity_date, l.outstanding_principal,
       l.principal_amount - l.outstanding_principal AS principal_repaid, l.loan_status
FROM loan.loan_account l
JOIN ref.product p ON p.product_id = l.product_id;
COMMENT ON VIEW mart.fct_loans IS 'One row per loan that was paid out, with what is still owed right now (outstanding_principal).';
COMMENT ON COLUMN mart.fct_loans.interest_rate IS 'Annual rate in percent (6.5 means 6.5%).';

CREATE VIEW mart.fct_loan_installments AS
SELECT s.schedule_id, s.loan_account_id, s.installment_number, s.due_date, s.principal_due, s.interest_due, s.total_due, s.installment_status
FROM loan.loan_schedule s;
COMMENT ON VIEW mart.fct_loan_installments IS 'The repayment schedule: one row per planned installment, past and future. WAIVED = no longer due because the loan was paid off early.';

CREATE VIEW mart.fct_loan_payments AS
SELECT p.loan_payment_id, p.payment_date, p.loan_account_id, p.amount_paid, p.principal_paid, p.interest_paid, p.late_fee_paid, p.payment_type
FROM loan.loan_payment p;
COMMENT ON VIEW mart.fct_loan_payments IS 'One row per loan payment received, split into principal, interest and late fee.';

CREATE VIEW mart.fct_loan_delinquency AS
SELECT d.delinquency_id, d.loan_account_id, l.customer_id, p.product_type, d.detected_date, d.resolved_date, (d.resolved_date IS NULL) AS is_open,
       d.days_past_due, d.delinquency_bucket, d.overdue_amount, d.late_fee_charged, d.is_npa
FROM loan.loan_delinquency d
JOIN loan.loan_account l ON l.loan_account_id = d.loan_account_id
JOIN ref.product p ON p.product_id = l.product_id;
COMMENT ON VIEW mart.fct_loan_delinquency IS 'One row per missed loan installment. is_open = still unpaid. is_npa = non-performing (90+ days).';

-- ============================================================ security, fraud, AML
CREATE VIEW mart.fct_logins AS
SELECT e.login_event_id, (e.login_at AT TIME ZONE 'UTC')::date AS login_date, e.login_at, e.customer_id, ch.channel_code AS channel, d.device_type,
       ci.city_name AS city, e.country_code, e.login_status, e.failure_reason, e.is_new_device, e.is_new_location
FROM risk.login_event e
JOIN ref.channel ch ON ch.channel_id = e.channel_id
LEFT JOIN cust.customer_device d ON d.device_id = e.device_id
LEFT JOIN ref.city ci ON ci.city_id = e.city_id;
COMMENT ON VIEW mart.fct_logins IS 'One row per online or mobile login attempt: SUCCESS, FAILED or LOCKED. IP address and device id are not exposed.';

CREATE VIEW mart.fct_fraud_alerts AS
SELECT a.fraud_alert_id, (a.triggered_at AT TIME ZONE 'UTC')::date AS alert_date, a.triggered_at, r.rule_code, r.rule_name, r.rule_type, r.severity,
       a.customer_id, a.fraud_case_id, a.alert_score, a.alert_status, a.reviewed_at, COALESCE(ct.amount, t.amount) AS amount,
       a.transaction_id, a.card_transaction_id
FROM risk.fraud_alert a
JOIN risk.fraud_rule r ON r.fraud_rule_id = a.fraud_rule_id
LEFT JOIN txn.transaction t ON t.transaction_id = a.transaction_id AND t.transaction_date = a.transaction_date
LEFT JOIN card.card_transaction ct ON ct.card_transaction_id = a.card_transaction_id AND ct.authorization_date = a.authorization_date;
COMMENT ON VIEW mart.fct_fraud_alerts IS 'One row per fraud alert raised by a rule. An alert is a suspicion: alert_status says whether it was CONFIRMED or a FALSE_POSITIVE. Several alerts can belong to one case.';
COMMENT ON COLUMN mart.fct_fraud_alerts.amount IS 'Amount of the payment that triggered the alert. NULL for login alerts.';

CREATE VIEW mart.fct_fraud_cases AS
SELECT c.fraud_case_id, c.case_number, (c.opened_at AT TIME ZONE 'UTC')::date AS opened_date, c.opened_at, c.closed_at, c.customer_id, c.case_status, c.priority,
       c.total_fraud_amount, round(extract(epoch FROM c.closed_at - c.opened_at)::numeric / 3600, 1) AS hours_to_close,
       (SELECT count(*) FROM risk.fraud_alert a WHERE a.fraud_case_id = c.fraud_case_id) AS alert_count
FROM risk.fraud_case c;
COMMENT ON VIEW mart.fct_fraud_cases IS 'One row per fraud investigation. For real fraud losses filter case_status = ''CONFIRMED_FRAUD''.';

CREATE VIEW mart.fct_aml_alerts AS
SELECT a.aml_alert_id, (a.triggered_at AT TIME ZONE 'UTC')::date AS alert_date, a.triggered_at, r.rule_code, r.rule_name, r.rule_type, r.severity,
       a.customer_id, a.account_id, a.alert_period_start, a.alert_period_end, a.total_amount, a.txn_count, a.alert_status, a.reviewed_at
FROM aml.aml_alert a
JOIN aml.aml_rule r ON r.aml_rule_id = a.aml_rule_id;
COMMENT ON VIEW mart.fct_aml_alerts IS 'One row per anti-money-laundering alert. REPORTED means a suspicious transaction report was filed; DISMISSED means it was harmless.';

CREATE VIEW mart.fct_regulatory_reports AS
SELECT 'LCTR'::text AS report_type, l.lctr_id AS report_id, l.report_date, l.customer_id, l.amount, l.filing_status::text AS filing_status, l.filed_at, l.reporting_deadline
FROM aml.large_cash_report l
UNION ALL
SELECT 'STR', s.str_id, (COALESCE(s.filed_at, a.triggered_at) AT TIME ZONE 'UTC')::date, a.customer_id, s.total_amount, s.str_status::text, s.filed_at, NULL::date
FROM aml.suspicious_txn_report s
JOIN aml.aml_alert a ON a.aml_alert_id = s.aml_alert_id;
COMMENT ON VIEW mart.fct_regulatory_reports IS 'Reports filed with FINTRAC. LCTR = large cash transaction (10,000 CAD or more). STR = suspicious transaction. Always filter or group by report_type. report_id is unique only within a report_type.';
COMMENT ON COLUMN mart.fct_regulatory_reports.filing_status IS 'LCTR: PENDING, FILED, LATE. STR: DRAFT, SUBMITTED, ACCEPTED.';

CREATE VIEW mart.fct_kyc_verifications AS
SELECT v.verification_id, d.customer_id, kt.type_code AS document_type, kt.document_purpose, v.verification_status, v.verification_method,
       d.submitted_at, v.verified_at, d.expiry_date AS document_expiry_date
FROM cust.kyc_verification v
JOIN cust.kyc_document d ON d.kyc_document_id = v.kyc_document_id
JOIN ref.kyc_document_type kt ON kt.kyc_document_type_id = d.kyc_document_type_id;
COMMENT ON VIEW mart.fct_kyc_verifications IS 'One row per identity document check (know your customer). Document numbers are not exposed.';

-- ============================================================ operations and data quality
CREATE VIEW mart.fct_teller_recon AS
SELECT t.recon_id, t.recon_date, t.branch_id, b.branch_name, t.opening_cash, t.cash_in, t.cash_out, t.expected_closing_cash, t.actual_closing_cash,
       t.variance_amount, t.recon_status
FROM ops.teller_drawer_recon t
JOIN ops.branch b ON b.branch_id = t.branch_id;
COMMENT ON VIEW mart.fct_teller_recon IS 'One row per teller drawer count per day. variance_amount = actual minus expected cash: negative means cash is missing.';

CREATE VIEW mart.fct_data_quality_checks AS
SELECT q.dq_result_id, q.run_id, q.checked_at, q.check_name, q.check_type, q.target_table, q.rows_checked, q.rows_failed, q.failure_rate, q.check_status
FROM audit.dq_check_result q;
COMMENT ON VIEW mart.fct_data_quality_checks IS 'One row per data-quality check per audit run. For the current state use only the highest run_id.';

-- ============================================================ ready-made daily summary
CREATE VIEW mart.daily_summary AS
WITH tx AS (
    SELECT transaction_date AS d,
           count(*) FILTER (WHERE transaction_status = 'POSTED') AS posted,
           count(*) FILTER (WHERE transaction_status = 'FAILED') AS failed,
           sum(amount_cad) FILTER (WHERE transaction_status = 'POSTED' AND direction = 'CREDIT') AS money_in,
           sum(amount_cad) FILTER (WHERE transaction_status = 'POSTED' AND direction = 'DEBIT') AS money_out
    FROM mart.fct_transactions
    WHERE account_class = 'DEPOSIT' AND transaction_type NOT IN ('INTERNAL_IN','INTERNAL_OUT') GROUP BY 1),
card AS (
    SELECT authorization_date AS d,
           count(*) FILTER (WHERE auth_status = 'APPROVED') AS approved,
           count(*) FILTER (WHERE auth_status = 'DECLINED') AS declined,
           sum(amount) FILTER (WHERE auth_status = 'APPROVED') AS spend
    FROM card.card_transaction WHERE merchant_id IS NOT NULL GROUP BY 1),
cust AS (SELECT onboarding_date AS d, count(*) AS n FROM cust.customer GROUP BY 1),
logins AS (SELECT (login_at AT TIME ZONE 'UTC')::date AS d, count(*) FILTER (WHERE login_status = 'SUCCESS') AS ok,
                  count(*) FILTER (WHERE login_status <> 'SUCCESS') AS bad FROM risk.login_event GROUP BY 1),
fraud AS (SELECT (triggered_at AT TIME ZONE 'UTC')::date AS d, count(*) AS n FROM risk.fraud_alert GROUP BY 1),
aml AS (SELECT (triggered_at AT TIME ZONE 'UTC')::date AS d, count(*) AS n FROM aml.aml_alert GROUP BY 1),
days AS (SELECT generate_series(min(transaction_date), max(transaction_date), INTERVAL '1 day')::date AS d FROM txn.transaction)
SELECT days.d AS summary_date, COALESCE(cust.n, 0) AS new_customers,
       COALESCE(tx.posted, 0) AS posted_transactions, COALESCE(tx.failed, 0) AS failed_transactions,
       COALESCE(tx.money_in, 0) AS money_in_cad, COALESCE(tx.money_out, 0) AS money_out_cad,
       COALESCE(card.approved, 0) AS card_purchases, COALESCE(card.spend, 0) AS card_spend_cad, COALESCE(card.declined, 0) AS card_declines,
       COALESCE(logins.ok, 0) AS successful_logins, COALESCE(logins.bad, 0) AS failed_logins,
       COALESCE(fraud.n, 0) AS fraud_alerts, COALESCE(aml.n, 0) AS aml_alerts
FROM days
LEFT JOIN tx ON tx.d = days.d
LEFT JOIN card ON card.d = days.d
LEFT JOIN cust ON cust.d = days.d
LEFT JOIN logins ON logins.d = days.d
LEFT JOIN fraud ON fraud.d = days.d
LEFT JOIN aml ON aml.d = days.d;
COMMENT ON VIEW mart.daily_summary IS 'One row per calendar day with the headline numbers. Best starting point for overview dashboards and trends. Days with no activity are present with zeros.';
COMMENT ON COLUMN mart.daily_summary.money_in_cad IS 'Posted credits on deposit accounts, in CAD, without transfers between a customer''s own accounts.';
COMMENT ON COLUMN mart.daily_summary.money_out_cad IS 'Posted debits on deposit accounts, in CAD, without transfers between a customer''s own accounts.';
