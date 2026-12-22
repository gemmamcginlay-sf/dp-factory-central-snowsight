-- dp-factory section 04: repeat-run check. Copy to <RUN>/build/q_repeat_runs.sql, one union branch per incremental
-- model (central and domain), and run after R1, R2, R3 (and R4) with RR set to the run's label. It records the
-- measurements in <loc.run>.REPEAT_RUNS (references/evidence.md); R2 and R3 must equal R1 (matches_r1).
-- Aggregates only: no attribute values. Use the model's meta.primary_key; never concatenate keys with || (a null part drops the row).
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:04:q_repeat_runs.sql';
set RUN_ID = '<run id>';
set RR = 'R1';                                   -- R1 first build, R2 incremental same date, R3 task chain, R4 after a re-delivery
set HOW = '<how this run was made>';
set DBT_QUERY_IDS = '<central, domain[, parity] dbt query ids>';
set PASS_N = 0; set WARN_N = 0; set ERROR_N = 0;  -- from system$get_dbt_log of those query ids, summed
delete from <loc.run>.REPEAT_RUNS where run_id = $RUN_ID and repeat_run = $RR;
insert into <loc.run>.REPEAT_RUNS (run_id, repeat_run, how, model, dbt_query_id, pass_count, warn_count, error_count,
  row_count, distinct_keys, measure_sum, max_date, row_hash)
select $RUN_ID, $RR, $HOW, model, $DBT_QUERY_IDS, $PASS_N, $WARN_N, $ERROR_N, row_count, distinct_keys, measure_sum, max_date, row_hash from (
  select '<MODEL>' model, count(*) row_count, count(distinct <PRIMARY KEY COLUMNS, comma-separated>) distinct_keys,
         round(sum(<MAIN MEASURE>), 2) measure_sum, max(<BUSINESS DATE COLUMN>) max_date,
         -- every model column except the dbt / audit timestamps a rebuild changes (dbt_updated_at, dbt_valid_from, loaded_at, ...)
         hash_agg(* exclude (<DBT AND AUDIT TIMESTAMP COLUMNS>)) row_hash
  from <DATABASE>.<SCHEMA>.<MODEL>
  union all
  select '<NEXT MODEL>', count(*), count(distinct <KEY>), round(sum(<MEASURE>), 2), max(<DATE>), hash_agg(* exclude (<TIMESTAMP COLUMNS>))
  from <DATABASE>.<SCHEMA>.<NEXT MODEL>);
set QID = last_query_id();
update <loc.run>.REPEAT_RUNS t set matches_r1 = (t.row_count = r.row_count and t.distinct_keys = r.distinct_keys
       and equal_null(t.measure_sum, r.measure_sum) and t.max_date = r.max_date
       and equal_null(t.row_hash, r.row_hash))
from <loc.run>.REPEAT_RUNS r
where t.run_id = $RUN_ID and r.run_id = $RUN_ID and r.repeat_run = 'R1' and r.model = t.model;
insert into <loc.run>.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id)
select $RUN_ID, 'E03-' || $RR, '04', 'Repeat run ' || $RR, 'build/q_repeat_runs.sql', $QID;
select model, row_count, distinct_keys, measure_sum, max_date, row_hash, matches_r1 from <loc.run>.REPEAT_RUNS
where run_id = $RUN_ID and repeat_run = $RR order by 1;
