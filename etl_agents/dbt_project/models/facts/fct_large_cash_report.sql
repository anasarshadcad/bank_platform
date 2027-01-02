-- Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it.
{{ config(indexes=[{"columns": ["lctr_id"], "unique": True}, {"columns": ["transaction_date"]}]) }}

with design as (
    select
        main.lctr_id,
        main.transaction_id,
        main.transaction_date,
        main.customer_id,
        main.amount,
        main.currency_code,
        main.report_date,
        main.reporting_deadline,
        main.filing_status,
        main.filed_at,
        main.fintrac_reference,
        currency.currency_name,
        currency.symbol as currency_symbol,
        currency.decimal_places,
        currency.is_active as currency_is_active,
        customer.home_branch_id,
        transaction.account_id,
        transaction.atm_id,
        transaction.branch_id
    from {{ source('aml', 'large_cash_report') }} as main
    left join {{ source('ref', 'currency') }} as currency
        on main.currency_code = currency.currency_code
    left join {{ source('cust', 'customer') }} as customer
        on main.customer_id = customer.customer_id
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
    -- A flag indicating whether the report was filed after the reporting_deadline, useful for filtering compliance exceptions.
    CASE WHEN filing_status = 'LATE' THEN TRUE ELSE FALSE END as is_overdue,
    -- A combined flag identifying reports that are either not yet filed or have been filed late, often used to calculate total compliance risk exposure.
    CASE WHEN filing_status IN ('PENDING', 'LATE') THEN TRUE ELSE FALSE END as is_pending_or_late
from in_cad
