-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["login_event_id", "login_at"], "unique": True}, {"columns": ["login_at"]}]) }}

with design as (
    select
        main.login_event_id,
        main.login_at,
        main.customer_id,
        main.country_code,
        main.login_status,
        main.failure_reason,
        main.is_new_device,
        main.is_new_location,
        channel.channel_code,
        channel.channel_name,
        city.city_name,
        city.postal_prefix,
        city.latitude,
        city.longitude,
        province.province_name,
        province_country.country_name as province_country_name,
        country.country_name,
        country.is_high_risk as country_is_high_risk,
        country.is_sanctioned,
        customer.home_branch_id,
        customer_device.device_type,
        customer_device.os_name,
        customer_device.last_seen_at,
        customer_device.is_trusted
    from {{ source('risk', 'login_event') }} as main
    left join {{ source('ref', 'channel') }} as channel
        on main.channel_id = channel.channel_id
    left join {{ source('ref', 'city') }} as city
        on main.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as province_country
        on province.country_code = province_country.country_code
    left join {{ source('ref', 'country') }} as country
        on main.country_code = country.country_code
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('cust', 'customer_device') }} as customer_device
        on main.device_id = customer_device.device_id
)

select
    design.*,
    -- A flag indicating if the login attempt originates from a high-risk country, sanctioned region, or involves a new device/location combination that typically triggers fraud alerts.
    country_is_high_risk OR is_sanctioned OR is_new_location OR is_new_device as is_high_risk_attempt,
    -- Identifies successful logins from trusted devices and familiar locations, representing low-risk user behavior patterns for analytics.
    login_status = 'SUCCESS' AND is_trusted = TRUE AND NOT is_new_device AND NOT is_new_location as is_trusted_session,
    -- Categorizes the login event into a risk bucket (critical, elevated, standard) based on geographic risk flags and device/location novelty to simplify dashboard filtering.
    CASE WHEN (country_is_high_risk OR is_sanctioned) THEN 'critical' WHEN (is_new_device OR is_new_location) THEN 'elevated' ELSE 'standard' END as risk_score_bucket
from design
