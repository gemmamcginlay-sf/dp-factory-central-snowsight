{#- SCD2 helpers for source-aligned models (latest delivery wins; close-off and restatement of backdated amendments).
    Each model defines a CTE `deliveries` (one row per delivered record, latest delivery per key and extract date already
    applied) with columns source_extract_date, file_id, record_seq, valid_from_date and the key columns.
    dpf_scd2_ctes adds the CTEs `ranked` and `versions`:
      - every delivery opens a version (legacy has no change detection: framework history.change_detection);
      - a later delivery with the same valid_from_date replaces the earlier one (legacy DELETE of a same-start version);
      - valid_to_date = next version's start - 1, else the open end (legacy close-off UPDATE and INSERT-to-next-start,
        which is also how backdated amendments restate). -#}
{% macro dpf_scd2_ctes(key_columns) -%}
ranked as (
  select *, row_number() over (partition by {{ key_columns | join(', ') }}, valid_from_date
                               order by source_extract_date desc, file_id desc, record_seq desc) as dpf_rn
  from deliveries
),
versions as (
  select * exclude (dpf_rn),
         coalesce(lead(valid_from_date) over (partition by {{ key_columns | join(', ') }} order by valid_from_date) - 1,
                  '9999-12-31'::date) as valid_to_date
  from ranked
  where dpf_rn = 1
)
{%- endmacro %}

{#- Incremental scope: every version of each key that has a delivery newer than anything already loaded
    (all versions are re-emitted because a new delivery can move an earlier version's valid_to_date). -#}
{% macro dpf_touched_keys_filter(key_columns) -%}
{%- if is_incremental() %}
where ({{ key_columns | join(', ') }}) in (
  select {{ key_columns | join(', ') }} from deliveries
  where source_extract_date > (select coalesce(max(source_extract_date), '1900-01-01'::date) from {{ this }}))
{%- endif %}
{%- endmacro %}
