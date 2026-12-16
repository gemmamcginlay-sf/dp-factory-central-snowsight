# Contracts, access, groups and breaking changes (consumer-facing models)

Adapted from dbt Labs `working-with-dbt-mesh` (model-contracts, groups-and-access, model-versions), Apache-2.0. Cross-project `ref()` is left out: it needs dbt Cloud Enterprise.

## Contracts: guarantee the shape at build time

**Add a contract when** the model is consumer-facing: `access: public`, feeding an exposure (report, extract, agent, app), or queried directly by people or tools outside dbt.

**Don't add one** to:
- cleaning-layer models;
- models still under active change;
- models with no consumers;
- pivot or dynamic-column models;
- ephemeral models;
- **dynamic-table models** (bundled `references/materializations/dynamic-tables.md`).

```yaml
models:
  - name: <consumer_model>
    config:
      materialized: view            # view | table | incremental
      access: public
      group: <group>
      contract:
        enforced: true
    columns:                          # EVERY output column, each with data_type
      - name: account_id
        data_type: varchar
        description: <...>
        constraints:
          - type: not_null            # the only constraint Snowflake enforces
      - name: business_date
        data_type: date
        constraints: [{type: not_null}]
      - name: balance_gbp
        data_type: number(38, 2)      # always give precision and scale
```

- Put `contract`, `access` and `group` **under `config:`**.
- **List every column with `data_type`.** A missing column, or an extra one, fails the build.
- On Snowflake, only `not_null` is enforced. `unique`, `primary_key`, `foreign_key` and `check` are recorded but not enforced, so still test uniqueness with data tests.
- On a **view**, names and types are enforced but constraints are not.
- **Incremental model with a contract:** set `on_schema_change: append_new_columns` (or `fail`).
- dbt aliases generic types (`string` → `varchar`). Set `alias_types: false` under `contract:` to use exact Snowflake types.

**Breaking changes:** removing a column, renaming it, changing its type, or removing or changing a constraint, and on dbt 1.9+ also deleting a contracted model. These go through a candidate model and a cutover (below), not an in-place edit.

## Access and groups

| Access | Who can `ref` it | Use for |
|---|---|---|
| `private` | the same group only | internal models; **requires a `group`** |
| `protected` (default) | the same project | ordinary internal models |
| `public` | any project | consumer-facing interfaces, **always with a contract** |

```yaml
# models/_groups.yml
groups:
  - name: <domain>
    owner: {name: <team>, email: <address>}
```

- Start new models at the most restrictive access that works, and widen it only for a real consumer.
- A group maps to a real owning team. Don't create a group for one model.
- Access modifiers are a dbt concept only. Snowflake privileges, masking and row access are managed separately.

## Changing a contracted model without breaking consumers

**Names carry no version.** The contracted model's name is always the current agreed shape. Fix bugs in place and add columns in place (non-breaking, with notice to the readers). Only a breaking change (a removed or renamed column, a changed type, grain or meaning) needs the steps below. dbt model versions (`<model>_v1`, `<model>_v2`, `latest_version`) are not used: they put the version in the name consumers read.

1. **Candidate.** Write the new shape as a separate model beside the current one: `<model>_next` (for a contract view in a central project: `models/published/candidates/<model>_next.sql`), with the same YAML shape, its own enforced contract and tests. Deploy. The current model is unchanged.
2. **Impact list.** Who reads `<model>`: the projects that declare it as a source (`meta.readers`), every user and role in Snowflake access history since the baseline, and every object downstream in `GET_LINEAGE`. A reader missing from this list breaks at cutover, so the history must cover a full reporting cycle.
3. **Readers test the candidate.** Each reading project points its source at `<model>_next` in non-production, through a var in the source's `identifier`:
   ```yaml
   identifier: "{{ '<model>_next' if '<model>' in var('dpf_central_candidates', []) else '<model>' }}"
   ```
   builds, fixes its models and tests, and its owner signs off.
4. **Cutover, in one deploy.** Move the candidate's SQL into `<model>.sql`, keep the old SQL as `<model>_prev.sql`, remove `<model>_next.sql`. dbt rebuilds the views. Never repoint or replace a model's view with direct SQL.
5. **Check:** an aggregate query on `<model>` with a column only the new shape has; the readers' builds pass.
6. **Rollback window:** `<model>_prev` stays for the agreed window, then is removed in a later deploy.

**Unit tests** on the candidate are written for the new shape; the current model's unit tests stay until cutover.
