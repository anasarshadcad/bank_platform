-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["prepayment_id"], "unique": True}, {"columns": ["prepayment_date"]}]) }}

with design as (
    select
        main.prepayment_id,
        main.loan_account_id,
        main.loan_payment_id,
        main.prepayment_type,
        main.prepayment_date,
        main.amount,
        main.penalty_amount,
        main.new_maturity_date,
        main.is_foreclosure,
        loan_account.customer_id,
        loan_account.product_id
    from {{ source('loan', 'loan_prepayment') }} as main
    left join {{ source('loan', 'loan_account') }} as loan_account
        on main.loan_account_id = loan_account.loan_account_id
)

select
    design.*,
    -- The proportion of the total payoff amount that was paid as a penalty, useful for identifying high-fee prepayments.
    CASE WHEN amount > 0 THEN CAST(penalty_amount AS DECIMAL) / NULLIF(amount, 0) ELSE 0 END as penalty_ratio,
    -- A boolean flag indicating whether any penalty fees were applied to this specific prepayment event.
    CASE WHEN penalty_amount > 0 THEN TRUE ELSE FALSE END as is_penalty_charged,
    -- A categorical grouping of the payoff amount into small, medium, or large buckets for segmenting customer behavior.
    CASE WHEN amount < 10000 THEN 'small' WHEN amount < 50000 THEN 'medium' ELSE 'large' END as prepayment_category
from design
