-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["fx_rate_id"], "unique": True}, {"columns": ["rate_date"]}]) }}

with design as (
    select
        main.fx_rate_id,
        main.from_currency_code,
        main.to_currency_code,
        main.rate_date,
        main.rate,
        from_currency.currency_name as from_currency_name,
        from_currency.symbol as from_currency_symbol,
        to_currency.currency_name as to_currency_name,
        to_currency.symbol as to_currency_symbol,
        to_currency.is_active as to_currency_is_active
    from {{ source('ref', 'fx_rate') }} as main
    left join {{ source('ref', 'currency') }} as from_currency
        on main.from_currency_code = from_currency.currency_code
    left join {{ source('ref', 'currency') }} as to_currency
        on main.to_currency_code = to_currency.currency_code
)

select
    design.*,
    -- A boolean flag identifying if the exchange rate involves the US Dollar, which is often the primary base currency for global reporting and risk analysis.
    from_currency_code = 'USD' OR to_currency_code = 'USD' as is_usd_pair,
    -- A flag indicating if the currency pair involves a major global trading currency (Euro or British Pound) and is not a self-transaction, useful for filtering high-volume liquidity analysis.
    (from_currency_code IN ('EUR', 'GBP') OR to_currency_code IN ('EUR', 'GBP')) AND (from_currency_code <> to_currency_code) as is_major_pair
from design
