-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["action_id"], "unique": True}, {"columns": ["action_at"]}]) }}

with design as (
    select
        main.action_id,
        main.fraud_case_id,
        main.action_type,
        main.action_at,
        employee.employee_number,
        employee.branch_id,
        employee.job_title,
        employee.role_type,
        fraud_case.customer_id
    from {{ source('risk', 'fraud_case_action') }} as main
    left join {{ source('ops', 'employee') }} as employee
        on main.employee_id = employee.employee_id
    left join {{ source('risk', 'fraud_case') }} as fraud_case
        on main.fraud_case_id = fraud_case.fraud_case_id
)

select
    design.*,
    -- A flag indicating if the action represents a critical escalation (freezing assets or blocking cards) rather than routine monitoring or closure.
    CASE WHEN action_type IN ('ACCOUNT_FROZEN', 'CARD_BLOCKED') THEN TRUE ELSE FALSE END as is_escalation_event,
    -- Categorizes the operational response into severity tiers (High, Medium, Low) to help analysts quickly filter for critical incidents versus routine case closures.
    CASE WHEN action_type IN ('ACCOUNT_FROZEN', 'CARD_BLOCKED') THEN 'HIGH' WHEN action_type = 'CLOSED' THEN 'LOW' ELSE 'MEDIUM' END as action_severity_group
from design
