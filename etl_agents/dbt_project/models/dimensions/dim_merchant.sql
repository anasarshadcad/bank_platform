-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["merchant_id"], "unique": True}]) }}

with design as (
    select
        main.merchant_id,
        main.merchant_name,
        main.mcc_code,
        city.city_name,
        city.postal_prefix,
        city.latitude,
        city.longitude,
        province.country_code as province_country_code,
        province.province_code,
        province.province_name,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned,
        merchant_category.mcc_description,
        merchant_category.category_group,
        merchant_category.is_high_risk as merchant_category_is_high_risk
    from {{ source('txn', 'merchant') }} as main
    left join {{ source('ref', 'city') }} as city
        on main.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as country
        on province.country_code = country.country_code
    left join {{ source('ref', 'merchant_category') }} as merchant_category
        on main.mcc_code = merchant_category.mcc_code
)

select
    design.*,
    -- A boolean flag indicating if the merchant is located in Canada, used to filter domestic transactions from international ones.
    province_country_code = 'CA' as is_ca_merchant,
    -- A numeric risk score (0-2) combining country-level sanctions, country-level high-risk status, and merchant-category high-risk flags to prioritize monitoring.
    CASE WHEN country_is_high_risk OR merchant_category_is_high_risk THEN 2 WHEN is_sanctioned THEN 1 ELSE 0 END as category_risk_score
from design
