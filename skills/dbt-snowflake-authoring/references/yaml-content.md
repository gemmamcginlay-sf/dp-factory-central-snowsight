# YAML content: what every source, model and exposure must carry

The YAML property files are the documentation. Write them completely as you build, so that the descriptions, keys, types, freshness, ownership and tests live with the code. They are persisted to Snowflake as object and column comments (`persist_docs`), and read by people, by agents and by Snowflake's catalog. Don't rely on `dbt docs` for any of this.

Description rules adapted from dbt Labs `using-dbt-for-analytics-engineering` (writing-documentation), Apache-2.0.

## Descriptions: say why, not just what

- **Never restate the name.** "The customer ID" for `customer_id` adds nothing.
- **Model:** state the **grain**, the **purpose**, and any **edge case or filter**:
  - Bad: "All active accounts".
  - Good: "One row per account per business date, for accounts open on that date. Accounts closed during the day are included up to their close date."
- **Calculated column:** say how it is derived, and why. For example: "Ledger balance in GBP: source balance × the FX rate for the business date (last available rate if none that day)."
- **Key column:** say what makes it unique, and any history ("Account identifier; reused after closure, so unique only with the business date").
- **Look at the data before writing** (aggregates only): the distinct values of codes, null rates, ranges. A description that contradicts the data is worse than none.
- Trace each column to its source and transformation, and don't guess from its name.

## Sources

```yaml
sources:
  - name: <source_name>
    description: <what system it comes from, how it lands, how often>
    database: <db>
    schema: <schema>
    loaded_at_field: <load timestamp column, or an expression on it>   # needed for freshness
    freshness:                                        # directly under the source on dbt 1.9 (verified live); not under config:
      warn_after: {count: <n>, period: hour}
      error_after: {count: <m>, period: hour}
    tables:
      - name: <table>
        description: <grain and purpose of the feed>
        columns:
          - name: <key column>
            description: <...>
            data_tests: [not_null]
```

- **Freshness:** set `loaded_at_field` and both thresholds on every source that feeds a product. A table can override them by repeating `freshness:` under it, or switch freshness off with `freshness: null`. `loaded_at_field` can be an expression, e.g. `to_timestamp_ntz(extract_bus_dte, 'YYYYMMDD')`. When the business date is the right measure, use the business date column rather than a load timestamp. Run it with `EXECUTE DBT PROJECT … ARGS = 'source freshness'` (bundled `execute/SKILL.md`); `snow dbt execute` has no `source` command.
- Describe every source table and its key columns. Tests on sources: the key's `not_null`, plus hygiene tests that need the raw value (`references/data-tests.md`).

## Models

```yaml
models:
  - name: <model>
    description: <grain. purpose. edge cases.>
    config:
      materialized: <view|table|incremental>
      tags: [<layer>, <product>]
      meta:
        owner: <team or role>
        layer: <layer>
        grain: <one row per ...>
        primary_key: [<col>, <col>]
      # consumer-facing only: access, group, contract (references/contracts-and-versions.md)
    columns:
      - name: <col>
        description: <why, not just what>
        data_type: <snowflake type>        # always on contracted models; recommended elsewhere
        meta:
          source_columns: [<source>.<col>]  # where it comes from
        data_tests: [...]                   # references/data-tests.md
```

**Required on every model:**
- `description` with the grain.
- `meta.owner`, `meta.layer`, `meta.grain`, `meta.primary_key`.
- **Every column listed with a `description`.** On consumer-facing models, also its `data_type`.
- Key tests (`references/data-tests.md`, tier 1).

**Also add when they apply:**
- `meta.source_columns` on derived columns, from the mapping.
- Classification metadata for columns found to be sensitive (e.g. `meta: {pii_type: <type>}`), if the project applies Snowflake tags from it.
- `tags` used for selection (layers, product, "legacy_parity").
- `unit_tests:` for the model (`references/unit-tests.md`).

**Put configuration under `config:`.** That covers `materialized`, `tags`, `meta`, `access`, `group`, `contract`.

## Exposures: who consumes the product

```yaml
exposures:
  - name: <report_or_app>
    type: dashboard          # dashboard | notebook | analysis | ml | application
    maturity: high
    owner: {name: <team>, email: <address>}
    description: <what it shows, who uses it, how often>
    depends_on:
      - ref('<consumer-facing model>')
```

Add one exposure per known consumer: a BI report, an extract, an agent or an app. Take the consumers from usage evidence, such as Snowflake access history, rather than from assumption.

## Checking it's complete

After writing the YAML, list what's missing with the project object (no `dbt docs` needed):

```
list --select <selector> --resource-type model --output json --output-keys name description columns meta config
```

Every model needs:
- a non-empty `description`;
- `meta.owner` and `meta.grain`;
- every column that exists in the built relation listed with a `description`.

To see which columns exist, compare against `information_schema.columns`. Report the gaps, then fix them before calling the work done.
