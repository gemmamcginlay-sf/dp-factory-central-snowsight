# READ: recipes over the estate profile

Every recipe uses the profile's **roles and column meanings**. Substitute `<original_sql.object>`, `<statement_log.columns.job>` and so on from the estate file's `profile:` block (`framework/estate.yaml`), and never hard-code names.

Apply the run spec's history rules to every query: `>= legacy.history_baseline`, exclude `legacy.usage_exclude_roles`, and stay inside `database`.

## Source order

The estate already runs on Snowflake, so read what runs before what was written:

1. **The generated Snowflake SQL and the runtime records** are the primary source. The generated SQL is what executes, and it is what parity is measured against. The statement log, query history, access history, load history and storage metrics show how it behaves: what ran, what it read and wrote, how long it took, who reads the results, and how the data grows.
2. **The Teradata text** (and BTEQ scripts in `batch_scripts`) is secondary. Use it only:
   - for readable names and intent where the generated SQL carries translation aliases (`TABnn`, `__COLnn_`);
   - for objects with no generated text (untranslated, recipe 1);
   - to name the Teradata behaviour behind an emulated construct (recipe 7).

   Never read a BTEQ file or `TD_SOURCE_TEXT` before the generated SQL of the same object; a rule taken from them is marked as such and tested on the data before the design uses it.

Where the generated SQL is not stored (the layer translates at runtime only), read it from query history: the profile's `generated_sql_source` says which applies (recipe 2).

## 1. Translated-object inventory (section 01)

```sql
select <type>, <database>, count(*) objects,
       count_if(<generated_text> is null) untranslated,
       round(avg(length(<td_text>))) avg_td_chars,
       round(avg(length(<generated_text>))) avg_generated_chars
from <original_sql.object>
group by 1, 2 order by 1, 2
```

Untranslated objects are risks: the virtualisation layer may handle them at runtime, or not at all. Generated text much longer than the Teradata text is normal (casts, collations, aliases).

## 2. The generated SQL of an object (sections 01 and 02)

With `generated_sql_source: stored`:

```sql
select <generated_text>, <td_text>
from <original_sql.object>
where <database> = '<TD database>' and <object> = '<object>'
```

With `generated_sql_source: query_history`, take the latest statement the batch identity ran against the object:

```sql
select query_text, start_time
from snowflake.account_usage.query_history
where user_name in (<batch_identity.service_users>)
  and start_time >= '<history_baseline>'
  and query_text ilike '%<db>.<schema>.<object>%'
order by start_time desc limit 1
```

Rules are read from the generated SQL: it is what runs. Look at the Teradata text only where the source order above says to, and say which one a rule came from.

## 3. A job's statements for a business date (section 02: batch logic)

```sql
select <step>, <rows>, <error>, <generated_text> generated_statement
from <statement_log.object>
where <job> = '<JOB>' and <business_date> = '<date>'
order by <step>
```

This is the batch as executed: the order of statements, rows affected by each, and failures. **When the statement log is `null` or empty for the dates you need** (common at the opening position of a synced estate), read the same statements from query history, which is the default fallback:

```sql
select start_time, query_text, rows_produced, rows_inserted, rows_deleted, error_code
from snowflake.account_usage.query_history
where user_name in (<batch_identity.service_users>)
  and regexp_substr(query_tag, '<job key>=([^;]+)', 1, 1, 'e') = '<JOB>'
  and regexp_substr(query_tag, '<business date key>=([^;]+)', 1, 1, 'e') = '<date>'
order by start_time
```

The BTEQ script text (`batch_scripts`) is read only for names and intent, after the generated statements (source order).

## 4. Batch health per business date (sections 01, 02 and 04)

```sql
select <business_date>, count(*) jobs,
       count_if(<status> <> '<status_values.success>') not_ok,
       sum(<rows>) rows_affected, max(<ended_at>) last_end
from <job_log.object>
where <business_date> >= '<from>'
group by 1 order by 1
```

Cross-check with the clock: every closed business date should have its jobs complete.

```sql
select c.<business_date>
from <business_date_clock.object> c
left join <job_log.object> j on j.<business_date> = c.<business_date>
where c.<status> = '<closed_value>'
group by 1
having count(j.<job>) = 0
```

