-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["history_id"], "unique": True}, {"columns": ["changed_at"]}]) }}

with design as (
    select
        main.history_id,
        main.loan_account_id,
        main.old_status,
        main.new_status,
        main.changed_at,
        employee.employee_number,
        employee.branch_id,
        employee.job_title,
        loan_account.customer_id,
        loan_account.product_id,
        loan_account.account_id
    from {{ source('loan', 'loan_status_history') }} as main
    left join {{ source('ops', 'employee') }} as employee
        on main.changed_by_employee_id = employee.employee_id
    left join {{ source('loan', 'loan_account') }} as loan_account
        on main.loan_account_id = loan_account.loan_account_id
)

select
    design.*,
    -- A flag indicating if this specific event represents a transition into delinquency, which is a critical filter for risk and collections reports.
    CASE WHEN old_status = 'ACTIVE' AND new_status = 'DELINQUENT' THEN TRUE ELSE FALSE END as is_delinquency_event,
    -- A flag indicating if the loan has been fully paid off, useful for churn analysis and portfolio lifecycle reporting.
    CASE WHEN new_status = 'PAID_OFF' THEN TRUE ELSE FALSE END as is_resolution_event
from design
