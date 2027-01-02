-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["recon_id"], "unique": True}, {"columns": ["recon_date"]}]) }}

with design as (
    select
        main.recon_id,
        main.branch_id,
        main.recon_date,
        main.opening_cash,
        main.cash_in,
        main.cash_out,
        main.expected_closing_cash,
        main.actual_closing_cash,
        main.variance_amount,
        main.recon_status,
        employee.employee_number,
        employee.job_title,
        employee.is_active as employee_is_active
    from {{ source('ops', 'teller_drawer_recon') }} as main
    left join {{ source('ops', 'employee') }} as employee
        on main.employee_id = employee.employee_id
)

select
    design.*,
    -- The closing cash variance expressed as a percentage of the expected balance, useful for identifying significant relative discrepancies regardless of absolute dollar amount.
    CASE WHEN expected_closing_cash = 0 THEN 0 ELSE (CAST(variance_amount AS DECIMAL) / NULLIF(expected_closing_cash, 0)) * 100 END as variance_pct,
    -- A flag indicating whether the absolute cash variance exceeds $50, a common threshold for triggering immediate supervisor review or fraud investigation protocols.
    CASE WHEN ABS(variance_amount) > 50 THEN 'true' ELSE 'false' END as is_significant_variance,
    -- A categorical grouping of reconciliation outcomes that simplifies reporting by distinguishing between perfectly balanced drawers, those with resolved issues, and those currently pending resolution.
    CASE WHEN recon_status = 'BALANCED' THEN 'balanced' WHEN recon_status = 'RESOLVED' THEN 'resolved_variance' ELSE 'pending_variance' END as recon_outcome_group
from design