A closed date with no jobs is **normal for the opening position**: history synced, not batch-run. On any later date it is a gap to raise.

## 5. Errors, classified (sections 01 and 02)

```sql
select <error>, count(*) statements, count(distinct <job>) jobs, any_value(left(<td_text>, 120)) sample_statement
from <statement_log.object>
where <error> <> 0 and <business_date> >= '<from>'
group by 1 order by 2 desc
```

Look up the Snowflake error codes. Typical virtualised-batch failures and what they mean for hop 2:

| Symptom | Meaning for hop 2 |
|---|---|
| Numeric cast fails on a text column | Non-numeric values in a feed; needs an explicit cast rule plus a reject path in the source-aligned layer |
| Function or precision not translatable | A Teradata construct the layer can't emulate; rebuild the intent explicitly |
| No current schema / object not found in a session | A session-setup gap in the virtualised batch; not carried into dbt (fully qualified models) |

## 6. Which batch statements wrote which tables (section 02: lineage)

Join the statement log's query ids to Snowflake's access history, so each legacy job step is linked to the tables it **wrote** and **read**:

```sql
select l.<job>, l.<step>, w.value:"objectName"::string written_object, count(*) n
from <statement_log.object> l
join snowflake.account_usage.access_history a on a.query_id = l.<query_id>
, lateral flatten(a.objects_modified) w
where l.<business_date> = '<date>'
group by 1, 2, 3 order by 1, 2
```

Use `base_objects_accessed` for what each step **read**. Together, these rebuild the batch's internal lineage (landing → work tables → marts) from what actually ran, not from parsing scripts. Combine with `GET_LINEAGE` (the `lineage` skill) for the views. Without a statement log, filter `access_history` on the batch service user and the query tag instead.

## 7. Translation traits: hidden Teradata semantics (section 02)

Each trait recorded in the profile implies a rule that hop 2 must make **explicit** in the source-aligned layer, and **test**:

| Trait in the generated SQL | What Teradata was doing | Explicit hop 2 rule |
|---|---|---|
| `COLLATE '…upper-rtrim'` on comparisons | NOT CASESPECIFIC, blank-padded compares | `upper(trim(x))` on the compared codes; unit test with mixed case and trailing blanks |
| Generated `TABnn` / `__COLnn_` aliases | none: an artefact of translation | Use the Teradata text for names and intent |
| Explicit `CAST('n' AS NUMBER…)` literals | implicit numeric conversion | Type the column once in the source-aligned layer; reject non-numeric values |
| Date-integer arithmetic (1900 base) | Teradata dates stored as integers | Native `date` types; test month and year boundaries |
| Temporary tables in a session schema | VOLATILE tables between BTEQ steps | Intermediate dbt models (often ephemeral or CTEs), not temporary tables |
| DELETE-then-INSERT reloads | full reload of a business date | Incremental `delete+insert` on business key plus date |
| SET-table duplicate discard (EXCEPT) | SET tables silently drop duplicate rows | Explicit dedupe with a recorded rule ("latest delivery wins") |

## 8. Business date: always from the clock

```sql
select max(<business_date>)
from <business_date_clock.object>
where <status> = '<closed_value>'
```

Never use `current_date`. When the run spec says `test_harness.simulated_clock: true`, business dates ahead of the wall clock are expected.

## 9. Batch cost and runtime (sections 01, 02 and 06)

Join the statement log's query ids to query history. Without a statement log, filter query history on the batch identity and the query-tag job key.

```sql
select l.<job>, count(*) statements,
       round(sum(q.total_elapsed_time) / 1000) elapsed_s,
       round(sum(q.bytes_scanned) / power(1024, 3), 2) gb_scanned,
       any_value(q.warehouse_name) warehouse, any_value(q.warehouse_size) size
from <statement_log.object> l
join snowflake.account_usage.query_history q on q.query_id = l.<query_id>
where l.<business_date> = '<date>'
group by 1 order by elapsed_s desc
```

This is the legacy baseline the new product is compared with in section 06, and it shows which steps dominate (section 02: where incremental builds or clustering matter). For credits, attribute warehouse metering to the batch window; say it is an estimate.

