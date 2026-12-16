# dp-factory prerequisites: <DOMAIN>

An administrator puts all of this in place **before the skill runs**. The skill creates no role, warehouse, database or schema and grants nothing; setup asks for the names below and checks each one live.

The matching SQL is `prerequisites.sql` (`prereqs.py sql`; `--create` adds the create lines for an administrator who also creates the objects).

## Checklist

| # | Provide | Detail | Check |
|---|---|---|---|
| 1 | The factory role `<FACTORY_ROLE>` | reads the estate, builds, governs and records gate decisions: one role for all of it | `show roles like '<FACTORY_ROLE>'` |
| 2 | The role for each team member | `grant role` to every person who runs the skill | `show grants to user <user>` |
| 3 | Warehouses `<FACTORY_WAREHOUSE>`, `<BUILD_WAREHOUSE>` | `USAGE` for the role (an extra-small one is enough) | `show warehouses` |
| 4 | Cortex Code | `SNOWFLAKE.CORTEX_USER` or `CORTEX_AGENT_USER` for the role | the Cortex Code panel opens |
| 5 | Databases `<DB>` | `USAGE` for the role | `show databases` |
| 6 | The schemas below, with their privileges | one schema per location | setup's live check |
| 7 | Read on the AIM-V estate `<AIMV_ESTATE_DATABASE>` | `USAGE` on the database and its consumer and landing schemas; `SELECT` on all and future tables and views | setup's live check |
| 8 | Snowflake's records | database roles `SNOWFLAKE.GOVERNANCE_VIEWER`, `SNOWFLAKE.USAGE_VIEWER`, `SNOWFLAKE.OBJECT_VIEWER`, `SNOWFLAKE.CLASSIFICATION_ADMIN` | setup's live check |
| 9 | Governance grants | none: governance mode is **analyse**, so nothing is created, tagged or bound | |
| 10 | Consumer roles | none needed: no access proof without bound policies | |
| 11a | Iceberg storage: external volume `<EXTERNAL_VOLUME>` | `USAGE` for the role; the volume allows writes and verifies (`select system$verify_external_volume('<volume>')` returns success) | setup's live check |
| 11 | A Snowsight workspace | one the team can upload files to, and chats without a read-only restriction | step 5 of the setup guide |

## Schemas: Factory (once per estate)

| Location | Schema | Holds | Privileges the role needs |
|---|---|---|---|
| `run` | `<DB>.<RUN_SCHEMA>` | gate approvals and the evidence tables behind every card and report | USAGE, CREATE TABLE (optional: CREATE TASK) |

## Schemas: The one dbt project: FDP and shared BDPs (once per estate)

| Location | Schema | Holds | Privileges the role needs |
|---|---|---|---|
| `dbt` | `<DB>.<DBT_SCHEMA>` | the estate's one dbt project object | USAGE, CREATE DBT PROJECT |
| `fdp` | `<DB>.<FDP_SCHEMA>` | foundational models: one per source, fixes the delivery; shared by every domain | USAGE, CREATE TABLE, CREATE VIEW |
| `audit` | `<DB>.<TEST_AUDIT_SCHEMA>` | failing test rows of the project | USAGE, CREATE TABLE |
| `bdp` | `<DB>.SHARED_BDP` | shared BDPs every domain reads | USAGE, CREATE TABLE, CREATE VIEW |

## Schemas: Each domain: BDP, use case, facade, semantic (once per domain)

| Location | Schema | Holds | Privileges the role needs |
|---|---|---|---|
| `bdp` | `<DB>.<DOMAIN>_BDP` | business data products reports read (domain SHARED: the BDPs every domain reads), with row access | USAGE, CREATE TABLE, CREATE VIEW |
| `uc` | `<DB>.<DOMAIN>_UC` | use-case models (optional) | USAGE, CREATE VIEW |
| `facade` | `<DB>.<DOMAIN>_FACADE` | legacy-shape views for parity tests only | USAGE, CREATE VIEW |
| `semantic` | `<DB>.<DOMAIN>_SEMANTIC` | the semantic view and Cortex Agent | USAGE, CREATE SEMANTIC VIEW, CREATE AGENT |

## Governance: mode analyse

The skill classifies read-only and writes the proposed audience column, entitlements and policy bodies to `governance/proposed/` for review. It creates, tags and binds nothing, so it needs only `SNOWFLAKE.CLASSIFICATION_ADMIN` (above) and none of these:

| Grant on account | Used for | Narrower option |
|---|---|---|
| `EXECUTE DATA METRIC FUNCTION` | data metric functions, only for DQ rules that state a reason (optional) | without it: dbt tests only |
| `EXECUTE TASK` | the optional parallel run as a task chain (section 04) | without it: each date is run by hand |

Central policies and tags can be reused instead of the product's own: give their names at setup (`governance.use`); the `governance` schema is then not needed.

## Points to agree

- **Schema ownership.** Ownership counts as every privilege. If the role does not own a schema and it is managed access, it cannot grant consumers `SELECT`: section 05 writes those grants for the owner to run.
- **Names.** The organisation's convention wins; the skill needs one schema per location, two never shared (except `uc` and `facade`). Domain schemas follow a pattern, e.g. `DATA_DB.{DOMAIN}_BDP`, one set per domain.
- **Nothing else is installed.** No packages, CLI or network access: in Snowsight every query runs through Cortex Code's SQL tool as the factory role.
