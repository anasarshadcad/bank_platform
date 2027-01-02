-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["usage_id"], "unique": True}, {"columns": ["usage_date"]}]) }}

with design as (
    select
        main.usage_id,
        main.account_id,
        main.usage_date,
        main.overdrawn_amount,
        main.days_overdrawn,
        main.interest_charged,
        main.resolved_date,
        account.product_id,
        account.branch_id,
        account_currency.currency_code as currency_code
    from {{ source('acct', 'overdraft_usage') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('acct', 'account') }} as account_currency
        on main.account_id = account_currency.account_id
),

in_cad as (
    select
        design.*,
        {{ to_cad('overdrawn_amount', 'currency_code', 'usage_date') }} as overdrawn_amount_cad
    from design
)

select
    in_cad.*,
    -- A flag indicating whether the overdraft event incurred significant interest charges (greater than $0.50), useful for identifying costly or prolonged incidents.
    CASE WHEN interest_charged > 0.5 THEN TRUE ELSE FALSE END as is_high_interest_event,
    -- A categorical grouping of the overdraft amount into small, medium, or large buckets to simplify segmentation analysis without needing external thresholds.
    CASE WHEN overdrawn_amount_cad < 100 THEN 'small' WHEN overdrawn_amount_cad < 500 THEN 'medium' ELSE 'large' END as overdrawn_amount_category
from in_cad
