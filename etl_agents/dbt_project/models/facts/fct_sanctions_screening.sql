-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["screening_id"], "unique": True}, {"columns": ["screening_date"]}]) }}

with design as (
    select
        main.screening_id,
        main.customer_id,
        main.watchlist_id,
        main.screening_date,
        main.screening_type,
        main.match_score,
        main.screening_result,
        main.reviewed_at,
        customer.home_branch_id,
        employee.job_title,
        employee.role_type
    from {{ source('aml', 'sanctions_screening') }} as main
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('ops', 'employee') }} as employee
        on main.reviewed_by_employee_id = employee.employee_id
)

select
    design.*,
    -- The number of hours between the initial screening date and when it was reviewed, used to identify bottlenecks in the review process.
    CAST(EXTRACT(EPOCH FROM (reviewed_at - screening_date)) AS DECIMAL) / 3600.0 as review_latency_hours,
    -- A flag indicating whether the screening returned a high-confidence match (score >= 75), which typically requires immediate escalation to senior compliance staff.
    CASE WHEN match_score >= 75 THEN 'true' ELSE 'false' END as is_high_risk_match,
    -- A categorical grouping of the match score into low, medium, or high risk buckets to simplify reporting on screening confidence levels.
    CASE WHEN match_score < 20 THEN 'low' WHEN match_score < 60 THEN 'medium' ELSE 'high' END as match_category
from design
