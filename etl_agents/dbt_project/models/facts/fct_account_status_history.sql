-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["history_id"], "unique": True}, {"columns": ["changed_at"]}]) }}

with design as (
    select
        main.history_id,
        main.account_id,
        main.new_status,
        main.changed_at,
        account.product_id,
        account.branch_id,
        employee.employee_number,
        employee.job_title,
        employee.role_type,
        employee.hire_date,
        employee.termination_date,
        employee.is_active as employee_is_active
    from {{ source('acct', 'account_status_history') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('ops', 'employee') }} as employee
        on main.changed_by_employee_id = employee.employee_id
)

select
    design.*
from design
