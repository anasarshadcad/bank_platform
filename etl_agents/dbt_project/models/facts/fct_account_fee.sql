-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["account_fee_id"], "unique": True}, {"columns": ["fee_date"]}]) }}

with design as (
    select
        main.account_fee_id,
        main.account_id,
        main.fee_date,
        main.amount,
        main.currency_code,
        main.fee_status,
        main.transaction_id,
        main.transaction_date,
        account.product_id,
        account.branch_id,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        fee_type.fee_code,
        fee_type.fee_name,
        fee_type.fee_category,
        fee_type.calculation_method,
        fee_type.default_amount,
        transaction.atm_id,
        employee.employee_number,
        employee.job_title,
        employee.hire_date
    from {{ source('acct', 'account_fee') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('ref', 'fee_type') }} as fee_type
        on main.fee_type_id = fee_type.fee_type_id
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
    left join {{ source('ops', 'employee') }} as employee
        on main.waived_by_employee_id = employee.employee_id
)

select
    design.*,
    -- A boolean flag indicating whether the fee was waived by an employee, useful for filtering waiver analysis reports.
    CASE WHEN fee_status = 'WAIVED' THEN TRUE ELSE FALSE END as is_waived,
    -- Categorizes the fee amount into small, medium, or large groups to simplify trend analysis and outlier detection.
    CASE WHEN amount <= 5.00 THEN 'small' WHEN amount <= 20.00 THEN 'medium' ELSE 'large' END as fee_amount_group
from design
