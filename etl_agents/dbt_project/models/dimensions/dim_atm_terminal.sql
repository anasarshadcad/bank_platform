-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["atm_id"], "unique": True}]) }}

with design as (
    select
        main.atm_id,
        main.terminal_code,
        main.branch_id,
        main.location_description,
        main.install_date,
        main.atm_status,
        main.is_cash_deposit_enabled,
        city.city_name,
        city.postal_prefix,
        city.latitude,
        city.longitude,
        province.country_code as province_country_code,
        province.province_code,
        province.province_name,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk
    from {{ source('ops', 'atm_terminal') }} as main
    left join {{ source('ref', 'city') }} as city
        on main.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as country
        on province.country_code = country.country_code
)

select
    design.*,
    -- A boolean flag indicating if the terminal is currently active and accepting transactions, derived directly from the atm_status column.
    atm_status = 'ACTIVE' as is_operational,
    -- A categorical risk grouping for the terminal based on whether it is in a high-risk country, located in a high-traffic public area, or a standard low-risk location.
    CASE WHEN country_is_high_risk THEN 'high' WHEN location_description IN ('Transit station', 'University campus') THEN 'medium' ELSE 'low' END as location_risk_group
from design
