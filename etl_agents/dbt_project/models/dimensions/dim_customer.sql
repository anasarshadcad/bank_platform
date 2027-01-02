-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["customer_id"], "unique": True}]) }}

with design as (
    select
        main.customer_id,
        main.customer_number,
        main.customer_type,
        main.home_branch_id,
        main.customer_status,
        main.onboarding_date,
        channel.channel_code,
        channel.channel_name,
        customer_segment.segment_code,
        customer_segment.segment_name,
        pep_flag.pep_type,
        pep_flag.country_code as pep_flag_country_code,
        pep_flag.flagged_date,
        pep_flag_country.iso3_code as pep_flag_country_iso3_code,
        pep_flag_country.country_name as pep_flag_country_name,
        pep_flag_country.is_high_risk as pep_flag_country_is_high_risk,
        city.city_name,
        city.postal_prefix,
        city.longitude,
        province.country_code as province_country_code,
        province.province_name,
        customer_business.incorporation_country_code,
        customer_business.business_type,
        customer_business.industry_code,
        customer_business.annual_revenue_band,
        customer_individual.citizenship_country_code,
        customer_individual.occupation,
        customer_individual.employment_status,
        customer_individual.annual_income_band,
        customer_individual.is_student,
        customer_individual_country.iso3_code as customer_individual_country_iso3_code,
        customer_individual_country.country_name as customer_individual_country_name,
        customer_risk_rating.risk_rating,
        customer_risk_rating.risk_score,
        customer_risk_rating.valid_from as customer_risk_rating_valid_from,
        rm_assignment.assigned_from as rm_assignment_assigned_from,
        rm_assignment.assigned_to as rm_assignment_assigned_to,
        rm_assignment_employee.employee_number as rm_assignment_employee_number,
        rm_assignment_employee.job_title as rm_assignment_employee_job_title
    from {{ source('cust', 'customer') }} as main
    left join {{ source('ref', 'channel') }} as channel
        on main.onboarding_channel_id = channel.channel_id
    left join {{ source('ref', 'customer_segment') }} as customer_segment
        on main.segment_id = customer_segment.segment_id
    left join {{ source('aml', 'pep_flag') }} as pep_flag
        on main.customer_id = pep_flag.customer_id
        and pep_flag.is_current::text = 'true'
    left join {{ source('ref', 'country') }} as pep_flag_country
        on pep_flag.country_code = pep_flag_country.country_code
    left join {{ source('cust', 'customer_address') }} as customer_address
        on main.customer_id = customer_address.customer_id
        and customer_address.is_current::text = 'true'
        and customer_address.address_type::text <> 'MAILING'
    left join {{ source('ref', 'city') }} as city
        on customer_address.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('cust', 'customer_business') }} as customer_business
        on main.customer_id = customer_business.customer_id
    left join {{ source('cust', 'customer_individual') }} as customer_individual
        on main.customer_id = customer_individual.customer_id
    left join {{ source('ref', 'country') }} as customer_individual_country
        on customer_individual.citizenship_country_code = customer_individual_country.country_code
    left join {{ source('cust', 'customer_risk_rating') }} as customer_risk_rating
        on main.customer_id = customer_risk_rating.customer_id
        and customer_risk_rating.is_current::text = 'true'
    left join {{ source('ops', 'rm_assignment') }} as rm_assignment
        on main.customer_id = rm_assignment.customer_id
        and rm_assignment.is_current::text = 'true'
    left join {{ source('ops', 'employee') }} as rm_assignment_employee
        on rm_assignment.employee_id = rm_assignment_employee.employee_id
)

select
    design.*,
    -- A categorical grouping of the customer's risk profile based on their numeric risk score, simplifying segmentation logic for analysts.
    CASE WHEN risk_score < 20 THEN 'LOW' WHEN risk_score < 45 THEN 'MEDIUM' ELSE 'HIGH' END as risk_tier_group
from design
