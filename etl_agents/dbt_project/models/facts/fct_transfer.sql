-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["transfer_id"], "unique": True}, {"columns": ["debit_transaction_date"]}]) }}

with design as (
    select
        main.transfer_id,
        main.transfer_type,
        main.from_account_id,
        main.to_account_id,
        main.debit_transaction_id,
        main.debit_transaction_date,
        main.credit_transaction_id,
        main.credit_transaction_date,
        main.external_institution,
        main.destination_country_code,
        main.amount,
        main.currency_code,
        main.transfer_status,
        main.initiated_at,
        main.completed_at,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned
    from {{ source('txn', 'transfer') }} as main
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('ref', 'country') }} as country
        on main.destination_country_code = country.country_code
)

select
    design.*,
    -- A flag indicating whether the transfer is cross-border (destination country is not Canada), useful for filtering international transaction reports.
    CASE WHEN destination_country_code <> 'CA' THEN TRUE ELSE FALSE END as is_cross_border,
    -- A composite risk flag set to true if the destination country is marked as high-risk or sanctioned, combining two existing risk indicators.
    CASE WHEN country_is_high_risk OR is_sanctioned THEN TRUE ELSE FALSE END as is_high_risk_exposure
from design
