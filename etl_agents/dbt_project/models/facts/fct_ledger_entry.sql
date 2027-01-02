-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["ledger_entry_id", "transaction_date"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.ledger_entry_id,
        main.transaction_id,
        main.transaction_date,
        main.entry_seq,
        main.account_id,
        main.entry_type,
        main.amount,
        main.currency_code,
        account.product_id,
        account.branch_id,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        gl_account.gl_code,
        gl_account.gl_name,
        gl_account.gl_type,
        gl_account.is_active as gl_account_is_active,
        transaction.atm_id
    from {{ source('txn', 'ledger_entry') }} as main
    left join {{ source('acct', 'account') }} as account
        on main.account_id = account.account_id
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('txn', 'gl_account') }} as gl_account
        on main.gl_account_id = gl_account.gl_account_id
    left join {{ source('txn', 'transaction') }} as transaction
        on main.transaction_id = transaction.transaction_id
        and main.transaction_date = transaction.transaction_date
),

in_cad as (
    select
        design.*,
        {{ to_cad('amount', 'currency_code', 'transaction_date') }} as amount_cad
    from design
)

select
    in_cad.*,
    -- A boolean flag indicating whether the transaction is in Canadian Dollars (domestic) or a foreign currency, useful for filtering domestic vs international activity.
    CASE WHEN currency_code = 'CAD' THEN TRUE ELSE FALSE END as is_domestic,
    -- A flag identifying rows where a credit entry increases an asset or income account, which typically represents revenue recognition or cash inflow in standard accounting logic.
    CASE WHEN entry_type = 'CREDIT' AND gl_type IN ('ASSET', 'INCOME') THEN TRUE ELSE FALSE END as is_credit_event,
    -- The transaction amount strictly in Canadian Dollars, set to NULL for foreign currencies to allow analysts to sum only domestic revenue/expense without manual filtering.
    CASE WHEN currency_code = 'CAD' THEN amount_cad ELSE NULL END as amount_cad_normalized
from in_cad
