# CONFIRM: build the estate profile from what the user gives

Run from `/dp-factory-central setup` (`sections/setup.md`, step 2). Narrate each step: what you look for, how, and the result. The profile goes into the `profile:` block of `framework/estate.yaml`, in the format of `assets/estate_profile_template.yaml`.

## 1. Start from what the user gave

Setup screen 2 gives the estate database, its consumer and landing schemas, and each AIM-V record by name (or "none", or "not known"). Write each given name into its role and go straight to step 2. Record `found_by: user`.

- **"none"**: the estate keeps no such record. Write the role as `null` with that reason; the sections use the fallback in `references/reading.md`.
- **"not known"**: only then search for it, as below, and confirm the result in step 2.

### Only when a role is not known

**First check the agent can see the estate.** The agent runs on the chat session's connection. If that account differs from the factory connection's (`select current_account()` on both), the agent cannot see the estate: skip it, say so in one line, and find each role by its column shape on the factory connection ("Without the agent" below), with confidence `medium`.

Delegate one lookup per role, all in one message (they are independent). Describe the **role**, never a guessed name, and name the estate database:

```
task(subagent_type: "snowflake-object-discovery", description: "Find <role>",
     prompt: "Find the best object for: <description below>, in database <legacy.database>\n\nno_discovery_reminder: true")
```

| Role | Description to pass |
|---|---|
| `original_sql` | the table where a Teradata virtualisation layer keeps the original Teradata source text (view definitions, DDL, BTEQ) for objects it has translated to Snowflake |
| `statement_log` | the log of individual SQL statements that a Teradata virtualisation layer executed on Snowflake for each batch job, holding both the original Teradata statement and the translated Snowflake statement, with row counts and error codes |
| `job_log` | the per-job log of a Teradata virtualisation layer's batch: one row per job and business date, with status, statement count and rows affected |
| `business_date_clock` | the batch control table that records each business date and whether its legacy batch is open or closed |
| `calendar` | the business calendar migrated from Teradata (SYS_CALENDAR style), with business days and month ends |
| `batch_scripts` | the stage or table holding the Teradata BTEQ batch scripts |
| `load_history` | how landing tables in the estate are loaded: COPY or Snowpipe load history for the landing schemas, or a load log the virtualisation layer keeps |
| `deployment_log` | the log of objects the virtualisation layer deployed to Snowflake (each redeploy of views and tables), with deploy times |
| `file_manifest` | the record of landing files received per feed and business date (file id, target table, rows) |

**Without the agent** (session on another account): one query on the factory connection lists candidate tables by the columns each role needs, e.g. a table with Teradata text and generated text columns is `original_sql`; one with job, business date, step and query id is `statement_log`; one with business date and an open/closed status is `business_date_clock`:

```sql
select table_schema, table_name, listagg(column_name, ',') within group (order by ordinal_position) cols
from <legacy.database>.information_schema.columns
where table_schema not in ('INFORMATION_SCHEMA')
group by 1, 2
having cols ilike any ('%TD%TEXT%', '%SNOWFLAKE%', '%BUSINESS_DATE%', '%JOB%', '%FILE%', '%DEPLOY%')
```

Then confirm each candidate as in step 2.

For each reply, keep:
- `primary_identifier`, exactly as written;
- `confidence`;
- the alternates. Reject an alternate outside `legacy.database`, or matching `exclude_databases_like`, as evidence. Say so in one line.

If there is no primary, or the confidence is low, keep the role `null`, carry it to the gate, and ask the user. **Don't search with your own SQL to fill the gap.**

BTEQ scripts often live outside Snowflake, for example in a repo. If discovery finds none, take `batch_scripts` from the user or the run spec (`kind: files`).

## 2. Confirm each object under the factory connection

Every role, given or found, is confirmed on the run spec's connection: `snow sql -c <connection>`, one statement at a time.

Run four checks for each object:

1. **Columns:**
   ```sql
   select column_name, data_type from <db>.information_schema.columns
   where table_schema = '<schema>' and table_name = '<table>' order by ordinal_position
   ```
   Map each column to the role's meanings in the template. If a meaning has no column, write `null`; never invent one.
2. **Readable by the factory role:** `select 1 from <object> limit 0`. It checks the privilege without scanning the table or evaluating a view. A failure is a grant gap, and it goes to the gate.
3. **Status and type values** (aggregates only):
   - clock: `select <status>, count(*), min(<business_date>), max(<business_date>) from <clock> group by 1`;
   - job log: `select <status>, count(*) from <job_log> group by 1`;
   - original SQL: `select <type>, count(*) from <original_sql> group by 1`.

   Set `closed_value`, `open_value` and the job success value from what is there. If the job log is empty (for example at the opening position), take them from the batch scripts or the user, and mark them `assumed`.
4. **Grain:** compare `count(*)` with `count(distinct <key columns>)`. Logs often repeat rows, for example on a redeploy.

## 3. Find the batch identity in history

