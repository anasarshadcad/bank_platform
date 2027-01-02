-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["beneficiary_id"], "unique": True}]) }}

with design as (
    select
        main.beneficiary_id,
        main.customer_id,
        main.account_id,
        main.relationship,
        main.share_percent,
        main.is_active,
        account.product_id,
        account.branch_id,
        customer.home_branch_id
    from {{ source('cust', 'beneficiary') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
)

select
    design.*,
    -- Categorizes the beneficiary into high-level family groups to simplify estate planning reports and risk assessments without needing complex nested logic.
    CASE WHEN relationship IN ('Spouse', 'Child') THEN 'Immediate_Family' WHEN relationship = 'Parent' THEN 'Extended_Family' ELSE 'Other_Relative' END as relationship_group
from design
