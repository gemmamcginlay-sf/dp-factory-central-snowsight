{# dp-factory template. The business date is the latest CLOSED date in the estate's batch clock (estate profile
   roles.business_date_clock), never current_date. A run for a specific date passes it: --vars '{dpf_business_date: 2026-11-24}'.
   compile-time literal: dynamic tables keep their SQL across runs, so a baked-in date would freeze them. #}
{% macro business_date() -%}
  {%- if var('dpf_business_date', none) -%}
  '{{ var('dpf_business_date') }}'::date
  {%- else -%}
  (select max({{ var('dpf_clock_date_column') }}) from {{ var('dpf_clock_object') }}
   where {{ var('dpf_clock_status_column') }} = '{{ var('dpf_clock_closed_value') }}')
  {%- endif -%}
{%- endmacro %}

{% macro month_start(d) -%}date_trunc(month, {{ d }}){%- endmacro %}
