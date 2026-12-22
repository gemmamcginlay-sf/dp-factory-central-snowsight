# Prerequisites and locations

What has to exist before a run, who provides it, and where the skill builds. All of it is in place before the first
command: setup only asks for the names and checks them live.

## Provided before the skill runs

An administrator provides all of it; the skill creates no role, warehouse, database or schema and grants nothing.

| # | Provide | Detail |
|---|---|---|
| 1 | The factory role | one role that reads the estate, builds, governs and records gate decisions |
| 2 | The role for each person | `grant role <factory role> to user <user>` |
| 3 | Warehouses | `USAGE` on the factory warehouse and the build warehouse (extra-small is enough) |
| 4 | Cortex Code | `SNOWFLAKE.CORTEX_USER` or `CORTEX_AGENT_USER` for the role |
| 5 | Databases | `USAGE` on each database that holds a location |
| 6 | The locations below | each schema, with its privileges for the role (ownership counts as all of them); grant the `dbt` schema (the one project object) to the team that releases the project |
| 7 | Read on the AIM-V estate | `USAGE` on the database and its consumer and landing schemas; `SELECT` on all and future tables and views |
| 8 | Snowflake's records and classification | `SNOWFLAKE.GOVERNANCE_VIEWER`, `USAGE_VIEWER`, `OBJECT_VIEWER`; `CLASSIFICATION_ADMIN` unless `governance.mode: off` |
| 9 | Governance grants (`governance.mode: apply` only) | `APPLY` on row access and masking policies and tags (account-wide, or on central ones); none with `analyse` (the default) or `off` |
| 10 | Consumer roles for the access proof (`apply` only) | each consumer role granted to whoever runs section 05 (the proof runs as each role) |
| 11 | A workspace (Snowsight) | one the team can upload files to; chats without a read-only restriction |
| 12 | Read on the hydrated lake (optional) | `USAGE`, `SELECT`, for the gap analysis |
| 13 | Iceberg storage (`storage.format: iceberg`) | the organisation's external volume (allows writes; `system$verify_external_volume` succeeds) and `USAGE` on it for the role |

`prereqs.py template --out <dir>` writes this checklist and its SQL with placeholders, to hand over before setup; after
setup, `prereqs.py md` and `prereqs.py sql [--create]` write them with the real names (`<RUN>/setup/`). `--create` adds
the create role, warehouse, database and schema lines, for an administrator who also creates the objects.

`provisioning: given` is the default. `provisioning: skill` remains for estates whose factory role was given ownership of
its databases (`assets/bootstrap/factory.sql`, also run by an administrator): dbt may then create missing schemas.

## Locations

Every schema the skill builds in or writes to has a key. Each resolves to `<DATABASE>.<SCHEMA>`: the `locations.<key>`
entry of the estate file or run record when set, else the default schema in the area's database
(`factory.database`, `framework.central.database` or `target.central_database`, `target.database`).

| Key | Area | Default schema | Holds | Privileges on it (provisioning: given) |
|---|---|---|---|---|
| `run` | factory | `RUN` | gate approvals, evidence tables | `USAGE`, `CREATE TABLE` (optional `CREATE TASK`: parallel run) |
| `governance` | factory | `GOVERNANCE` | tags, masking and row access policies, entitlements | `USAGE`, `CREATE TAG`, `CREATE MASKING POLICY`, `CREATE ROW ACCESS POLICY`, `CREATE TABLE`; not needed when `governance.use` names central policies and tag |
| `dbt` | central | `DBT` (in the factory database) | the estate's one dbt project object | `USAGE`, `CREATE DBT PROJECT` |
| `fdp` | central | `FDP` | foundational models, one per source | `USAGE`, `CREATE TABLE`, `CREATE VIEW` |
| `audit` | central | `DBT_TEST__AUDIT` | failing test rows of the project | `USAGE`, `CREATE TABLE` |
| `bdp` | domain | `BDP` | business data products reports read, row access; domain `SHARED` holds the shared BDPs | `USAGE`, `CREATE TABLE`, `CREATE VIEW` |
| `uc` | domain | `UC` | use-case models | `USAGE`, `CREATE VIEW` |
| `facade` | domain | `FACADE_STAGE` | legacy-shape views for parity tests | `USAGE`, `CREATE VIEW` |
| `semantic` | domain | `SEMANTIC` | semantic view and agent | `USAGE`, `CREATE SEMANTIC VIEW`, `CREATE AGENT` |