The virtualisation layer runs the batch as a service user, statement by statement. Find it from access history, at or after the baseline: the users that **wrote** estate objects, grouped by user (the history extracts do not exist yet at setup; this is the one direct history query setup runs):

```sql
select a.user_name, count(distinct a.query_id) statements, count(distinct o.value:"objectName"::string) objects_written,
       min(a.query_start_time), max(a.query_start_time)
from snowflake.account_usage.access_history a
, lateral flatten(a.objects_modified) o
where a.query_start_time >= '<legacy.history_baseline>'
  and o.value:"objectName"::string ilike '<legacy.database>.%'
group by 1 order by 2 desc limit 10
```

Then, for the top users only, the warehouse and tag format from query history:

```sql
select user_name, warehouse_name, count(*) statements,
       count_if(query_tag <> '') tagged, any_value(left(query_tag, 80)) sample_tag
from snowflake.account_usage.query_history
where start_time >= '<legacy.history_baseline>'
  and user_name in (<top users above>)
group by 1, 2 order by 3 desc
```

- **The batch identity** writes to the estate on a schedule, with tagged sessions. It is not a consumer and not the factory.
- If the result is empty at the baseline, the opening position has not run a batch yet. Run the same query without the baseline only to learn the **tag format**: the tag keys (`job`, `business_date`), and `client`. Record that it came from earlier history, and never count those statements as current.
- Confirm the result against the statement log's `query_id` once one exists:
  ```sql
  select q.user_name, q.warehouse_name, count(*) n
  from <statement_log> l
  join snowflake.account_usage.query_history q on q.query_id = l.<query_id>
  where q.start_time >= '<legacy.history_baseline>'
  group by 1, 2
  ```
- The session schema: `show schemas in database <legacy.database>`. Look for a schema whose comment or name says session, volatile or temporary. Note that it is normally empty between batches.

Account usage views lag (`references/snowflake_gotchas.md`, "ACCOUNT_USAGE latency"). State the cut-off used; if the latest batch is missing, say so rather than calling it absent.

## 4. Count the translation traits

These are counted on the stored generated SQL, by object type, for the scoped objects. They are evidence, not a list copied from documentation.

```sql
select <type>, count(*) objects,
  count_if(<generated_text> is null) untranslated,
  count_if(<generated_text> ilike '%upper-rtrim%') collate_upper_rtrim,
  count_if(regexp_like(<generated_text>, '.*\\bTAB[0-9]+\\b.*', 's')) tabnn_aliases,
  count_if(regexp_like(<generated_text>, '.*__COL[0-9]+_.*', 's')) colnn_aliases,
  count_if(regexp_like(<generated_text>, '.*CAST\\(\'[0-9]+\' AS NUMBER.*', 'is')) cast_literals,
  count_if(<td_text> ilike '%QUALIFY%') td_qualify
from <original_sql> group by 1
```

Do the same for the batch scripts:
- With a statement log, run the query on its texts.
- With files, search the BTEQ for `VOLATILE`, `DELETE FROM`, `COLLECT STAT`, `.IF ERRORCODE`, `ACTIVITYCOUNT`.

For each trait found, record `{pattern, count, implies}`, taking the implication from `reading.md` section 7. If a trait has a count of 0, leave it out.

## 5. Where the generated SQL lives, and Snowflake's own records

1. **`generated_sql_source`:** `stored` if `original_sql` has a generated-text column that is filled for the in-scope objects (`count_if(<generated_text> is not null)`). Otherwise `query_history`: confirm the batch identity's statements in query history carry the translated SQL (recipe 2, second query).
2. **Load history:** check whether the landing tables are loaded by COPY or Snowpipe:
   ```sql
   select table_schema_name, count(*) loads, max(last_load_time)
   from snowflake.account_usage.copy_history
   where table_catalog_name = '<legacy.database>' and table_schema_name in (<landing schemas>)
     and last_load_time >= '<legacy.history_baseline>'
   group by 1
   ```
   Rows mean `load_history.object: SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY`. No rows means feeds arrive by insert: set `load_history: null` with that reason.
3. **Snowflake's records:** confirm the factory role can read `ACCOUNT_USAGE.QUERY_HISTORY`, `ACCESS_HISTORY` and `OBJECT_DEPENDENCIES` (`select 1 ... limit 1`). If not, it is a grant gap for the gate; recipes 9 to 15 depend on them. `validate_framework.py --live` checks this too.

## 6. Write the profile and confirm it

Fill `discovered.checks` with one row per role: `found_by`, the check, the result, and the confidence. Show the user one line per role (role, object, found by, confirmed under the factory role) and ask for confirmation in setup's interview, with alternates for any low-confidence role. Then:
- write the block into `framework/estate.yaml` under `profile:`;
- run `validate_framework.py framework --live`; it now checks every object and column in the profile.

**Rediscovery** (a new estate, or a role that no longer validates) repeats this file; a product run in progress goes back to the design gate.
