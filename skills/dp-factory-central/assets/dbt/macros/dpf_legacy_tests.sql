{#- dp-factory: tests of the new data product against the legacy (hop 1, virtualised Teradata) model, as native dbt generic tests.
    Declare the legacy objects as a dbt source (e.g. source('legacy', '<LEGACY_VIEW>')) so lineage in dbt docs shows legacy -> new.
    Every test returns only keys, dates and counts (never row values), so store_failures is safe for governed data.
    Use dbt's own thresholds: config: {severity: error, warn_if: '>0', error_if: '>100'} and tags: [legacy_parity].

    Normalisation (Teradata NOT CASESPECIFIC / CHAR padding / decimal scale) is applied on both sides:
      strings -> upper(trim()), numbers -> round(x, scale). -#}

{% macro dpf_norm(col, scale=none) -%}
  {%- if scale is not none -%}round({{ col }}, {{ scale }})
  {%- else -%}iff(is_char({{ col }}::variant), upper(trim({{ col }}::varchar))::variant, {{ col }}::variant)
  {%- endif -%}
{%- endmacro %}


{#- 1. Row counts per date: one failing row per date whose counts differ by more than `tolerance`. -#}
{% test matches_legacy_rowcount(model, legacy, date_column, legacy_date_column=none, tolerance=0, where=none, legacy_where=none) %}
with n as (select {{ date_column }} d, count(*) c from {{ model }} {% if where %}where {{ where }}{% endif %} group by 1),
     l as (select {{ legacy_date_column or date_column }} d, count(*) c from {{ legacy }} {% if legacy_where %}where {{ legacy_where }}{% endif %} group by 1)
select coalesce(n.d, l.d) as summary_date, l.c as legacy_rows, n.c as new_rows, coalesce(n.c, 0) - coalesce(l.c, 0) as diff
from n full outer join l on n.d = l.d
where abs(coalesce(n.c, 0) - coalesce(l.c, 0)) > {{ tolerance }}
{% endtest %}


{#- 2. An entity count / measure per date (and optional group), e.g. distinct customers or balance GBP by profit centre group. -#}
{% test matches_legacy_measure(model, legacy, date_column, measure, legacy_measure, legacy_date_column=none, group_by=none, legacy_group_by=none, tolerance=0, where=none, legacy_where=none) %}
with n as (select {{ date_column }} d, {{ group_by or "'ALL'" }}::varchar g, {{ measure }} v from {{ model }} {% if where %}where {{ where }}{% endif %} group by 1, 2),
     l as (select {{ legacy_date_column or date_column }} d, {{ legacy_group_by or "'ALL'" }}::varchar g, {{ legacy_measure }} v from {{ legacy }} {% if legacy_where %}where {{ legacy_where }}{% endif %} group by 1, 2)
select coalesce(n.d, l.d) as summary_date, coalesce(n.g, l.g) as grp, l.v as legacy_value, n.v as new_value,
       coalesce(n.v, 0) - coalesce(l.v, 0) as diff
from n full outer join l on n.d = l.d and n.g = l.g
where abs(coalesce(n.v, 0) - coalesce(l.v, 0)) > {{ tolerance }}
{% endtest %}


{#- 3. Row-level parity on business keys: keys missing on either side, or present on both with any compared column different.
    keys / columns: mapping new_column -> legacy_column. amount_columns / rate_columns are rounded to 2 / 8 decimal places.
    Returns key values and which side / column failed: no attribute values. -#}
{% test matches_legacy_rows(model, legacy, keys, columns, amount_columns=[], rate_columns=[], where=none, legacy_where=none) %}
{%- set kn = keys.keys() | list -%}
{%- set cols = columns.keys() | list -%}
with n as (
  select {% for k in kn %}{{ dpf_norm(k) }} as k{{ loop.index }}, {% endfor %}
         {% for c in cols %}{{ dpf_norm(c, 2 if c in amount_columns else (8 if c in rate_columns else none)) }} as c{{ loop.index }}{{ "," if not loop.last }}{% endfor %}
  from {{ model }} {% if where %}where {{ where }}{% endif %}
), l as (
  select {% for k in kn %}{{ dpf_norm(keys[k]) }} as k{{ loop.index }}, {% endfor %}
         {% for c in cols %}{{ dpf_norm(columns[c], 2 if c in amount_columns else (8 if c in rate_columns else none)) }} as c{{ loop.index }}{{ "," if not loop.last }}{% endfor %}
  from {{ legacy }} {% if legacy_where %}where {{ legacy_where }}{% endif %}
)
select {% for k in kn %}coalesce(n.k{{ loop.index }}, l.k{{ loop.index }}) as {{ k }}, {% endfor %}
       case when n.k1 is null then 'ONLY_LEGACY' when l.k1 is null then 'ONLY_NEW' else 'VALUE_DIFF' end as failure,
       array_construct_compact({% for c in cols %}iff(n.k1 is not null and l.k1 is not null and not equal_null(n.c{{ loop.index }}, l.c{{ loop.index }}), '{{ c }}', null){{ "," if not loop.last }}{% endfor %}) as columns_different
from n full outer join l on {% for k in kn %}n.k{{ loop.index }} = l.k{{ loop.index }}{{ " and " if not loop.last }}{% endfor %}
where n.k1 is null or l.k1 is null
   {% for c in cols %}or not equal_null(n.c{{ loop.index }}, l.c{{ loop.index }}) {% endfor %}
{% endtest %}


{#- 4. Legacy duplicate keys (a Teradata SET/MULTISET or overlapping-SCD2 artefact): documents a known legacy defect as a test.
    Use with severity warn and a ledger note in the model description; the new product must not reproduce it. -#}
{% test legacy_has_no_duplicate_keys(model, legacy, legacy_keys) %}
select {{ legacy_keys | join(', ') }}, count(*) as legacy_copies
from {{ legacy }} group by {{ legacy_keys | join(', ') }} having count(*) > 1
{% endtest %}
