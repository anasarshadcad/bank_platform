-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["verification_id"], "unique": True}, {"columns": ["verified_at"]}]) }}

with design as (
    select
        main.verification_id,
        main.kyc_document_id,
        main.verification_status,
        main.verification_method,
        main.verified_at,
        kyc_document.customer_id,
        employee.employee_number,
        employee.branch_id,
        employee.job_title,
        employee.hire_date
    from {{ source('cust', 'kyc_verification') }} as main
    left join {{ source('cust', 'kyc_document') }} as kyc_document
        on main.kyc_document_id = kyc_document.kyc_document_id
    left join {{ source('ops', 'employee') }} as employee
        on main.verified_by_employee_id = employee.employee_id
)

select
    design.*,
    -- A flag indicating whether the document was successfully verified automatically, useful for measuring automation success rates.
    CASE WHEN verification_method = 'AUTOMATED' AND verification_status = 'APPROVED' THEN TRUE ELSE FALSE END as is_automated_approval,
    -- The number of days between the employee's hire date and the verification timestamp, used to analyze performance trends for new vs. senior staff.
    CAST(EXTRACT(EPOCH FROM (verified_at - hire_date)) AS DECIMAL) / 86400 as days_since_hire
from design
