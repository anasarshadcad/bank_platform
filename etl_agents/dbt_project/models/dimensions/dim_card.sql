-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["card_id"], "unique": True}]) }}

with design as (
    select
        main.card_id,
        main.card_last4,
        main.account_id,
        main.customer_id,
        main.product_id,
        main.card_type,
        main.card_network,
        main.card_status,
        main.issued_date,
        main.activated_date,
        main.expiry_date,
        main.credit_limit,
        main.replaced_card_id,
        account.branch_id,
        customer.home_branch_id
    from {{ source('card', 'card') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
)

select
    design.*,
    -- The number of days between when the card was issued and when it was first activated by the customer; a value of zero indicates immediate activation.
    issued_date - activated_date as days_since_activation,
    -- A flag indicating whether the card was activated within one week of issuance, which is a common metric for tracking new customer onboarding success.
    CASE WHEN (issued_date - activated_date) <= 7 THEN 'yes' ELSE 'no' END as is_new_issuance,
    -- Categorizes the card into a risk or marketing segment (small, medium, large) based on the credit limit snapshot to simplify cohort analysis.
    CASE WHEN credit_limit < 1000 THEN 'small' WHEN credit_limit < 5000 THEN 'medium' ELSE 'large' END as credit_limit_tier
from design
