-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["bill_payment_id"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.bill_payment_id,
        main.transaction_id,
        main.transaction_date,
        main.payee_id,
        main.scheduled_date,
        main.confirmation_number,
        main.payment_status,
        payee.customer_id,
        transaction.account_id,
        transaction.atm_id,
        transaction.branch_id
    from {{ source('txn', 'bill_payment') }} as main
    left join {{ source('txn', 'payee') }} as payee
        on main.payee_id = payee.payee_id
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
)

select
    design.*,
    -- A boolean flag indicating whether the bill payment attempt failed, useful for filtering error reports.
    CASE WHEN payment_status = 'FAILED' THEN TRUE ELSE FALSE END as is_failed
from design
