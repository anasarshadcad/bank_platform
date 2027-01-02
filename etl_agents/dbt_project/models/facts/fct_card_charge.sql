-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["charge_id"], "unique": True}, {"columns": ["charge_date"]}]) }}

with design as (
    select
        main.charge_id,
        main.card_statement_id,
        main.charge_type,
        main.amount,
        main.charge_date,
        card_statement.card_id,
        fee_type.fee_code,
        fee_type.fee_name,
        fee_type.fee_category,
        fee_type.calculation_method,
        fee_type.default_amount,
        fee_type.currency_code as fee_type_currency_code,
        currency.currency_name,
        currency.symbol as currency_symbol
    from {{ source('card', 'card_charge') }} as main
    left join {{ source('card', 'card_statement') }} as card_statement
        on main.card_statement_id = card_statement.statement_id
    left join {{ source('ref', 'fee_type') }} as fee_type
        on main.fee_type_id = fee_type.fee_type_id
    left join {{ source('ref', 'currency') }} as currency
        on fee_type.currency_code = currency.currency_code
)

select
    design.*,
    -- A boolean flag distinguishing standard fees from interest charges, useful for separating operational costs from cost of funds in reporting.
    CASE WHEN charge_type = 'FEE' THEN TRUE ELSE FALSE END as is_fee,
    -- Categorizes the charge amount into small, medium, or large groups to help analysts quickly visualize the distribution of charge sizes without complex bucketing logic.
    CASE WHEN amount < 5.00 THEN 'small' WHEN amount < 20.00 THEN 'medium' ELSE 'large' END as amount_group
from design