## 10. Column-level usage (sections 01 and 02)

Which columns consumers actually read, from access history, excluding the batch identity, the factory and `legacy.usage_exclude_roles`:

```sql
select o.value:"objectName"::string view_name, c.value:"columnName"::string column_name,
       count(distinct a.query_id) queries, count(distinct a.user_name) users, max(a.query_start_time) last_read
from snowflake.account_usage.access_history a
, lateral flatten(a.direct_objects_accessed) o
, lateral flatten(o.value:"columns") c
where a.query_start_time >= '<history_baseline>'
  and o.value:"objectName"::string ilike '<legacy.database>.%'
  and a.user_name not in (<batch_identity.service_users>, <excluded users>)
group by 1, 2 order by 1, 3 desc
```

A column no consumer reads is a candidate to retire in the mapping (section 02), with the count as evidence. A view with no reads at all is a retire candidate (section 01).

## 11. Report query patterns (sections 02 and 05)

How consumers query each view: the filters, groupings, joins and aggregates, counted. Never show literal values from the query text.

```sql
select query_parameterized_hash, count(*) runs, count(distinct user_name) users,
       any_value(left(regexp_replace(query_text, '''[^'']*''', '?'), 400)) query_shape
from snowflake.account_usage.query_history
where start_time >= '<history_baseline>'
  and warehouse_name = '<legacy.consumer_warehouse>'
  and query_text ilike '%<db>.<schema>.<view>%'
  and user_name not in (<batch_identity.service_users>, <excluded users>)
group by 1 order by 2 desc limit 20
```

Read each shape for: the columns in `where` (filters), `group by` (dimensions), aggregated columns (measures), and joins to other views. These set the BDP grain (section 02), and seed the semantic view's dimensions and metrics and the agent's test questions (section 05).

## 12. Feed arrival times (section 03)

When each landing table is loaded per business date. With `load_history` set:

```sql
select table_name, count(*) loads, min(last_load_time) first_load, max(last_load_time) last_load,
       sum(row_count) rows_loaded, count_if(status <> 'LOADED') not_loaded
from <load_history.object>
where last_load_time >= '<history_baseline>' and schema_name in (<landing schemas>)
group by 1 order by 1
```

With `load_history: null`, use the job log's first load step per business date, or the first insert into each landing table in access history (`objects_modified`). The spread of arrival times sets the source freshness thresholds (`warn_after`, `error_after`).

## 13. Volumes and growth (sections 02 and 04)

```sql
select table_schema, table_name, row_count, round(bytes / power(1024, 2)) mb, last_altered
from <legacy.database>.information_schema.tables
where table_schema in (<consumer + landing schemas>) and table_type = 'BASE TABLE'
order by bytes desc
```

For growth, count rows per business date on the largest tables. Volumes inform materialisation (section 02) and how large a reconciliation tolerance needs to be (section 04).

## 14. View-to-view dependencies (section 02)

Declared dependencies, including views no one queried in the history window:

```sql
select referencing_object_name, referencing_object_domain, referenced_database, referenced_schema,
       referenced_object_name, referenced_object_domain
from snowflake.account_usage.object_dependencies
where referencing_database = '<legacy.database>'
  and referencing_schema in (<consumer + landing schemas>)
```

Combine with `GET_LINEAGE` and recipe 6. Object dependencies show what a view is built on even when access history has nothing for it.

## 15. Executable legacy baseline (section 04)

When a legacy view is time-variant (its result changes with the clock) or its tables are overwritten daily, compare against the generated SQL itself, run for the business date. Run it read-only on the estate, as the factory role, and keep the result in the factory database.

The stored generated text is usually the whole `CREATE VIEW ... AS <query>` statement, with schema-qualified names and no database. Take the query after `AS`, set the session's database to `legacy.database` (or qualify the names), and check it with `explain using text <query>` before running it:

```sql
create or replace transient table <factory.database>.RUN.LEGACY_BASELINE_<view>_<yyyymmdd> as
<query from the view's generated SQL, with the business date fixed to '<date>'>
```

