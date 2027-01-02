-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["branch_id"], "unique": True}]) }}

with design as (
    select
        main.branch_id,
        main.branch_code,
        main.branch_name,
        main.open_date,
        main.branch_status,
        city.city_name,
        city.postal_prefix,
        city.latitude,
        city.longitude,
        province.country_code as province_country_code,
        province.province_code,
        province.province_name,
        province_country.country_name as province_country_name,
        region.region_code,
        region.region_name,
        region.country_code as region_country_code,
        region.region_level
    from {{ source('ops', 'branch') }} as main
    left join {{ source('ref', 'city') }} as city
        on main.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as province_country
        on province.country_code = province_country.country_code
    left join {{ source('ops', 'region') }} as region
        on main.region_id = region.region_id
)

select
    design.*
from design
