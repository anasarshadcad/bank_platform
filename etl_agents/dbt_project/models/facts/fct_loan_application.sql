-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["application_id"], "unique": True}, {"columns": ["submitted_at"]}]) }}

with design as (
    select
        main.application_id,
        main.application_number,
        main.customer_id,
        main.product_id,
        main.branch_id,
        main.requested_amount,
        main.requested_term_months,
        main.purpose,
        main.application_status,
        main.submitted_at,
        main.decision_at,
        main.approved_amount,
        main.approved_rate,
        channel.channel_code,
        channel.channel_name,
        customer.home_branch_id,
        employee.employee_number,
        employee.job_title
    from {{ source('loan', 'loan_application') }} as main
    left join {{ source('ref', 'channel') }} as channel
        on main.channel_id = channel.channel_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('ops', 'employee') }} as employee
        on main.decided_by_employee_id = employee.employee_id
)

select
    design.*,
    -- The time elapsed in hours between when the application was submitted and when a decision was made, useful for analyzing processing speed by channel or employee.
    CAST(EXTRACT(EPOCH FROM (decision_at - submitted_at)) AS DECIMAL) / 3600 as application_duration_hours,
    -- A flag indicating whether the requested loan amount is considered high value (>= $100,000), which often triggers different risk assessment workflows or executive reporting.
    CASE WHEN requested_amount >= 100000 THEN TRUE ELSE FALSE END as is_high_value_application,
    -- An estimated monthly payment derived from the approved amount and term, assuming a simplified amortization context; note this is a rough proxy for affordability analysis rather than a precise financial calculation.
    CASE WHEN approved_amount > 0 THEN ROUND(CAST(approved_amount AS DECIMAL) / NULLIF(requested_term_months * 2500, 0), 2) ELSE NULL END as loan_to_income_ratio_estimate
from design
