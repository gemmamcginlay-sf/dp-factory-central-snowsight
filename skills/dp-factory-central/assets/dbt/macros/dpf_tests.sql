{#- dp-factory generic tests (no packages: dbt Projects on Snowflake runs without external access).
    Each returns keys and counts only, never attribute values. Every test reads the model through a CTE, so a
    config `where` (dbt wraps the model in an aliased subquery) still compiles. -#}

{#- Unique combination of columns (dbt_utils.unique_combination_of_columns equivalent). -#}
{% test dpf_unique_combination(model, columns) %}
with m as (select * from {{ model }})
select {{ columns | join(', ') }}, count(*) as copies
from m group by {{ columns | join(', ') }} having count(*) > 1
{% endtest %}

{#- SCD2: exactly one current version per key. -#}
{% test dpf_single_current(model, key_columns, current_column='is_current') %}
with m as (select * from {{ model }})
select {{ key_columns | join(', ') }}, count_if({{ current_column }}) as current_versions
from m group by {{ key_columns | join(', ') }} having count_if({{ current_column }}) <> 1
{% endtest %}

{#- SCD2: no overlapping versions per key. -#}
{% test dpf_no_overlap(model, key_columns, from_column='valid_from_date', to_column='valid_to_date') %}
with m as (select * from {{ model }})
select {{ key_columns | join(', ') }}, {{ from_column }}
from (
  select *, lag({{ to_column }}) over (partition by {{ key_columns | join(', ') }} order by {{ from_column }}) as prev_to
  from m)
where prev_to >= {{ from_column }}
{% endtest %}

{#- The model is expected to hold no rows (e.g. rejects): one row per group (or one row in total) with a count otherwise. -#}
{% test dpf_expect_empty(model, group_column=none) %}
with m as (select * from {{ model }})
select {{ (group_column ~ ', ') if group_column else '' }}count(*) as row_count from m
{{ 'group by 1' if group_column else 'having count(*) > 0' }}
{% endtest %}

{#- The model holds at least one row (DQ row_count rules). -#}
{% test dpf_not_empty(model) %}
select 1 as empty_model from (select count(*) as n from {{ model }}) where n = 0
{% endtest %}

{#- Point-in-time relationship: every child key on a date has a parent version valid on that date. -#}
{% test dpf_relationship_asof(model, date_column, child_columns, to, parent_columns, from_column='valid_from_date', to_column='valid_to_date') %}
with child as (select * from {{ model }})
select {% for c in child_columns %}c.{{ c }}, {% endfor %}c.{{ date_column }}
from child c
where not exists (
  select 1 from {{ to }} p
  where {% for i in range(child_columns | length) %}p.{{ parent_columns[i] }} = c.{{ child_columns[i] }} and {% endfor %}
        c.{{ date_column }} between p.{{ from_column }} and p.{{ to_column }})
{% endtest %}

{#- Freshness against the business date (the estate clock), not the wall clock: dbt source freshness compares with
    current_timestamp(), which is wrong for an estate whose business date is not today (test_harness.simulated_clock,
    or a batch that closes days late). Fails with one row when the latest delivered date is more than
    max_lag_business_days business days behind business_date(). The calendar comes from the estate profile. -#}
{% test dpf_business_date_freshness(model, date_expression, max_lag_business_days=1) %}
with latest as (select max({{ date_expression }}) as latest_date from {{ model }}),
lag as (
  select l.latest_date, {{ business_date() }} as business_date,
         (select count(*) from {{ var('dpf_calendar_object') }} c
          where c.{{ var('dpf_calendar_business_day_column') }}
            and c.{{ var('dpf_calendar_date_column') }} > l.latest_date
            and c.{{ var('dpf_calendar_date_column') }} <= {{ business_date() }}) as business_days_behind
  from latest l
)
select * from lag where latest_date is null or business_days_behind > {{ max_lag_business_days }}
{% endtest %}
