-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["fraud_case_id"], "unique": True}]) }}

with design as (
    select
        main.fraud_case_id,
        main.case_number,
        main.customer_id,
        main.case_status,
        main.priority,
        main.opened_at,
        main.closed_at,
        main.total_fraud_amount,
        employee.employee_number,
        employee.branch_id,
        employee.job_title,
        customer.home_branch_id
    from {{ source('risk', 'fraud_case') }} as main
    left join {{ source('ops', 'employee') }} as employee
        on main.assigned_employee_id = employee.employee_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
)

select
    design.*,
    -- The duration of the investigation in days, calculated as the difference between the closure timestamp and the opening timestamp.
    CAST(EXTRACT(EPOCH FROM closed_at - opened_at) AS DECIMAL) / 86400 as days_open,
    -- A boolean flag indicating whether the case has been confirmed as actual fraud, allowing analysts to quickly filter verified incidents from false positives or open investigations.
    case_status = 'CONFIRMED_FRAUD' as is_confirmed_fraud
from design
