{#- dp-factory: consumer replay (section 04 step 3). A singular test tests/consumer/consumer_<app>_<report>.sql calls
    dpf_replay with the report's query on the legacy view and the same query rewritten on BDP (or its use-case BDP).
    Returns one row per side with the count of result rows that are only on that side: no attribute values.
    Both queries must return the same columns in the same order; round amounts the same way on both sides.
    Exclude documented legacy defects (parity ledger) on both sides, never on one. -#}
{% macro dpf_replay(legacy_sql, new_sql) -%}
with l as ({{ legacy_sql }}), n as ({{ new_sql }}),
d as (select 'ONLY_LEGACY' side, * from (select * from l except select * from n)
      union all select 'ONLY_NEW', * from (select * from n except select * from l))
select side, count(*) as result_rows from d group by side
{%- endmacro %}
