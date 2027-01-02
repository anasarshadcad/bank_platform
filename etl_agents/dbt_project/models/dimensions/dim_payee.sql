-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["payee_id"], "unique": True}]) }}

with design as (
    select
        main.payee_id,
        main.customer_id,
        main.payee_type,
        main.payee_institution,
        main.is_active,
        customer.home_branch_id
    from {{ source('txn', 'payee') }} as main
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
)

select
    design.*,
    -- A flag indicating if the payee is a utility or service provider (e.g., Hydro, Internet) rather than an individual or business.
    CASE WHEN payee_type = 'BILLER' THEN TRUE ELSE FALSE END as is_bill,
    -- A flag indicating if the payee is located at a Canadian financial institution, distinguishing domestic transfers from international ones.
    CASE WHEN payee_institution IN ('Crown Bank of Canada', 'Maple Trust', 'Lakeshore Bank', 'Northern Credit Union') THEN TRUE ELSE FALSE END as is_domestic,
    -- A high-level category grouping payees into Utilities/Services, Personal Remittances, or Business Payments for reporting summaries.
    CASE WHEN payee_type = 'BILLER' THEN 'Utilities & Services' WHEN payee_type = 'PERSON' THEN 'Personal Remittance' ELSE 'Business Payments' END as payee_category_group
from design
