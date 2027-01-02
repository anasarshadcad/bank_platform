-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["delinquency_id"], "unique": True}, {"columns": ["detected_date"]}]) }}

with design as (
    select
        main.delinquency_id,
        main.loan_account_id,
        main.schedule_id,
        main.days_past_due,
        main.overdue_amount,
        main.delinquency_bucket,
        main.is_npa,
        main.late_fee_charged,
        main.detected_date,
        main.resolved_date,
        loan_account.customer_id,
        loan_account.product_id
    from {{ source('loan', 'loan_delinquency') }} as main
    left join {{ source('loan', 'loan_account') }} as loan_account
        on main.loan_account_id = loan_account.loan_account_id
)

select
    design.*,
    -- The total financial exposure for this delinquency event, combining the principal overdue balance and any associated late fees charged.
    overdue_amount + late_fee_charged as total_overdue_with_fees
from design
