-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["statement_id"], "unique": True}, {"columns": ["period_end"]}]) }}

with design as (
    select
        main.statement_id,
        main.account_id,
        main.period_start,
        main.period_end,
        main.opening_balance,
        main.closing_balance,
        main.total_credits,
        main.total_debits,
        main.total_fees,
        main.interest_earned,
        main.delivery_method,
        account.product_id,
        account.branch_id,
        account_currency.currency_code as currency_code
    from {{ source('acct', 'account_statement') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('acct', 'account') }} as account_currency
        on main.account_id = account_currency.account_id
),

in_cad as (
    select
        design.*,
        {{ to_cad('opening_balance', 'currency_code', 'period_end') }} as opening_balance_cad,
        {{ to_cad('closing_balance', 'currency_code', 'period_end') }} as closing_balance_cad,
        {{ to_cad('total_credits', 'currency_code', 'period_end') }} as total_credits_cad,
        {{ to_cad('total_debits', 'currency_code', 'period_end') }} as total_debits_cad,
        {{ to_cad('total_fees', 'currency_code', 'period_end') }} as total_fees_cad,
        {{ to_cad('interest_earned', 'currency_code', 'period_end') }} as interest_earned_cad
    from design
)

select
    in_cad.*,
    -- The net cash flow for the period, calculated as total credits minus total debits.
    total_credits_cad - total_debits_cad as net_flow_cad,
    -- A flag indicating whether any fees were charged during this statement period.
    CASE WHEN total_fees_cad > 0 THEN TRUE ELSE FALSE END as is_fee_charged,
    -- The effective interest rate earned on the opening balance for this period, expressed as a percentage.
    ROUND((CAST(interest_earned_cad AS DECIMAL) / NULLIF(opening_balance_cad, 0)) * 100, 2) as interest_rate_pct
from in_cad
