-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["loan_payment_id"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.loan_payment_id,
        main.loan_account_id,
        main.schedule_id,
        main.transaction_id,
        main.transaction_date,
        main.payment_date,
        main.amount_paid,
        main.principal_paid,
        main.interest_paid,
        main.late_fee_paid,
        main.payment_type,
        loan_account.customer_id,
        loan_account.product_id,
        loan_account.account_id
    from {{ source('loan', 'loan_payment') }} as main
    left join {{ source('loan', 'loan_account') }} as loan_account
        on main.loan_account_id = loan_account.loan_account_id
)

select
    design.*,
    -- A boolean flag indicating whether the payment included a late fee, useful for filtering delinquent transactions.
    late_fee_paid > 0 as is_late,
    -- Categorizes the payment into 'FULL_SETTLEMENT' for payoff transactions or 'STANDARD' for regular payments to simplify portfolio analysis.
    CASE WHEN payment_type = 'PAYOFF' THEN 'FULL_SETTLEMENT' ELSE 'STANDARD' END as payment_type_category,
    -- Calculates the proportion of fees relative to the principal and interest paid, helping analysts identify high-fee periods or accounts.
    CASE WHEN (principal_paid + interest_paid) > 0 THEN CAST(late_fee_paid AS DECIMAL) / NULLIF(principal_paid + interest_paid, 0) ELSE 0 END as fee_ratio
from design