Record the SQL used in the parity record. This writes only to the factory database, never to the estate. Drop the baseline tables when the run is signed off.

## Meaning, not just counts (recipes 16 to 20)

Counts say how big and how busy the estate is. These recipes say what it **means**: which entities exist, how they relate, how each column is derived, and which reference data is shared. Framework mode (section 00) and section 02 use them. Where the estate declares no meaning (no comments, no constraints: common after a Teradata move), the agent infers it from SQL, lineage and values, and marks each inference as **agent** on the gate card with the evidence behind it.

## 16. Declared meaning (sections 00 and 02)

Collect everything the estate states about itself before inferring anything:

```sql
select table_schema, table_name, column_name, comment from <legacy.database>.information_schema.columns
where comment is not null and comment <> '' and table_schema in (<schemas>);
select table_schema, table_name, constraint_type, constraint_name from <legacy.database>.information_schema.table_constraints
where table_schema in (<schemas>);
select <object>, regexp_substr(<td_text>, '(UNIQUE\\s+)?PRIMARY\\s+INDEX\\s*\\(([^)]*)\\)', 1, 1, 'is', 2) primary_index,
       <td_text> ilike '%UNIQUE PRIMARY INDEX%' is_unique
from <original_sql.object> where <type> = 'TABLE';
select object_name, column_name, tag_name, tag_value from snowflake.account_usage.tag_references
where object_database = '<legacy.database>' and deleted is null;
```

- A Teradata **UNIQUE PRIMARY INDEX** is a declared key; a non-unique PRIMARY INDEX is the distribution column, often the entity key but not proof of grain: test it (`count(*)` vs `count(distinct)`).
- Teradata `TITLE`, `FORMAT` and `COMMENT` clauses in the original DDL are business labels: use them as column descriptions.
- Classification results (section 02, or `SYSTEM$CLASSIFY` in framework mode on a sample of tables) give semantic categories (name, email, account number, national id): they identify **party** and **account** entities.

## 17. Join graph: how entities relate (sections 00 and 02)

Extract the joins of a long generated view in SQL (the text can be 10,000+ characters; generated SQL quotes every identifier, and Snowflake regex has no lookahead). Split on the keywords, strip the aliases, keep the pieces:

```sql
select <database> || '.' || <object> obj, j.index n,
       left(regexp_replace(regexp_replace(j.value::string, '"TAB[0-9]+"\\.', ''), '"', ''), 260) piece
from <original_sql.object>,
     lateral flatten(split(regexp_replace(<generated_text>, ' (LEFT JOIN|INNER JOIN|JOIN|FROM|WHERE|GROUP BY) ', '~\\1 '), '~')) j
where <type> = 'VIEW' and j.index > 0
  and regexp_like(j.value::string, '^(LEFT JOIN|INNER JOIN|JOIN|FROM|WHERE|GROUP BY) "?[A-Z(].*', 's')
order by 1, 2
```

The same split on `'(AS "?[A-Z0-9_]+"?), '` lists a statement's column expressions one per row (staging `CREATE TEMPORARY TABLE ... AS (SELECT ...)`).

The relationships the estate actually uses, from three sources, strongest first:
1. **Joins in the generated SQL** of views and batch statements: read each `JOIN ... ON a.x = b.y` and record the edge `table.column = table.column`, with the object it came from.
2. **Joins in report queries** (recipe 11 shapes): the same, for what consumers join themselves.
3. **Co-access**: tables read together in the same query, which also catches joins hidden in views:

```sql
select least(t1, t2) table_a, greatest(t1, t2) table_b, count(*) queries
from (
  select a.query_id, b1.value:"objectName"::string t1, b2.value:"objectName"::string t2
  from snowflake.account_usage.access_history a
  , lateral flatten(a.base_objects_accessed) b1
  , lateral flatten(a.base_objects_accessed) b2
  where a.query_start_time >= '<history_baseline>'
    and b1.value:"objectName"::string ilike '<legacy.database>.%'
    and b2.value:"objectName"::string ilike '<legacy.database>.%'
    and b1.value:"objectName"::string < b2.value:"objectName"::string)
group by 1, 2 order by 3 desc
```

