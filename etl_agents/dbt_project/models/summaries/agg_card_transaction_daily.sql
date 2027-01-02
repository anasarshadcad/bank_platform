-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{'columns': ['summary_date']}]) }}

select
    authorization_date as summary_date,
    province_country_code,
    entry_mode,
    count(*) as row_count,
    -- Sum of amount, only where auth_status is APPROVED.
    coalesce(sum(amount) filter (where auth_status::text = 'APPROVED'), 0) as total_amount_approved,
    -- Number of different transaction_id, only where auth_status is APPROVED.
    count(distinct transaction_id) filter (where auth_status::text = 'APPROVED') as distinct_transaction_approved,
    -- Sum of original_amount_cad, only where auth_status is DECLINED.
    coalesce(sum(original_amount_cad) filter (where auth_status::text = 'DECLINED'), 0) as total_original_amount_cad_declined,
    -- Number of different card_transaction_id, only where is_fraud_alert is true.
    count(distinct card_transaction_id) filter (where is_fraud_alert::text = 'true') as distinct_card_transaction_fraud_alert
from {{ ref('fct_card_transaction') }}
where authorization_date is not null
group by 1, 2, 3
