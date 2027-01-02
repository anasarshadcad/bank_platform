-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{'columns': ['summary_date']}]) }}

select
    balance_date as summary_date,
    count(*) as row_count,
    -- Sum of total_credits_cad.
    coalesce(sum(total_credits_cad), 0) as total_credits_cad,
    -- Sum of total_debits_cad.
    coalesce(sum(total_debits_cad), 0) as total_debits_cad,
    -- Average of balance_change_pct.
    round(avg(balance_change_pct), 2) as avg_balance_change_pct
from {{ ref('fct_account_balance_daily') }}
where balance_date is not null
group by 1
