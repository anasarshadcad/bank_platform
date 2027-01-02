-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["credit_check_id"], "unique": True}, {"columns": ["checked_at"]}]) }}

with design as (
    select
        main.credit_check_id,
        main.application_id,
        main.bureau_name,
        main.credit_score,
        main.debt_to_income_ratio,
        main.total_existing_debt,
        main.verified_annual_income,
        main.risk_grade,
        main.checked_at,
        loan_application.customer_id,
        loan_application.product_id,
        loan_application.branch_id
    from {{ source('loan', 'credit_check') }} as main
    left join {{ source('loan', 'loan_application') }} as loan_application
        on main.application_id = loan_application.application_id
)

select
    design.*,
    -- A boolean flag indicating if the applicant has a high debt-to-income ratio (greater than 4.0), which is a common threshold for rejecting loan applications in Canadian retail banking.
    CASE WHEN debt_to_income_ratio > 4.0 THEN TRUE ELSE FALSE END as is_high_debt_risk,
    -- Categorizes the raw credit score into standard industry bands (excellent, good, fair, poor) to simplify reporting and risk segmentation for analysts.
    CASE WHEN credit_score >= 750 THEN 'excellent' WHEN credit_score >= 650 THEN 'good' WHEN credit_score >= 580 THEN 'fair' ELSE 'poor' END as credit_score_band,
    -- Calculates the ratio of annual verified income to total monthly existing debt obligations, providing a normalized metric to assess repayment capacity independent of raw debt amounts.
    CAST(verified_annual_income AS DECIMAL) / NULLIF(total_existing_debt * 12.0, 0) as income_debt_coverage_ratio
from design
