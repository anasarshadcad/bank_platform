-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["schedule_id"], "unique": True}, {"columns": ["due_date"]}]) }}

with design as (
    select
        main.schedule_id,
        main.loan_account_id,
        main.installment_number,
        main.due_date,
        main.principal_due,
        main.interest_due,
        main.total_due,
        main.principal_balance_after,
        main.installment_status,
        loan_account.customer_id,
        loan_account.product_id,
        loan_account.account_id
    from {{ source('loan', 'loan_schedule') }} as main
    left join {{ source('loan', 'loan_account') }} as loan_account
        on main.loan_account_id = loan_account.loan_account_id
)

select
    design.*,
    -- A flag indicating if the payment is currently scheduled (not yet paid or waived), useful for filtering active upcoming obligations.
    CASE WHEN installment_status = 'SCHEDULED' THEN TRUE ELSE FALSE END as is_current_installment,
    -- Categorizes the size of the principal portion into small, medium, or large groups to analyze payment distribution patterns.
    CASE WHEN principal_due > 1000 THEN 'large' WHEN principal_due > 250 THEN 'medium' ELSE 'small' END as payment_type_group,
    -- The percentage of the total due amount that represents interest, helping analysts quickly identify high-interest periods or loan types.
    ROUND((CAST(interest_due AS DECIMAL) / NULLIF(total_due, 0)) * 100, 2) as interest_share_pct
from design
