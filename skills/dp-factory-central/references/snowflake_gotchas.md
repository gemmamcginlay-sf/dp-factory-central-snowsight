# Snowflake / dbt gotchas (verified live)

Cortex Code writes the SQL itself. These are the traps that cost a failed attempt when this skill was tested in a real account.

| Area | Gotcha | Use instead |
|---|---|---|
| Lineage | `GET_LINEAGE('<db>.<s>.<view>', 'VIEW', ...)` fails: "does not exist" | Domain `'TABLE'` for views too |
| Lineage | Object lineage stops at the virtualisation layer's session tables (emulated VOLATILE): upstream of a mart is often distance 1 only | Build landing-to-mart edges from the generated batch statements (recipe 6) |
| Lineage | `GET_LINEAGE` also lists the factory's own profiling queries as dependants | Ignore the factory and target databases when judging "retire" |
| Ad hoc DMFs | `select snowflake.core.accepted_values(select ...)` does not compile | `count_if(<col> not in (...))` |
| Ad hoc DMFs | `duplicate_count(select <number>::varchar ...)` fails on the cast | Pass the column as-is (NUMBER or VARCHAR both work) |
| Ad hoc DMFs | `freshness(select current_timestamp() ...)` fails on a computed TIMESTAMP_LTZ | Pass a real date/timestamp column |
| Ad hoc DMFs | `duplicate_count` on a computed key (`a::varchar \|\| b`) fails: "Invalid argument types" | Composite keys: `count(*) - count(distinct a, b)` |
| Ad hoc DMFs | `snowflake.core.row_count(select col from t)` fails: it takes no column, and `row_count(select from t)` is a syntax error | `select count(*)` ad hoc; attached, `on ()` |
| Classification | `SYSTEM$CLASSIFY` returns an OBJECT wrapped in `classification_result` (verified 2026-12); `parse_json` on it fails | `select f.key, f.value:"recommendation":"semantic_category"::string from table(result_scan(last_query_id())) r, lateral flatten(r.$1:"classification_result") f` |
| DMF expectations | `alter data metric function ... set expectation (expression => ..., name => ...)` is a syntax error | `alter table <t> modify data metric function <fn> on (<col>) add expectation <name> (value = 0)`; `on ()` for ROW_COUNT; check with `system$evaluate_data_quality_expectations(ref_entity_name => '<t>')` |
| DMF expectations | Expectation names are identifiers: `DQ-07` fails | `DQ_07` (dq_rules.py writes it) |
| DMFs | A DMF runs as the table owner, so it counts every row whatever the row access policy | Expected: a DMF measures the table, the role proof measures what consumers see |
| Contacts | `grant usage on contact` is invalid | `grant apply on contact <fqn> to role <r>`; a contact the factory role created needs no grant |
| Classification | `alter database ... set classification_profile` succeeds, but SHOW DATABASES / SHOW SCHEMAS do not display it | Verify by classifying a table and reading `DATA_CLASSIFICATION_LATEST` |
| Classification | `SYSTEM$CLASSIFY` with a profile whose `auto_tag` is true writes tags | On the legacy estate pass `{'auto_tag': false}`; attach the profile only to the target |
| Iceberg (dbt) | `table_format: iceberg` with `external_volume: SNOWFLAKE_MANAGED` → "BASE_LOCATION property is not supported for Iceberg tables using Snowflake Managed Storage" (dbt 1.9.4 and 1.12.3 in dbt Projects) | Use the organisation's external volume (dbt sets the base location) |
| Iceberg (dbt) | Contract `varchar(n)`, `timestamp_ntz(3)`, `timestamp_tz` on an Iceberg model fail the build | `varchar`, `timestamp_ntz(6)` / `timestamp_ltz(6)` (9 on v3) |
| Iceberg | `alter table ... set tag` / `add row access policy` on an Iceberg table | `alter iceberg table ...`; DMFs still use `alter table` |
| Iceberg | `system$verify_external_volume` → `"success": false` ... `sts:AssumeRole` | The storage trust policy does not let Snowflake's principal assume the role: the administrator fixes it |
| dbt Projects | `snow dbt execute ... source freshness` → "No such command 'source'" | `EXECUTE DBT PROJECT <obj> ARGS='source freshness'` via SQL |
| dbt Projects | `snow dbt` options must come **before** the project name | `snow dbt execute -c <conn> --database <db> --schema <s> <PROJECT> build` |
| dbt Projects | Default dbt is 1.9.x: test arguments go directly under the test name; there is no `arguments:` key | `- matches_legacy_rows: {legacy: ..., keys: ...}` |
| dbt Projects | `snow dbt deploy` ignores `dbt_projects_profiles.yml` before Snowflake CLI 3.25 ("profiles.yml does not exist"; seen on 3.15) | Upgrade the CLI, or `zsh skill/scripts/deploy_dbt.sh` (stage upload + `CREATE DBT PROJECT ... FROM '@<stage>'`) |
| dbt Projects | `snow dbt execute ... --vars '{...}'` / `--warn-error-options '{...}'`: the CLI strips the JSON quotes ("'{error:' is not valid YAML") | `execute dbt project <obj> args = '... --vars ''{k: v}''';` from a `.sql` file |
| dbt Projects | Unit tests on incremental models do not parse in dbt 1.9 without an override | `overrides: {macros: {is_incremental: false}}` on each such unit test |
| dbt Projects | Unit-test fixture values are cast to the source column type: `'DR '` into `VARCHAR(2)` silently becomes NULL | Keep fixture values within the landing column's length |
| dbt Projects | A custom generic test that aliases `{{ model }}` fails once a `config: where` is added (dbt wraps the model in an aliased subquery) | Select from `{{ model }}` through a CTE (all `dpf_` tests do) |
| dbt Projects | A unit test on an incremental model that mocks `this` fails on the model's first build ("Not able to get columns … from relation") | First build with `--exclude-resource-type unit_test`, then build normally |
| dbt Projects | `--quiet` works but suppresses the output you need as evidence | Leave it off; use `--warn-error-options '{"error": ["NoNodesForSelectionCriteria"]}'` to catch selector typos |
| dbt Projects | Default schema naming appends the custom schema to the target schema (`<target>_<custom>`) unless the project overrides `generate_schema_name` | Use the template's `generate_schema_name` macro; check the actual schema before querying |
| dbt Projects | Stored test failures go to `<target db>.DBT_TEST__AUDIT` | Query that schema; the dbt output prints the exact query |
| Policies | `IS_ROLE_IN_SESSION` sees secondary roles, so an operator holding many roles sees everything | `use secondary roles none` when testing a persona |
| Policies | Any recreate (a `--full-refresh` of an incremental model, or a dynamic-table recreate) drops a row-access policy attached outside dbt | Re-bind after every full refresh (section 04) |
| Policies | A NULL audience value is visible to whichever roles the policy body grants (often every `'*'` entitlement), not "nobody" | Read the policy body and the entitlement table before stating who sees what |
| Agents | `create or replace agent` drops its grants | Grant usage in the same `.sql` file |
| Semantic views | The `reflect_semantic_model` tool runs on the chat session's connection, which may not see the target | `call system$create_semantic_view_from_yaml('<db>.<schema>', $$<yaml>$$, true)` on the factory connection |
| Dynamic tables | dbt does not recreate a DT when only its SQL changes; a compile-time literal date freezes it | Read the business date from the batch-clock table inside the SQL |
| Masking | Masking a table that a DT or model reads (as the non-privileged builder role) materialises masked values downstream or breaks refresh | Masking-driving tags only on the terminal table; views inherit |
| CLI in zsh | `O="-c conn --role R"; snow ... $O` passes one argument | Use an array: `O=(-c conn --role R)` |
| Shell (zsh) | `echo =====` fails: zsh expands `=word` as a command path ("==== not found") | Use `echo '-----'` or `printf '\n'` as a separator; read several files with separate commands |
| Shell (zsh) | `!` inside a double-quoted `-q "..."` triggers history expansion ("event not found") | Put the SQL in a `.sql` file and use `-f` |
| Shell (zsh) | An unmatched glob (`*.sql` in an empty folder) aborts the command ("no matches found") | `find ... -name '*.sql'`, or `setopt nonomatch` in scripts |
| Shell (zsh) | Heredocs (`<<'EOF'`) can leave the tool's shell waiting for input | Write a file with the file tool, then run it |
| Shell (zsh) | A command that starts with a bare `cat`, `cat > /dev/null` or another stdin reader waits for keyboard input and stalls the session | Never read stdin; write files with the file tool |
| Shell (zsh) | `rm` with a `*` glob (even `rm -f dir/*`) asks "sure you want to delete all? [yn]" and stalls the session | Never glob-delete; write to a new folder, or delete named files |
| Shell (zsh) | Multi-line `python -c "..."` or `-q "..."` with nested quotes leaves the shell at a `dquote>` prompt | Write a `.sql` / `.py` file with the file tool and run it (`snow sql -c <conn> -f <file>.sql`) |
| Command runner | Chained commands (`cd x && a && b`) may be simplified or partly dropped by the runner | One command per call, absolute paths, no `cd` |
| Command runner | A file write and the command that reads it, sent in parallel, can run in the wrong order | Write the file first; run the command in the next call |
| Snowflake CLI | `snow sql --format json` returns a flat list for one statement, but a list of lists for several | One statement per call when parsing JSON; or handle both shapes |
| Snowflake CLI | Default table output wraps wide text columns into very tall tables | Select fewer columns or `left(col, 80)`; for the full result, query the saved result table (`RUN.ANALYSIS_RESULTS`, `RUN.LAKE_RESULTS`), never a CSV |
| Usage | The consumer warehouse also carries admin and operator queries (ACCOUNTADMIN, factory, your own user), which inflate consumer counts | Filter with `legacy.usage_exclude_roles` and exclude `current_user()` |
| History | Query and access history outlive the objects: after a rebuild or rename, old history shows consumers of schemas that no longer exist, plus old batch failures | Filter every history query on `start_time >= legacy.history_baseline` |
| History | Query tags in this estate are `app=..;report=..;bd=..` (`legacy.query_tag_format`), not JSON | `regexp_substr(query_tag, 'app=([^;]+)', 1, 1, 'e')` |
| Dependencies | Matching view names in SQL text gives false positives, because audience copies share names across schemas | `GET_LINEAGE`, or exact `<db>.<schema>.<object>` matches |
| Generated SQL | AIM-V quotes identifiers in stored and logged SQL (`"VT_CBA_STG"`, `"TAB12"."COL"`); a regex without the quotes matches nothing, silently. Snowflake regex has no lookahead `(?=` | Allow optional quotes (`"?NAME"?`); split on keywords with `split` + `flatten` instead of lookahead |
| Generated SQL | Long view texts are truncated when read back through a JSON file viewer | Extract the parts you need in SQL (`substr`, `split` + `flatten`, `left(piece, 260)`) |
| dbt YAML | `data_type: number(38,0)` inside a flow mapping `{...}` splits on the comma; dbt then generates invalid SQL ("unexpected 'as'") | Quote it: `data_type: "number(38,0)"` |
| dbt contracts | `data_type: number` (no scale) on an enforced contract casts to NUMBER(38,0): balances round to integers, rates become 0 | Always give the scale: `"number(18,2)"`, `"number(18,10)"` |
| dbt sources | A table-level `schema:` inside a source is ignored; dbt uses the source name as the schema | One dbt source per schema |
| dbt access | `+access: private` without a group blocks every ref ("private to the '' group") | `protected` inside one project |
| dbt incremental | `where a or b {% if is_incremental() %} and c {% endif %}` reads as `a or (b and c)` on incremental runs; a first build hides it | Parenthesise the base filter; test one incremental run before the gate |
| dbt selectors | Facades tagged `legacy_parity` are skipped by `--exclude tag:legacy_parity`; parity then runs against missing views | Tag facades `facade`; tag only parity tests `legacy_parity` |
| Tasks | Child tasks created suspended never run, even when the root is executed by hand | `alter task <child> resume` (children first); keep the root without a schedule so it runs only on `execute task` |
| Grants | Enforced-contract BDP views are rebuilt without their grants (`copy_grants` off): every build drops `grant select on all views`, silently. A consumer report fails the next morning | `grant select on future views in schema <bdp schema>` (and the SHARED bdp schema) to the reader roles, and re-run the role proof after any rebuild |
| Legacy joins | A legacy view may join on the id only across sources (e.g. LMS accounts take their CBA balance under the same id). A "fix" to the surrogate key drops those rows | Treat legacy join keys as requirements; prove any change with parity first |
| SQL | Reserved words used as aliases fail to compile, e.g. `... ) distinct` or `... ) sample` | Use `n_distinct`, `sample_sql`, etc. |
| SQL | There is no `COUNT_DISTINCT_IF` | `count(distinct iff(<cond>, x, null))` |
| SQL | `lateral flatten` before a `join` fails with "invalid identifier" | `from a join b on ... , lateral flatten(a.col) f` |
| SQL | `LIKE` with `\_` escapes in a `.sql` file run by the CLI is fragile | `startswith(col, 'X_')` or `regexp_like` |
| History | `ACCOUNT_USAGE` views lag (table below) | Don't conclude "no reads" or "no batch" from the latest hours; state the cut-off used |
| Keys | A key-coverage test on the join the column names suggest can be wrong (e.g. LMS customers are looked up under CBA in the xref) | Read the batch's join first (recipe 3), then test that join |
| Run record | A record comment ("X does not exist") can be out of date | Trust only `validate_framework.py --live`; change the run record or framework only from a gate decision, with `run_state.py set` (logged in `record_changes.md`) |
| Workspace | Workspace guidance (e.g. AGENTS.md "use warehouse X") targets the session's own connection | Inside a dp-factory run, the run record's connection and warehouses win (SKILL.md, "Precedence") |
| Snowflake CLI | `snow connection list` fails when `connections.toml` has a top-level key (e.g. `default_connection_name`) | Test the connection with `snow sql -c <conn> -q "select current_role()"` |
| Roles | A connection whose default role is ACCOUNTADMIN makes every check run as admin, so visibility and policy behaviour are not the product's | Use the factory connection; switch role only for persona tests (`assets/sql/role_proof.sql`, `ai_vs_bi.py`) |
| DDL | `alter table ... add column if not exists c varchar default x` fails with "ambiguous column" when c already exists | Add the column without DEFAULT, then backfill with an update |
| DDL | `alter schema <db>.<s> rename to <new>` (unqualified target) moves the schema into the session's **current database** | Always qualify the target: `rename to <db>.<new>` |
| Python connector | `executemany` cannot do `INSERT ... SELECT parse_json(%s)` | Stage into a temp table, then `INSERT ... SELECT parse_json(col)` |

## ACCOUNT_USAGE latency

| View | Latency | Used by |
|---|---|---|
| `ACCESS_HISTORY` | about 45 minutes (up to 3 hours) | `AH_EXTRACT`, setup batch identity and consumers |
| `QUERY_HISTORY` | about 45 minutes | `QH_EXTRACT`, setup batch identity |
| `OBJECT_DEPENDENCIES` | up to 3 hours | recipe 14 |
| `QUERY_ATTRIBUTION_HISTORY` | up to 8 hours; very short queries are not listed | section 06 cost |
| `DATA_CLASSIFICATION_LATEST` | updated after each classification run, not live | section 00 and 02 classification |

Every step that reads one of these states the cut-off it used: the extract's `extracted_at` (or the query time) minus the latency, e.g. "history to 2026-12-21 09:15 UTC". A batch or a read after the cut-off is "not yet visible", never "absent". For the factory's own builds, `information_schema.query_history_by_warehouse` has no lag (latest 10,000 queries, 7 days).
