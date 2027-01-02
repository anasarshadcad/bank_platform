{# A summary has to count every row of the table it was made from. #}
{% test adds_up(model, of, day) %}
select * from (select (select sum(row_count) from {{ model }}) as in_summary, (select count({{ day }}) from {{ of }}) as in_table) as t
where in_summary is distinct from in_table
{% endtest %}
