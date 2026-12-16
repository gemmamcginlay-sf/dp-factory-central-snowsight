{# dp-factory template.
   Object tags: DATA_PRODUCT, DATA_LAYER, DATA_OWNER. Column tags: meta.pii_type -> PII_TYPE, meta.classification -> CLASSIFICATION.
   Works for views, tables and dynamic tables. Policies are not bound here: section 05 binds the central row access
   policy on the BDP table consumers read, after the live per-role proof.
   Tags land on FDP and BDP tables; each folder's meta gives its domain, owner and data product. #}
{% macro dpf_apply_tags() %}
  {#- only with governance.mode apply: analyse and off set no tag (var dpf_governance) -#}
  {%- if execute and var('dpf_governance', 'apply') == 'apply' -%}
    {%- set kind = 'dynamic table' if config.get('materialized') == 'dynamic_table'
                   else ('view' if config.get('materialized') == 'view'
                   else ('iceberg table' if config.get('table_format') == 'iceberg' else 'table')) -%}
    {%- set tags_db = var('dpf_tag_schema') -%}
    {%- set meta = config.get('meta', {}) or model.config.get('meta', {}) -%}
    {%- set layer = meta.get('layer') -%}
    {%- set product = meta.get('data_product') or meta.get('domain') or var('dpf_data_product') -%}
    {%- set owner = meta.get('owner') or var('dpf_owner_' ~ layer, 'unassigned') -%}
    {%- set stmts = [] -%}
    {%- do stmts.append("alter " ~ kind ~ " " ~ this ~ " set tag " ~ tags_db ~ ".DATA_PRODUCT = '" ~ product ~ "', "
                        ~ tags_db ~ ".DATA_LAYER = '" ~ layer ~ "', " ~ tags_db ~ ".DATA_OWNER = '" ~ owner ~ "'") -%}
    {%- for col_name, col in model.columns.items() -%}
      {%- set m = col.meta or {} -%}
      {%- if m.get('pii_type') -%}
        {%- set alter_kind = kind -%}   {#- an Iceberg table is altered as `alter iceberg table` -#}
        {%- if layer in var('dpf_mask_layers') and m.get('mask', true) -%}
          {#- masking-driving tag only on terminal consumption objects (framework governance.masking.attach_at) -#}
          {%- do stmts.append("alter " ~ alter_kind ~ " " ~ this ~ " modify column " ~ adapter.quote(col_name | upper) ~ " set tag "
                              ~ tags_db ~ ".PII_TYPE = '" ~ m.get('pii_type') ~ "', " ~ tags_db ~ ".CLASSIFICATION = '" ~ m.get('classification', 'CONFIDENTIAL') ~ "'") -%}
        {%- else -%}
          {#- non-terminal: classification only, and remove any masking-driving tag (masking on pipeline inputs breaks refreshes) -#}
          {%- do stmts.append("alter " ~ alter_kind ~ " " ~ this ~ " modify column " ~ adapter.quote(col_name | upper) ~ " unset tag "
                              ~ tags_db ~ ".PII_TYPE") -%}
          {%- do stmts.append("alter " ~ alter_kind ~ " " ~ this ~ " modify column " ~ adapter.quote(col_name | upper) ~ " set tag "
                              ~ tags_db ~ ".CLASSIFICATION = '" ~ m.get('classification', 'CONFIDENTIAL') ~ "'") -%}
        {%- endif -%}
      {%- endif -%}
    {%- endfor -%}
    {%- for s in stmts -%}{%- do run_query(s) -%}{%- endfor -%}
  {%- endif -%}
{% endmacro %}
