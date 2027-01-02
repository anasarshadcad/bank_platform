{# Money in Canadian dollars: the rate of that day, else the last one before it, else the first one known. Without a day: the latest rate. #}
{% macro to_cad(amount, currency, day=none) -%}
round({{ amount }} * case when {{ currency }} = 'CAD' then 1 else coalesce(
        (select r.rate from {{ source('ref', 'fx_rate') }} as r where r.from_currency_code = {{ currency }} and r.to_currency_code = 'CAD'
         {%- if day %} and r.rate_date <= {{ day }}{% endif %} order by r.rate_date desc limit 1),
        (select r.rate from {{ source('ref', 'fx_rate') }} as r where r.from_currency_code = {{ currency }} and r.to_currency_code = 'CAD' order by r.rate_date limit 1)) end, 2)
{%- endmacro %}
