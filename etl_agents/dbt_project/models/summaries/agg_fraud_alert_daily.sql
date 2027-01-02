-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{'columns': ['summary_date']}]) }}

select
    triggered_at::date as summary_date,
    fraud_rule_type,
    count(*) as row_count,
    -- Number of rows, only where alert_status is CONFIRMED.
    count(*) filter (where alert_status::text = 'CONFIRMED') as count_confirmed,
    -- Average of alert_score.
    round(avg(alert_score), 2) as avg_alert_score,
    -- Average of review_latency_hours, only where is_high_severity_confirmed is true.
    round(avg(review_latency_hours) filter (where is_high_severity_confirmed::text = 'true'), 2) as avg_review_latency_hours_high_severity_confirmed
from {{ ref('fct_fraud_alert') }}
where triggered_at is not null
group by 1, 2