The result is an entity-relationship graph: tables are nodes, join columns are edges, query counts are weights. A table many others join to on the same key is a **dimension candidate**; a table that joins to several dimensions at a business-date grain is a **fact candidate**. Draw it as a mermaid diagram on the gate card.

## 18. Key overlap: the same entity across sources (sections 00 and 02)

Two columns that hold the same entity's key share values. For each candidate pair from recipe 17 (or same-named key columns in different source systems):

```sql
select count(distinct a.<key_a>) a_keys, count(distinct b.<key_b>) b_keys,
       count(distinct iff(b.<key_b> is not null, a.<key_a>, null)) shared_keys
from <table_a> a left join (select distinct <key_b> from <table_b>) b on b.<key_b> = a.<key_a>
```

- `shared_keys / a_keys` near 1: `a` references `b` (a foreign key the estate never declared).
- High overlap both ways: the same entity mastered in two places, a conformed dimension that needs key harmonisation.
- No overlap with the same column name: a different entity, or a different key format per source (compare formats: length, prefix, numeric or not, with `regexp_like` counts).

## 19. Column lineage: how each column is derived (sections 00 and 02)

Access history records which source columns each written column came from, for every statement the batch ran:

```sql
select o.value:"objectName"::string target_table, c.value:"columnName"::string target_column,
       s.value:"objectName"::string source_table, s.value:"columnName"::string source_column, count(*) writes
from snowflake.account_usage.access_history a
, lateral flatten(a.objects_modified) o
, lateral flatten(o.value:"columns") c
, lateral flatten(c.value:"directSources") s
where a.user_name in (<batch_identity.service_users>) and o.value:"objectName"::string ilike '<legacy.database>.%'
group by 1, 2, 3, 4 order by 1, 2
```

- A target column with one source column of the same name is a **pass-through**.
- One with several sources, or a different name, is a **derivation**: read the statement (recipe 3) for the rule.
- Columns in different marts derived from the same source column are the same business element: one definition, implemented once (the business layer).

Use it with recipe 6 (object level) for the full batch lineage. Before the first batch since the baseline, use earlier history to learn the shape only, and say so.

**When the batch stages through session tables** (emulated VOLATILE tables in `batch_identity.session_schema`), access history links each mart column only to the session table it was copied from, and the landing-to-mart column lineage is broken: neither `directSources` nor `baseSources` reaches the landing columns. Say so in one line, and derive the column lineage by reading the batch statements in order (recipe 3): landing → session table → mart.

## 20. Shared code lists and reference data (sections 00 and 02)

Code columns (short, low-cardinality text, named `*_CD`, `*_CODE`, `*_TYPE`, `*_IND`, or classified as non-PII) that hold the **same value set** in different tables or subject areas are one code list: reference data to master once.

```sql
select '<table>.<column>' code_column, count(distinct <column>) values_, array_agg(distinct <column>) within group (order by <column>) value_set
from <table> group by 1
```

Run it for the candidate columns (cap at 50 distinct values; never for classified columns), then compare value sets: equal or contained sets are the same code list. Also note case and padding variants of the same codes (`'gbp'`, `'GBP '`): a source-aligned cleaning rule.

## 21. Audience copies: what differs (sections 00 and 02)

An audience copy (the same view in a `_BI` or `_RFB` schema) may filter rows, drop columns, or carry a diverged rule. Compare the generated SQL of the copies after normalising the translation aliases, in SQL:

```sql
with v as (
  select <schema> s, regexp_replace(regexp_replace(<generated_text>, '"TAB[0-9]+"', '"T"'), '"__COL[0-9]+_[0-9]+"', '"C"') sql_norm
  from <original_sql.object>
  where <database> = '<TD database>' and <object> = '<view>')
select a.s, b.s, a.sql_norm = b.sql_norm identical, editdistance(a.sql_norm, b.sql_norm) chars_different
from v a join v b on a.s < b.s
```

Where they differ, read both for the difference (a `WHERE` on the audience column is row access; a different `CASE` or `COALESCE` is a diverged rule, decided at gate 02). Then measure it on the data: rows per audience value, and rows where the copies disagree on the shared columns.
