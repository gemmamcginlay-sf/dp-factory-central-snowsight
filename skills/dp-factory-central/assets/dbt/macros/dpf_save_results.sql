{#- dp-factory: save every node result of a dbt invocation to the run's DBT_RESULTS table (assets/sql/evidence_tables.sql).
    dbt_project.yml:  on-run-end: ["{{ dpf_save_results(results) }}"]
    vars:  dpf_run_id (run_state.json run_id), dpf_results_table (<loc.run>.DBT_RESULTS). Without both it does nothing.
    dq_id: the node's meta.dq_id (DQ rule ids on tests). query_id: the adapter's query id of the node, when it ran one. -#}
{% macro dpf_save_results(results) %}
  {%- set run_id = var('dpf_run_id', none) -%}
  {%- set table = var('dpf_results_table', none) -%}
  {%- if execute and run_id and table and results -%}
    {%- set rows = [] -%}
    {%- for r in results -%}
      {%- set meta = (r.node.config.meta if r.node.config is defined and r.node.config.meta else r.node.meta) or {} -%}
      {%- set resp = r.adapter_response or {} -%}
      {%- do rows.append("(" ~ dpf_lit(run_id) ~ ", " ~ dpf_lit(invocation_id) ~ ", " ~ dpf_lit(r.node.unique_id) ~ ", "
            ~ dpf_lit(r.node.resource_type) ~ ", " ~ dpf_lit(r.status) ~ ", "
            ~ (r.failures if r.failures is not none else "null") ~ ", " ~ dpf_lit(meta.get('dq_id')) ~ ", "
            ~ (r.execution_time | round(3)) ~ ", " ~ dpf_lit(resp.get('query_id')) ~ ")") -%}
    {%- endfor -%}
    {%- set sql -%}
      insert into {{ table }} (run_id, invocation_id, node, resource_type, status, failures, dq_id, execution_seconds, query_id)
      values {{ rows | join(",\n  ") }}
    {%- endset -%}
    {%- do run_query(sql) -%}
  {%- endif -%}
{% endmacro %}

{% macro dpf_lit(v) -%}
  {%- if v is none -%}null{%- else -%}'{{ (v | string) | replace("'", "''") }}'{%- endif -%}
{%- endmacro %}
