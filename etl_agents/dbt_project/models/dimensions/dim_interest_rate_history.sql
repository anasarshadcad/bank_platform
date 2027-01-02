-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["rate_id"], "unique": True}]) }}

with design as (
    select
        main.rate_id,
        main.product_id,
        main.rate_type,
        main.annual_rate,
        main.tier_min_balance,
        main.tier_max_balance,
        main.valid_from,
        main.valid_to,
        main.is_current
    from {{ source('acct', 'interest_rate_history') }} as main
)

select
    design.*,
    -- Categorizes the interest rate into low, medium, or high groups to simplify filtering for product pricing reports.
    CASE WHEN annual_rate < 1.0 THEN 'low' WHEN annual_rate < 5.0 THEN 'medium' ELSE 'high' END as rate_category,
    -- Calculates the monetary width of the balance tier range to identify if a pricing rule applies to a narrow or broad segment of customers.
    COALESCE(tier_max_balance - tier_min_balance, 0) as tier_width
from design