Shared BDPs build into the `bdp` location with `{DOMAIN}` = `SHARED` (e.g. `DATA_DB.SHARED_BDP`), or `locations.bdp_shared` when set. The role needs the `bdp` privileges on that schema too.

Plus `USAGE` on each database that holds one of them. Ownership of a schema counts as every privilege on it.

```yaml
# estate file: schemas the organisation created (factory and central once; domain ones as a {DOMAIN} pattern)
provisioning: given
locations:
  run: DATA_DB.DPF_RUN
  governance: DATA_DB.DPF_GOVERNANCE    # governance.mode apply only
  dbt: DATA_DB.CEN_DBT                  # the one project object
  fdp: DATA_DB.CEN_FDP
  audit: DATA_DB.CEN_TEST_AUDIT
  bdp: DATA_DB.{DOMAIN}_BDP             # each domain gets its own, e.g. DATA_DB.LIQUIDITY_BDP; shared BDPs: DATA_DB.SHARED_BDP
  uc: DATA_DB.{DOMAIN}_UC
  facade: DATA_DB.{DOMAIN}_FACADE
  semantic: DATA_DB.{DOMAIN}_SEMANTIC
```

Rules: two keys never share a schema (except `uc` and `facade`); `{DOMAIN}` only in domain keys; with `given` and no
`factory.database`, `run` and `dbt` must be set. `{DOMAIN}` is the run record's `domain`, else its
product: products of one domain share its schemas. A run record may override any domain key. The dp-factory names are still read: `central_dbt` and `domain_dbt` as `dbt`; `central_audit`, `domain_audit` and `product_audit` as `audit`; `{PRODUCT}` as `{DOMAIN}`. A location file with `edp` or `contract` is refused: dp-factory-central has no EDP or contract layer. Read every location with
`<PY> <SKILL>/scripts/prereqs.py show --runspec <run>`; never write a schema name from the tables in the skill's other
files, which show the defaults.

## Everything else the role needs

| What | Grant | Why |
|---|---|---|
| The AIM-V estate | `USAGE` on the database and its consumer and landing schemas; `SELECT` on all and future tables and views | read-only analysis |
| Snowflake's records | database roles `SNOWFLAKE.GOVERNANCE_VIEWER`, `USAGE_VIEWER`, `OBJECT_VIEWER` | lineage, usage, report query patterns, batch logic, cost: most of the evidence |
| Classification | `SNOWFLAKE.CLASSIFICATION_ADMIN` | native `SYSTEM$CLASSIFY` |
| Binding policies (section 05) | `APPLY ROW ACCESS POLICY`, `APPLY MASKING POLICY`, `APPLY TAG` on account, or `APPLY` on specific central policies and tag | row access and masking on BDP |
| Monitors (optional) | `EXECUTE DATA METRIC FUNCTION` on account, `SNOWFLAKE.DATA_METRIC_USER` | DMFs for rules that state a reason; without them, dbt tests only |
| Parallel run (optional) | `EXECUTE TASK` on account | the task chain of section 04 |
| The hydrated lake (optional) | `USAGE`, `SELECT` | the gap analysis |
| Compute and Cortex | `USAGE` on the factory and build warehouses; `SNOWFLAKE.CORTEX_USER` or `CORTEX_AGENT_USER` | queries, dbt builds, Cortex Code |

## Points to agree with the platform team

- **Schema ownership.** If the factory role owns its schemas, it grants consumer roles `SELECT` on BDP, UC and semantic objects
  itself (section 05). In a managed-access schema owned by another role, only that owner can: section 05 writes those
  grants to `<RUN>/governance/consumer_grants.sql` for the owner to run, and the release gate lists them as open until they are run.
- **dbt and existing schemas.** dbt creates a schema only when it does not exist; with every schema given, it creates none.
  The first build (section 03, `build --empty`) proves it.
- **Names.** The platform team's naming convention wins; the skill only needs one schema per key.
