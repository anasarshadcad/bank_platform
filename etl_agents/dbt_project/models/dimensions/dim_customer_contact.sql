-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["contact_id"], "unique": True}]) }}

with design as (
    select
        main.contact_id,
        main.customer_id,
        main.contact_type,
        main.is_primary,
        main.is_verified,
        main.valid_from,
        customer.home_branch_id
    from {{ source('cust', 'customer_contact') }} as main
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
)

select
    design.*,
    -- A flag indicating the contact method is currently the primary one and has been verified by the bank.
    is_primary AND is_verified as is_active_primary_verified,
    -- The number of days since the contact method became valid, used to identify recently added or updated contact details.
    EXTRACT(DAY FROM valid_from) as contact_age_days
from design
