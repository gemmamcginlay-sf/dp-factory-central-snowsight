-- dp-factory evidence tables: the proof every gate card and the run report draws from.
-- Created by the factory role in the run location (<loc.run>: prereqs.py show). Each section fills its tables with `insert ... select` from a
-- .sql file in <RUN>/evidence/, so every number on a page is a query result with its query id. Rows are keyed by run_id;
-- a re-measure deletes that run's rows for the table first (delete + insert in the same file), so the latest is kept.
-- Pages read them through render_gate.py / render_report.py and keep a snapshot (<RUN>/evidence/snapshot.json).

create table if not exists <loc.run>.EVIDENCE_QUERIES (
  run_id string, evidence_id string, section string, purpose string, sql_file string,
  query_id string, role_name string default current_role(), executed_at timestamp_ltz default current_timestamp());

-- headline counts every page cites (dq_rules, models_fdp, models_bdp, tests_total, parity_dates, reports_ready, ...)
create table if not exists <loc.run>.RUN_FACTS (
  run_id string, fact_key string, value_num number(38,4), value_text string, section string, label string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04: legacy view vs new (facade) per view and business date
create table if not exists <loc.run>.PARITY_BY_DATE (
  run_id string, view_name string, business_date date, legacy_rows number, new_rows number,
  amount_column string, legacy_amount number(38,2), new_amount number(38,2), ledger_id string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04 / report: rows and money at each layer for one business date, with the reason for each step's difference
create table if not exists <loc.run>.RECON_FUNNEL (
  run_id string, business_date date, step_order number, layer string, object_name string,
  row_count number, amount number(38,2), amount_currency string, reason string,
  measured_at timestamp_ltz default current_timestamp());

-- gate 04: R1..R4 repeat runs, per incremental model
create table if not exists <loc.run>.REPEAT_RUNS (
  run_id string, repeat_run string, how string, model string, dbt_query_id string,
  pass_count number, warn_count number, error_count number,
  row_count number, distinct_keys number, measure_sum number(38,6), max_date date, matches_r1 boolean,
  measured_at timestamp_ltz default current_timestamp());

-- gate 05: what each consumer role sees, against the legacy audience copy it replaces
create table if not exists <loc.run>.ROLE_PROOF (
  run_id string, role_name string, object_name string, business_date date, row_count number, entities string,
  masked_columns number, legacy_object string, legacy_rows number, matches boolean, note string,
  measured_at timestamp_ltz default current_timestamp());

-- gates 01, 04, report: every consumer report and whether it can move off the legacy view
create table if not exists <loc.run>.REPORT_MIGRATION (
  run_id string, report_id string, report_name string, tool string, owner_role string, legacy_view string,
  new_source string, replay_result string, legacy_value string, new_value string, params_confirmed boolean,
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
  before_value string, after_value string, reports_affected string, note string, measured_at timestamp_ltz default current_timestamp());

-- Today (sections 00-02): the legacy estate in scope, measured, and what is wrong with it (kind = feed | job | mart | view | problem)
create table if not exists <loc.run>.ESTATE_INVENTORY (
  run_id string, seq number, kind string, object_name string, what_it_does string, row_count number, column_count number,
  feeds_into string, read_by string, problem string, decision_id string, measured_at timestamp_ltz default current_timestamp());

-- section 02: every legacy column a report reads, the rule today and now in plain words, the target column (checked to exist)
create table if not exists <loc.run>.COLUMN_LINEAGE (
  run_id string, seq number, legacy_column string, read_by string, rule_ids string, today_in_words string,
  rule_now_in_words string, rule_layer string, target_table string, target_column string, target_found string,
  semantic_field string, change string, decision_id string, measured_at timestamp_ltz default current_timestamp());

-- sections 02 / 04: one report traced end to end (part = path | query | result), both sides measured
create table if not exists <loc.run>.REPORT_TRACE (
  run_id string, report_id string, part string, seq number, side string, label string, detail string,
  measured_at timestamp_ltz default current_timestamp());

-- section 03: the build against the estate's modelling principles
create table if not exists <loc.run>.PRINCIPLE_CHECK (
  run_id string, principle_id string, principle string, result string, how string, measured string, gap_id string,
  measured_at timestamp_ltz default current_timestamp());

-- section 02: the designed lineage, one row per edge, landing feed -> FDP -> shared BDP -> domain BDP -> UC / semantic / report.
-- added_at = 'gate 02' for the approved design; a later gate for edges the build added (drawn dashed)
create table if not exists <loc.run>.DESIGN_LINEAGE (
  run_id string, seq number, from_layer string, from_object string, to_layer string, to_object string,
  added_at string, note string, measured_at timestamp_ltz default current_timestamp());

-- Readers: the roles that read RUN.APPROVALS also read the evidence (same list; no insert: only the factory role measures).
-- grant select on table <loc.run>.<each table above> to role <each role with select on RUN.APPROVALS>;
-- Roles the factory role cannot see (e.g. an approver role granted by an admin) need the admin: list them for the user.
