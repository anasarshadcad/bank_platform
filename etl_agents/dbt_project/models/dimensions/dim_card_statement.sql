-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["statement_id"], "unique": True}]) }}

with design as (
    select
        main.statement_id,
        main.card_id,
        main.period_end,
        main.statement_date,
        main.previous_balance,
        main.purchases_total,
        main.payments_total,
        main.fees_total,
        main.interest_total,
        main.closing_balance,
        main.minimum_due,
        main.credit_limit,
        main.payment_status,
        card.account_id,
        card.customer_id,
        card.product_id
    from {{ source('card', 'card_statement') }} as main
    left join {{ source('card', 'card') }} as card
        on main.card_id = card.card_id
)

select
    design.*,
    -- A boolean flag indicating if the statement period is overdue, useful for filtering high-risk accounts in reports.
    CASE WHEN payment_status = 'OVERDUE' THEN TRUE ELSE FALSE END as is_overdue,
    -- The credit utilization percentage (expressed as a decimal), calculated as the closing balance divided by the credit limit, essential for risk scoring.
    CAST(closing_balance AS DECIMAL) / NULLIF(credit_limit, 0) as utilization_ratio,
    -- The ratio of payments made to the closing balance, indicating how much of the outstanding debt was cleared during this cycle.
    CAST(payments_total AS DECIMAL) / NULLIF(closing_balance, 0) as payment_coverage
from design
