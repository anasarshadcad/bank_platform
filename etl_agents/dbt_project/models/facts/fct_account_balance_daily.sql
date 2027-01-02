-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["account_id", "balance_date"], "unique": True}, {"columns": ["balance_date"]}]) }}

with design as (
    select
        main.account_id,
        main.balance_date,
        main.opening_balance,
        main.closing_balance,
        main.total_credits,
        main.total_debits,
        main.txn_count,
        account.product_id,
        account.branch_id,
        account_currency.currency_code as currency_code
    from {{ source('acct', 'account_balance_daily') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('acct', 'account') }} as account_currency
        on main.account_id = account_currency.account_id
),

in_cad as (
    select
        design.*,
        {{ to_cad('opening_balance', 'currency_code', 'balance_date') }} as opening_balance_cad,
        {{ to_cad('closing_balance', 'currency_code', 'balance_date') }} as closing_balance_cad,
        {{ to_cad('total_credits', 'currency_code', 'balance_date') }} as total_credits_cad,
        {{ to_cad('total_debits', 'currency_code', 'balance_date') }} as total_debits_cad
    from design
)

select
    in_cad.*,
    -- A flag indicating whether the account had a net positive cash flow (credits exceeded debits) on this date, useful for identifying funding sources or savings growth days.
    CASE WHEN total_credits_cad > total_debits_cad THEN 1 ELSE 0 END as is_net_creditor,
    -- The percentage change in account balance from the start to the end of the day, normalized to handle zero balances without division errors.
    CASE WHEN opening_balance_cad = 0 THEN NULL ELSE (CAST((closing_balance_cad - opening_balance_cad) AS DECIMAL) / NULLIF(opening_balance_cad, 0) * 100) END as balance_change_pct,
    -- The proportion of total daily activity that consists of credits, helping analysts distinguish between deposit-heavy days and withdrawal-heavy days.
    CASE WHEN (total_credits_cad + total_debits_cad) = 0 THEN NULL ELSE (CAST((total_credits_cad) AS DECIMAL) / NULLIF(total_credits_cad + total_debits_cad, 0) * 100) END as credit_share_pct
from in_cad
