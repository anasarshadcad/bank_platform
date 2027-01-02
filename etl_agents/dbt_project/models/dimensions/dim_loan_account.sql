-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["loan_account_id"], "unique": True}]) }}

with design as (
    select
        main.loan_account_id,
        main.loan_number,
        main.application_id,
        main.customer_id,
        main.product_id,
        main.account_id,
        main.principal_amount,
        main.interest_rate,
        main.rate_type,
        main.term_months,
        main.payment_frequency,
        main.disbursement_date,
        main.first_payment_date,
        main.maturity_date,
        main.outstanding_principal,
        main.loan_status,
        account.branch_id,
        customer.home_branch_id,
        collateral.collateral_type,
        collateral.appraised_value,
        collateral.appraisal_date,
        collateral.lien_registered,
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
        country.is_sanctioned
    from {{ source('loan', 'loan_account') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
    left join {{ source('loan', 'collateral') }} as collateral
        on main.loan_account_id = collateral.loan_account_id
    left join {{ source('ref', 'city') }} as city
        on collateral.city_id = city.city_id
    left join {{ source('ref', 'province') }} as province
        on city.province_id = province.province_id
    left join {{ source('ref', 'country') }} as country
        on province.country_code = country.country_code
)

select
    design.*,
    -- The ratio of the current principal balance to the collateral's appraised value, used to assess loan-to-value risk exposure.
    CASE WHEN appraised_value > 0 THEN CAST(principal_amount AS DECIMAL) / NULLIF(appraised_value, 0) ELSE NULL END as loan_to_value_ratio,
    -- A simplified estimate of the monthly interest-only payment component based on the current principal and annual interest rate.
    CAST(principal_amount * (interest_rate / 12) AS DECIMAL) / 100 as estimated_monthly_payment
from design
