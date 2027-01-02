-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["watchlist_id"], "unique": True}]) }}

with design as (
    select
        main.watchlist_id,
        main.list_name,
        main.list_source_id,
        main.entity_type,
        main.country_code,
        main.listed_date,
        main.delisted_date,
        main.is_active,
        country.iso3_code,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned
    from {{ source('aml', 'watchlist') }} as main
    left join {{ source('ref', 'country') }} as country
        on main.country_code = country.country_code
)

select
    design.*,
    -- A flag indicating if the entity is both officially sanctioned and located in a high-risk jurisdiction, useful for prioritizing enhanced due diligence.
    is_sanctioned AND country_is_high_risk as is_sanctioned_entity
from design
