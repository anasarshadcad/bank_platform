-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["card_payment_id"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.card_payment_id,
        main.card_statement_id,
        main.transaction_id,
        main.transaction_date,
        main.amount,
        main.payment_date,
        main.payment_type,
        card_statement.card_id,
        transaction.account_id,
        transaction.atm_id,
        transaction.branch_id
    from {{ source('card', 'card_payment') }} as main
    left join {{ source('card', 'card_statement') }} as card_statement
        on main.card_statement_id = card_statement.statement_id
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
)

select
    design.*,
    -- A boolean flag indicating whether the payment cleared the entire outstanding balance, useful for filtering complete payoff events.
    payment_type = 'FULL' as is_full_payment,
    -- Categorizes the payment size into small, medium, or large groups to help analysts quickly assess transaction volume distribution.
    CASE WHEN amount < 50 THEN 'small' WHEN amount < 200 THEN 'medium' ELSE 'large' END as payment_category,
    -- A boolean flag identifying payments made automatically by the system, distinct from manual full, partial, or minimum payments.
    payment_type = 'AUTO_PAY' as is_auto_pay
from design
