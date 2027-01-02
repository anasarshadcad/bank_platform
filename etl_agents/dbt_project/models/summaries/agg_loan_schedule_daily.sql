-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{'columns': ['summary_date']}]) }}

select
    due_date as summary_date,
    payment_type_group,
    count(*) as row_count,
    -- Sum of principal_due, only where is_current_installment is true.
    coalesce(sum(principal_due) filter (where is_current_installment::text = 'true'), 0) as total_principal_due_current_installment,
    -- Sum of interest_due, only where is_current_installment is true.
    coalesce(sum(interest_due) filter (where is_current_installment::text = 'true'), 0) as total_interest_due_current_installment,
    -- Number of different loan_account_id, only where installment_status is PAID.
    count(distinct loan_account_id) filter (where installment_status::text = 'PAID') as distinct_loan_account_paid,
    -- Average of principal_balance_after, only where is_current_installment is true.
    round(avg(principal_balance_after) filter (where is_current_installment::text = 'true'), 2) as avg_principal_balance_after_current_installment
from {{ ref('fct_loan_schedule') }}
where due_date is not null
group by 1, 2
