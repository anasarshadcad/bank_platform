-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["account_id"], "unique": True}]) }}

with design as (
    select
        main.account_id,
        main.product_id,
        main.branch_id,
        main.currency_code,
        main.account_status,
        main.opened_date,
        main.closed_date,
        main.current_balance,
        main.available_balance,
        main.last_transaction_date,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        account_holder.customer_id,
        account_holder.ownership_percent,
        account_holder.added_date as account_holder_added_date,
        overdraft_limit.limit_amount,
        employee.employee_number,
        employee.job_title,
        employee.hire_date
    from {{ source('acct', 'account') }} as main
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('acct', 'account_holder') }} as account_holder
        on main.account_id = account_holder.account_id
        and account_holder.holder_role::text = 'PRIMARY'
    left join {{ source('acct', 'overdraft_limit') }} as overdraft_limit
        on main.account_id = overdraft_limit.account_id
        and overdraft_limit.is_current::text = 'true'
    left join {{ source('ops', 'employee') }} as employee
        on overdraft_limit.approved_by_employee_id = employee.employee_id
),

in_cad as (
    select
        design.*,
        {{ to_cad('current_balance', 'currency_code') }} as current_balance_cad,
        {{ to_cad('available_balance', 'currency_code') }} as available_balance_cad
    from design
)

select
    in_cad.*,
    -- The ratio of current balance to the credit limit (if applicable), used to assess utilization rates and potential over-limit risks.
    CAST(current_balance_cad AS DECIMAL) / NULLIF(limit_amount, 0) as balance_to_limit_ratio
from in_cad
