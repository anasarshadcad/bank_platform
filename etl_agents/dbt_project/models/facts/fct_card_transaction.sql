-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["card_transaction_id", "authorization_date"], "unique": True}, {"columns": ["authorization_date"]}]) }}

with design as (
    select
        main.card_transaction_id,
        main.authorization_date,
        main.card_id,
        main.merchant_id,
        main.transaction_id,
        main.transaction_date,
        main.amount,
        main.currency_code,
        main.original_amount,
        main.original_currency_code,
        main.entry_mode,
        main.is_international,
        main.is_online,
        main.auth_status,
        main.decline_reason,
        main.authorized_at,
        main.settled_at,
        card.account_id,
        card.customer_id,
        card.product_id,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        original_currency.currency_name as original_currency_name,
        original_currency.symbol as original_currency_symbol,
        original_currency.decimal_places as original_currency_decimal_places,
        original_currency.is_active as original_currency_is_active,
        city.city_name,
        city.postal_prefix,
        city.latitude,
        city.longitude,
        province.country_code as province_country_code,
        province.province_code,
        province.province_name,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned,
        transaction.atm_id,
        transaction.branch_id
    from {{ source('card', 'card_transaction') }} as main
    left join {{ source('card', 'card') }} as card
        on main.card_id = card.card_id
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('ref', 'currency') }} as original_currency
        on main.original_currency_code = original_currency.currency_code
    left join {{ source('ref', 'city') }} as city
        on main.terminal_city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as country
        on province.country_code = country.country_code
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
),

in_cad as (
    select
        design.*,
        {{ to_cad('original_amount', 'original_currency_code', 'authorization_date') }} as original_amount_cad
    from design
)

select
    in_cad.*,
    -- A flag indicating if the transaction was declined due to suspected fraud, useful for filtering high-risk events in dashboards.
    CASE WHEN decline_reason = 'SUSPECTED_FRAUD' THEN TRUE ELSE FALSE END as is_fraud_alert,
    -- Groups specific decline reasons into broader operational categories (liquidity, limits, policy) to simplify trend analysis on rejection causes.
    CASE WHEN decline_reason = 'INSUFFICIENT_FUNDS' THEN 'liquidity' WHEN decline_reason = 'LIMIT_EXCEEDED' THEN 'limits' WHEN decline_reason = 'DO_NOT_HONOR' THEN 'policy' ELSE 'other' END as decline_category
from in_cad
