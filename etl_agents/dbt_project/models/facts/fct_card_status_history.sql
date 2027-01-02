-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["history_id"], "unique": True}, {"columns": ["changed_at"]}]) }}

with design as (
    select
        main.history_id,
        main.card_id,
        main.old_status,
        main.new_status,
        main.changed_at,
        card.account_id,
        card.customer_id,
        card.product_id,
        employee.employee_number,
        employee.job_title,
        employee.role_type,
        employee.hire_date,
        employee.termination_date,
        employee.is_active as employee_is_active
    from {{ source('card', 'card_status_history') }} as main
    left join {{ source('card', 'card') }} as card
        on main.card_id = card.card_id
    left join {{ source('ops', 'employee') }} as employee
        on main.changed_by_employee_id = employee.employee_id
)

select
    design.*,
    -- Categorizes the event as an 'ACTIVATION' if the card moved to ACTIVE status, otherwise 'OTHER_CHANGE', helping analysts filter for new active cards versus administrative updates.
    CASE WHEN new_status = 'ACTIVE' THEN 'ACTIVATION' ELSE 'OTHER_CHANGE' END as status_change_type
from design
