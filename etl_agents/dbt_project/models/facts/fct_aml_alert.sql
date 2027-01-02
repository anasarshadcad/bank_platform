-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["aml_alert_id"], "unique": True}, {"columns": ["alert_period_end"]}]) }}

with design as (
    select
        main.aml_alert_id,
        main.customer_id,
        main.account_id,
        main.transaction_id,
        main.transaction_date,
        main.alert_period_start,
        main.alert_period_end,
        main.total_amount,
        main.txn_count,
        main.alert_status,
        main.triggered_at,
        main.reviewed_at,
        account.product_id,
        account.branch_id,
        aml_rule.rule_code as aml_rule_code,
        aml_rule.rule_name as aml_rule_name,
        aml_rule.rule_type as aml_rule_type,
        aml_rule.description as aml_rule_description,
        aml_rule.severity as aml_rule_severity,
        aml_rule.threshold_amount,
        aml_rule.lookback_days,
        aml_rule.threshold_params as aml_rule_threshold_params,
        aml_rule.is_active as aml_rule_is_active,
        aml_rule.effective_from as aml_rule_effective_from,
        aml_rule.effective_to as aml_rule_effective_to,
        employee.employee_number,
        employee.job_title,
        employee.role_type,
        employee.hire_date,
        employee.termination_date,
        employee.is_active as employee_is_active,
        customer.home_branch_id,
        transaction.atm_id,
        suspicious_txn_report.total_amount as suspicious_txn_report_total_amount,
        suspicious_txn_report.str_status,
        suspicious_txn_report.filed_at as suspicious_txn_report_filed_at,
        suspicious_txn_report.fintrac_reference as suspicious_txn_report_fintrac_reference,
        approved_by_employee.employee_number as approved_by_employee_number,
        approved_by_employee.job_title as approved_by_employee_job_title,
        approved_by_employee.role_type as approved_by_employee_role_type,
        approved_by_employee.hire_date as approved_by_employee_hire_date,
        approved_by_employee.termination_date as approved_by_employee_termination_date,
        approved_by_employee.is_active as approved_by_employee_is_active,
        prepared_by_employee.employee_number as prepared_by_employee_number,
        prepared_by_employee.job_title as prepared_by_employee_job_title,
        prepared_by_employee.role_type as prepared_by_employee_role_type,
        prepared_by_employee.hire_date as prepared_by_employee_hire_date,
        prepared_by_employee.termination_date as prepared_by_employee_termination_date,
        prepared_by_employee.is_active as prepared_by_employee_is_active
    from {{ source('aml', 'aml_alert') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('aml', 'aml_rule') }} as aml_rule
        on main.aml_rule_id = aml_rule.aml_rule_id
    left join {{ source('ops', 'employee') }} as employee
        on main.assigned_employee_id = employee.employee_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
    left join {{ source('aml', 'suspicious_txn_report') }} as suspicious_txn_report
        on main.aml_alert_id = suspicious_txn_report.aml_alert_id
    left join {{ source('ops', 'employee') }} as approved_by_employee
        on suspicious_txn_report.approved_by_employee_id = approved_by_employee.employee_id
    left join {{ source('ops', 'employee') }} as prepared_by_employee
        on suspicious_txn_report.prepared_by_employee_id = prepared_by_employee.employee_id
)

select
    design.*,
    -- A flag indicating if the alert involves a transaction amount exceeding $50,000, which typically triggers senior management attention.
    CASE WHEN total_amount > 50000 THEN TRUE ELSE FALSE END as is_high_value_alert,
    -- The number of hours between the alert being triggered and an analyst reviewing it, used to measure investigation speed.
    CAST(EXTRACT(EPOCH FROM (reviewed_at - triggered_at)) AS DECIMAL) / 3600.0 as review_latency_hours
from design
