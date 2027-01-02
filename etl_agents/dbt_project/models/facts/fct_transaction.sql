-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["transaction_id", "transaction_date"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.transaction_id,
        main.transaction_date,
        main.account_id,
        main.amount,
        main.currency_code,
        main.direction,
        main.transaction_status,
        main.initiated_at,
        main.posted_at,
        main.balance_after,
        main.atm_id,
        main.branch_id,
        account.product_id,
        channel.channel_code,
        channel.channel_name,
        currency.currency_name,
        currency.symbol as currency_symbol,
        transaction_type.type_code as transaction_type_code,
        transaction_type.type_name as transaction_type_name,
        transaction_type.type_category,
        transaction_type.direction as transaction_type_direction,
        transaction_type.is_cash
    from {{ source('txn', 'transaction') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('ref', 'channel') }} as channel
        on main.channel_id = channel.channel_id
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('ref', 'transaction_type') }} as transaction_type
        on main.transaction_type_id = transaction_type.transaction_type_id
),

in_cad as (
    select
        design.*,
        {{ to_cad('amount', 'currency_code', 'transaction_date') }} as amount_cad,
        {{ to_cad('balance_after', 'currency_code', 'transaction_date') }} as balance_after_cad
    from design
)

select
    in_cad.*,
    -- A boolean flag indicating whether the transaction failed, useful for filtering out unsuccessful events in revenue or volume reports.
    CASE WHEN transaction_status = 'FAILED' THEN TRUE ELSE FALSE END as is_failed,
    -- The processing time in seconds between when the transaction was initiated and when it was posted, helping to identify slow or stuck transactions.
    CAST(EXTRACT(EPOCH FROM (posted_at - initiated_at)) AS INT) as time_to_post_seconds,
    -- A flag identifying domestic Canadian debit transactions, which are the primary volume drivers for retail banking revenue analysis.
    CASE WHEN currency_code = 'CAD' AND direction = 'DEBIT' THEN TRUE ELSE FALSE END as is_domestic_cad
from in_cad
