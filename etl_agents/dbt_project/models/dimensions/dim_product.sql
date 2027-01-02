-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["product_id"], "unique": True}]) }}

with design as (
    select
        main.product_id,
        main.product_code,
        main.product_name,
        main.product_category,
        main.product_type,
        main.currency_code,
        main.default_monthly_fee,
        main.is_active,
        currency.currency_name,
        currency.symbol as currency_symbol
    from {{ source('ref', 'product') }} as main
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
)

select
    design.*,
    -- A boolean flag indicating whether the product has a non-zero monthly fee, useful for filtering products that incur recurring costs.
    default_monthly_fee > 0 as is_fees_applicable,
    -- Categorizes the product's monthly fee into low, medium, or high tiers to simplify portfolio cost analysis.
    CASE WHEN default_monthly_fee <= 5 THEN 'low' WHEN default_monthly_fee <= 10 THEN 'medium' ELSE 'high' END as fee_tier_group,
    -- A boolean flag identifying products denominated in Canadian Dollars, which is the primary reporting currency for domestic retail banking metrics.
    currency_code = 'CAD' as is_domestic_currency
from design
