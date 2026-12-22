-- dp-factory: record a conclusion the gate states (decision DD-n, assumption An, DQ rule DQ-n, hydration gap HG-n,
-- parity ledger entry L-n, AI vs BI verdict, readiness, convention) with the saved results it rests on. Approval refuses
-- a gate while an id on its pages has no current row here, or rests on a result that is not saved (run_state.py).
-- Copy the block into the section's evidence file, fill <...>, run with the analysis that produced the results.
-- A conclusion is never deleted: a changed one supersedes the current row, then inserts the new one.
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 120>;
alter session set query_tag = 'dpf:<run id>:<section>:<file>';
set RUN_ID = '<run id>';
set CID = '<conclusion id, e.g. DD-07>';

update <loc.run>.CONCLUSIONS set superseded_at = current_timestamp()
where run_id = $RUN_ID and conclusion_id = $CID and superseded_at is null;

insert into <loc.run>.CONCLUSIONS (run_id, conclusion_id, kind, statement, status, rests_on, rule_sql, decided_by, reasoning, gate)
select $RUN_ID, $CID,
       '<decision | assumption | dq_rule | gap | parity | ai_vs_bi | readiness | convention>',
       '<the conclusion in one sentence>',
       '<status, e.g. HOLDS | BROKEN | ACCEPTED | BLOCKING | EQUAL>',
       -- each result it rests on: R = RUN.ANALYSIS_RESULTS result_id (column optional), L = RUN.LAKE_RESULTS source/kind
       parse_json('[{"kind": "R", "id": "<result_id>", "column": "<COLUMN>"}, {"kind": "L", "id": "<source>/<kind>"}]'),
       -- the condition that makes the status true when it is computable from the results, else null
       '<e.g. exists (select 1 from <loc.run>.ANALYSIS_RESULTS where run_id = ... and result_id = ... and row_data:N::number = 0)>',
       '<sql | agent | human>',
       '<agent judgements: the inputs read and why they give this status; else null>',
       '<gate name, e.g. design>';

-- check: the current row and whether every result it rests on is saved (expect missing = 0)
select x.conclusion_id, x.status, x.rests_on, count_if(a.result_id is null and l.sk is null) missing
from (select c.conclusion_id, c.status, array_size(c.rests_on) rests_on, f.value:kind::string k, f.value:id::string i
      from <loc.run>.CONCLUSIONS c, lateral flatten(input => c.rests_on) f
      where c.run_id = $RUN_ID and c.conclusion_id = $CID and c.superseded_at is null) x
left join (select distinct result_id from <loc.run>.ANALYSIS_RESULTS where run_id = $RUN_ID) a on x.k = 'R' and a.result_id = x.i
left join (select distinct source || '/' || kind sk from <loc.run>.LAKE_RESULTS where run_id = $RUN_ID) l on x.k = 'L' and l.sk = x.i
group by 1, 2, 3;
