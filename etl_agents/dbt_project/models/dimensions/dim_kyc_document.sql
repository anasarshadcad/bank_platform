-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["kyc_document_id"], "unique": True}]) }}

with design as (
    select
        main.kyc_document_id,
        main.customer_id,
        main.issuing_country_code,
        main.issue_date,
        main.expiry_date,
        main.submitted_at,
        customer.home_branch_id,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned,
        kyc_document_type.type_code as kyc_document_type_code,
        kyc_document_type.type_name as kyc_document_type_name,
        kyc_document_type.document_purpose,
        kyc_document_type.applies_to as kyc_document_type_applies_to,
        kyc_document_type.has_expiry,
        kyc_document_type.is_active as kyc_document_type_is_active
    from {{ source('cust', 'kyc_document') }} as main
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('ref', 'country') }} as country
        on main.issuing_country_code = country.country_code
    left join {{ source('ref', 'kyc_document_type') }} as kyc_document_type
        on main.kyc_document_type_id = kyc_document_type.kyc_document_type_id
)

select
    design.*
from design
