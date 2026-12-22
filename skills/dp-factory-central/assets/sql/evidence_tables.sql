-- dp-factory evidence tables: the proof every gate card and the run report draws from.
-- Created by the factory role in the run location (<loc.run>: prereqs.py show). Each section fills its tables with `insert ... select` from a
-- .sql file in <RUN>/evidence/, so every number on a page is a query result with its query id. Rows are keyed by run_id;
-- a re-measure deletes that run's rows for the table first (delete + insert in the same file), so the latest is kept.
-- Pages read them through render_gate.py / render_report.py and keep a snapshot (<RUN>/evidence/snapshot.json).
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:<section>:<file>';

create table if not exists <loc.run>.EVIDENCE_QUERIES (
  run_id string, evidence_id string, section string, purpose string, sql_file string,
  query_id string, role_name string default current_role(), executed_at timestamp_ltz default current_timestamp());

-- headline counts every page cites (dq_rules, models_fdp, models_bdp, tests_total, parity_dates, reports_ready, ...)
create table if not exists <loc.run>.RUN_FACTS (
  run_id string, fact_key string, value_num number(38,4), value_text string, section string, label string,
  query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04: legacy view vs new (facade) per view and business date
create table if not exists <loc.run>.PARITY_BY_DATE (
  run_id string, view_name string, business_date date, legacy_rows number, new_rows number,
  amount_column string, legacy_amount number(38,2), new_amount number(38,2), ledger_id string,
  query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04 / report: rows and money at each layer for one business date, with the reason for each step's difference
create table if not exists <loc.run>.RECON_FUNNEL (
  run_id string, business_date date, step_order number, layer string, object_name string,
  row_count number, amount number(38,2), amount_currency string, reason string,
  query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04: R1..R4 repeat runs, per incremental model
create table if not exists <loc.run>.REPEAT_RUNS (
  run_id string, repeat_run string, how string, model string, dbt_query_id string,
  pass_count number, warn_count number, error_count number,
  row_count number, distinct_keys number, measure_sum number(38,6), max_date date, matches_r1 boolean, row_hash number,
  measured_at timestamp_ltz default current_timestamp());

-- gate 05: what each consumer role sees, against the legacy audience copy it replaces
create table if not exists <loc.run>.ROLE_PROOF (
  run_id string, role_name string, object_name string, business_date date, row_count number, entities string,
  masked_columns number, legacy_object string, legacy_rows number, matches boolean, note string,
  as_role_query_id string, legacy_query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- gates 01, 04, report: every consumer report and whether it can move off the legacy view
create table if not exists <loc.run>.REPORT_MIGRATION (
  run_id string, report_id string, report_name string, tool string, owner_role string, legacy_view string,
  new_source string, replay_result string, legacy_value string, new_value string, params_confirmed boolean,
  replay_query_id string, legacy_query_id string, new_query_id string,
  ready boolean, reason string, measured_at timestamp_ltz default current_timestamp());

-- every departure from the skill or protocol, and every open breach: shown at the top of the cards and report
create table if not exists <loc.run>.EXCEPTIONS (
  run_id string, exception_id string, gate string, what string, impact string, owner_role string,
  due_date date, status string, raised_at timestamp_ltz default current_timestamp(), closed_note string);

-- items one gate defers to a later one: each must be closed or carried on the next card
create table if not exists <loc.run>.CARRIED_ITEMS (
  run_id string, item_id string, what string, owner_role string, raised_gate string, due_gate string, closed_gate string,
  outcome string, status string, recorded_at timestamp_ltz default current_timestamp());

-- gate 02: what each value-changing decision changes in the data, measured on the legacy views before the build
create table if not exists <loc.run>.DECISION_IMPACT (
  run_id string, decision_id string, measure string, scope string, rows_affected number, amount_affected number(38,2),
  before_value string, after_value string, reports_affected string, note string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- Today (sections 00-02): the legacy estate in scope, measured, and what is wrong with it (kind = feed | job | mart | view | problem)
create table if not exists <loc.run>.ESTATE_INVENTORY (
  run_id string, seq number, kind string, object_name string, what_it_does string, row_count number, column_count number,
  feeds_into string, read_by string, problem string, decision_id string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- section 02: every legacy column a report reads, the rule today and now in plain words, the target column (checked to exist)
create table if not exists <loc.run>.COLUMN_LINEAGE (
  run_id string, seq number, legacy_column string, read_by string, rule_ids string, today_in_words string,
  rule_now_in_words string, rule_layer string, target_table string, target_column string, target_found string,
  semantic_field string, change string, decision_id string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- sections 02 / 04: one report traced end to end (part = path | query | result), both sides measured
create table if not exists <loc.run>.REPORT_TRACE (
  run_id string, report_id string, part string, seq number, side string, label string, detail string,
  query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- section 03: the build against the estate's modelling principles
create table if not exists <loc.run>.PRINCIPLE_CHECK (
  run_id string, principle_id string, principle string, result string, how string, measured string, gap_id string,
  query_id string,
  measured_at timestamp_ltz default current_timestamp());

-- sections 01-02: today's estate at table level, one row per edge: FEED -> JOB -> STAGING / MART -> VIEW -> REPORT
-- (assets/sql/estate_lineage.sql: GET_LINEAGE, access history of the batch statements, report readers)
create table if not exists <loc.run>.ESTATE_LINEAGE (
  run_id string, seq number, from_layer string, from_object string, to_layer string, to_object string,
  how string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- section 02: the designed lineage, one row per edge, landing feed -> FDP -> shared BDP -> domain BDP -> UC / semantic / report.
-- added_at = 'gate 02' for the approved design; a later gate for edges the build added (drawn dashed)
create table if not exists <loc.run>.DESIGN_LINEAGE (
  run_id string, seq number, from_layer string, from_object string, to_layer string, to_object string,
  added_at string, note string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- Detailed analysis results, one row per result row of each analysis query (no CSV or local result files).
-- Every analysis query file ends with the save statement (references/evidence.md "Saving a result"):
--   insert into <loc.run>.ANALYSIS_RESULTS (run_id, result_id, section, purpose, sql_file, seq, row_data, query_id)
--   select $RUN_ID, '<id>', '<section>', '<purpose>', '<file>', row_number() over (order by 1), object_construct_keep_null(*), last_query_id(-1)
--   from table(result_scan(last_query_id(-1)));
-- result_id: lineage, usage, view_sql, rule_<n>, assumption_<A-nn>, dq_baseline, scope_ranking, ... (one per query).
create table if not exists <loc.run>.ANALYSIS_RESULTS (
  run_id string, result_id string, section string, purpose string, sql_file string, seq number, row_data variant,
  query_id string, role_name string default current_role(), saved_at timestamp_ltz default current_timestamp());

-- section 02 part D: every result row of the hydration gap queries (match, rows, history, values), per source.
-- kind = match_missing | match | rows | rows_filter | rows_impact | history | versions | values | explain_lookup |
-- explain_formula | explain_condition | hypothesis; scope = sample | full. LAKE_SOURCES is computed from these rows (e14).
create table if not exists <loc.run>.LAKE_RESULTS (
  run_id string, source string, kind string, scope string, seq number, row_data variant, sql_file string, query_id string,
  saved_at timestamp_ltz default current_timestamp());

-- section 03: every object the build created, measured in the target (assets/sql/objects_built.sql).
create table if not exists <loc.run>.BUILD_OBJECTS (
  run_id string, location string, database_name string, schema_name string, object_name string, object_type string,
  row_count number, mb number(38,2), column_count number, comment string, last_altered timestamp_ntz,
  query_id string, measured_at timestamp_ltz default current_timestamp());

-- section 02 part D: lake readiness per source and every gap (written by hydration_gaps.py evidence, e14).
create table if not exists <loc.run>.LAKE_SOURCES (
  run_id string, lake string, seq number, source string, landing string, lake_table string,
  columns_demanded number, columns_mapped number, columns_missing string, rows_compared string, landing_history string,
  lake_history string, values_compared number, values_equal number, values_different number, status string,
  blocking_gaps number, rule_gaps number, needed_by string, compared_on string, query_id string, measured_at timestamp_ltz default current_timestamp());
create table if not exists <loc.run>.LAKE_GAPS (
  run_id string, lake string, gap_id string, source string, gap_type string, landing string, lake_column string,
  evidence string, needed_by string, effect string, fix_or_rule string, fix_owner string, rows_affected string,
  results string, query_id string, measured_at timestamp_ltz default current_timestamp());

-- every conclusion a gate states (decision, assumption, DQ rule, hydration gap, parity ledger entry, AI vs BI verdict,
-- readiness, convention), with the saved results it rests on. Approval needs a current row (superseded_at is null) with a
-- non-empty rests_on for every id on the gate's pages (run_state.py). rests_on: [{kind: 'R', id: '<result_id>', column: 'X'},
-- {kind: 'L', id: '<source>/<kind>'}]. A changed conclusion is superseded, never deleted (assets/sql/conclusions.sql).
-- decided_by: sql (rule_sql computes the status) | agent (reasoning: the inputs and why) | human.
create table if not exists <loc.run>.CONCLUSIONS (
  run_id string, conclusion_id string, kind string, statement string, status string, rests_on variant, rule_sql string,
  decided_by string, reasoning string, gate string, recorded_at timestamp_ltz default current_timestamp(), superseded_at timestamp_ltz);

-- every dbt node result of a run (macro dpf_save_results, on-run-end): tests with their DQ rule id and failures
create table if not exists <loc.run>.DBT_RESULTS (
  run_id string, invocation_id string, node string, resource_type string, status string, failures number, dq_id string,
  execution_seconds number(38,3), query_id string, recorded_at timestamp_ltz default current_timestamp());

-- tables created before the query id columns: add them (no-op when present)
alter table if exists <loc.run>.RUN_FACTS add column if not exists query_id string;
alter table if exists <loc.run>.PARITY_BY_DATE add column if not exists query_id string;
alter table if exists <loc.run>.RECON_FUNNEL add column if not exists query_id string;
alter table if exists <loc.run>.ROLE_PROOF add column if not exists as_role_query_id string;
alter table if exists <loc.run>.ROLE_PROOF add column if not exists legacy_query_id string;
alter table if exists <loc.run>.REPORT_MIGRATION add column if not exists replay_query_id string;
alter table if exists <loc.run>.REPORT_MIGRATION add column if not exists legacy_query_id string;
alter table if exists <loc.run>.REPORT_MIGRATION add column if not exists new_query_id string;
alter table if exists <loc.run>.DECISION_IMPACT add column if not exists query_id string;
alter table if exists <loc.run>.ESTATE_INVENTORY add column if not exists query_id string;
alter table if exists <loc.run>.COLUMN_LINEAGE add column if not exists query_id string;
alter table if exists <loc.run>.REPORT_TRACE add column if not exists query_id string;
alter table if exists <loc.run>.PRINCIPLE_CHECK add column if not exists query_id string;
alter table if exists <loc.run>.DESIGN_LINEAGE add column if not exists query_id string;
alter table if exists <loc.run>.LAKE_SOURCES add column if not exists query_id string;
alter table if exists <loc.run>.LAKE_GAPS add column if not exists query_id string;
alter table if exists <loc.run>.REPEAT_RUNS add column if not exists row_hash number;

-- estate-level, not per run: the customer's target logical data model (estate file target_model:), loaded by
-- scripts/ldm.py load; a re-load supersedes by model_version and keeps the others (assets/sql/target_ldm.sql)
create table if not exists <loc.run>.TARGET_LDM (
  model_name string, model_version string, entity string, entity_description string, attribute string,
  attribute_description string, data_type string, is_key boolean, key_type string, references_entity string,
  references_attribute string, nullable boolean, domain string, owner string, classification string, synonyms array,
  source_file string, loaded_at timestamp_ltz default current_timestamp(), loaded_query_id string);

-- Readers: the roles that read RUN.APPROVALS also read the evidence (same list; no insert: only the factory role measures).
-- grant select on table <loc.run>.<each table above> to role <each role with select on RUN.APPROVALS>;
-- Roles the factory role cannot see (e.g. an approver role granted by an admin) need the admin: list them for the user.
