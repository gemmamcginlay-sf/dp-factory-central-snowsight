---
name: aimv-estate
description: "dp-factory sub-skill. Finds and reads what a Teradata virtualisation layer (AIM-V / Datometry) leaves on Snowflake: the generated Snowflake SQL that runs (with the original Teradata text beside it), the statement-by-statement batch log, the job log, the business-date clock, the calendar, the batch identity and query tags, plus Snowflake's own runtime records of the estate: query cost and timing, column-level access, report query patterns, load history, volumes and object dependencies. CONFIRM builds the estate profile from the objects the user names and checks each under the factory connection (the snowflake-object-discovery agent only for an object the user does not know); READ gives the recipes sections 00 to 06 use. Loaded by dp-factory, not invoked on its own."
---

# aimv-estate: find and read the hop 1 estate

A virtualised Teradata estate keeps its legacy logic and behaviour **in Snowflake**, but under names that differ per estate and per virtualisation product. The user names them once at setup; this sub-skill checks them, records them in an **estate profile**, and every later section reads the profile instead of hard-coding names.

Because the estate already runs on Snowflake, the most useful evidence is how it runs: the generated SQL, and Snowflake's records of every execution, read and load. **Read what runs first; the Teradata text is secondary** (`references/reading.md`, "Source order").

| Mode | When | Reference | Output |
|---|---|---|---|
| **CONFIRM** | `/dp-factory-central setup` (`sections/setup.md`): the user names the estate's objects | `references/discovery.md` | the `profile:` block of `framework/estate.yaml`, each object checked under the factory connection |
| **READ** | sections 00 to 06 | `references/reading.md` | queries and results for the gate cards |

Profile format: `assets/estate_profile_template.yaml`.

## What the profile holds (roles, not names)

| Role | What it is | Used for |
|---|---|---|
| `original_sql` | generated Snowflake SQL with the Teradata source text beside it (views, DDL) | rules from the generated SQL (section 02), "hop 1 as it is" (section 01); Teradata text for names, untranslated objects and trait intent |
| `generated_sql_source` | `stored` (in `original_sql`) or `query_history` (runtime translation only) | where recipe 2 reads the generated SQL |
| `statement_log` | each batch statement executed: generated text, Teradata text, rows, error, query id | batch logic, errors, step-level lineage and cost via query and access history |
| `job_log` | one row per job and business date: status, statements, rows | batch health; parity dates (section 04) |
| `business_date_clock` | business dates and their batch status | the business date; never `CURRENT_DATE` |
| `calendar` | business days, month ends | date rules; boundary tests |
| `batch_scripts` | BTEQ text (table, stage or repo) | names and intent only, after the generated statements (reading.md, "Source order") |
| `batch_identity` | service users, warehouses, query-tag keys, session schema | finding the batch in query and access history |
| `translation_traits` | counted patterns in the generated SQL | hidden Teradata semantics hop 2 must make explicit |
| `load_history` | how landing tables are loaded (`COPY_HISTORY` / `LOAD_HISTORY`, or `null` when feeds arrive by insert) | feed arrival times, freshness thresholds (sections 02 and 03) |
| `deployment_log` | each redeploy of the estate's objects | the history baseline (setup) |
| `file_manifest` | landing files per feed and business date | feed arrival and delivery counts (assumptions 3 and 13) |

Snowflake's own records need no names, only a check that the factory role can read them: `ACCOUNT_USAGE.QUERY_HISTORY` (cost, timing, report query patterns), `ACCESS_HISTORY` (column-level reads and writes), `OBJECT_DEPENDENCIES` and the estate's `INFORMATION_SCHEMA.TABLES` (volumes). Recipes 9 to 15 in `references/reading.md` use them.

A role may be `null` with a reason: not every estate keeps every record. Sections then use the fallback written in `references/reading.md`.

## Rules

1. **The user names; Snowflake confirms.** Each role starts from the name the user gave at setup. Confirm it **under the run record's connection** (factory role): it exists, has the expected columns, and the factory role can read it. Not confirmed means not in the profile. `snowflake-object-discovery` is used only for a role the user marks "not known"; use its `primary_identifier` exactly as written and confirm it the same way. When the session is on another account it cannot see the estate: use the column-shape fallback in `references/discovery.md`.
2. **Stay inside the estate.** Accept only objects in `legacy.database`. Reject clones, checkpoints and sandboxes (the profile's `exclude_databases_like` and the run spec's `test_harness.exclude_databases_like`), even when discovery offers them as alternates with more rows.
3. **Metadata and aggregates only.** Columns, counts, distinct status values, min/max dates, trait counts. The SQL text is read; table data is not shown row by row.
4. **History from the baseline.** Every query or access history check uses `start_time >= legacy.history_baseline`. Report what was excluded in one line.
5. **Count distinct objects.** Deployment and capture logs repeat objects on redeploys.
6. **Never write to the estate.** The profile is a file in the package. The estate is not changed.
7. **Off-limits material** (the run spec's `test_harness.off_limits`) is never read or recorded, even if discovery returns it.
8. **The profile is confirmed in setup,** role by role: how it was found, the check and its confidence. The design card shows it in one line per role. A changed profile later in a run goes back to the design gate.
