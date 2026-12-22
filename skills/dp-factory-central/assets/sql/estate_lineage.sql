-- E15 (sections 01-02): today's estate at table level, one row per edge, for the "How data flows today" and
-- "End to end" diagrams. Copy to <RUN>/evidence/e15_estate_lineage.sql, fill <...> from the estate profile, run as one
-- file. Layers: FEED (landing) -> JOB (batch job) -> STAGING / MART (tables the jobs write) -> VIEW (consumer views)
-- -> REPORT (the app or report that reads a view). Object names as <SCHEMA>.<TABLE> (the estate database is implied).
-- Each block runs its select, keeps its query id (set QID = last_query_id()), saves the rows from result_scan($QID) with
-- that id, and records it in EVIDENCE_QUERIES (E15-jobs, E15-lineage, E15-reports).
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:02:e15_estate_lineage.sql';
set RUN_ID = '<run id>';
set D = '<latest closed business date>';
delete from <loc.run>.ESTATE_LINEAGE where run_id = $RUN_ID;
delete from <loc.run>.EVIDENCE_QUERIES where run_id = $RUN_ID and evidence_id like 'E15%';

-- 1. batch jobs: what each job's statements read and wrote on the business date (reading.md recipe 6)
with steps as (
  select l.<job> job, a.query_id, a.base_objects_accessed r, a.objects_modified w
  from <statement_log.object> l
  join snowflake.account_usage.access_history a on a.query_id = l.<query_id>
  where l.<business_date> = $D),
reads as (select distinct job, split_part(o.value:"objectName"::string, '.', 2) || '.' || split_part(o.value:"objectName"::string, '.', 3) obj
          from steps, lateral flatten(r) o where o.value:"objectDomain"::string in ('Table', 'View')),
writes as (select distinct job, split_part(o.value:"objectName"::string, '.', 2) || '.' || split_part(o.value:"objectName"::string, '.', 3) obj
           from steps, lateral flatten(w) o where o.value:"objectDomain"::string = 'Table'),
e as (select iff(split_part(obj, '.', 1) in (<landing schemas, quoted>), 'FEED',
                 iff(obj ilike any (<staging table patterns>), 'STAGING', 'MART')) fl,
             obj fo, 'JOB' tl, job t_o, 'access history: read' how from reads
      where obj not in (select obj from writes w2 where w2.job = reads.job)
      union
      select 'JOB', job, iff(obj ilike any (<staging table patterns, e.g. '%_WRK%', '%_STG%'>), 'STAGING', 'MART'), obj, 'access history: wrote' from writes)
select row_number() over (order by fl, fo, t_o) seq, fl from_layer, fo from_object, tl to_layer, t_o to_object, how from e;
set QID = last_query_id();
insert into <loc.run>.ESTATE_LINEAGE (run_id, seq, from_layer, from_object, to_layer, to_object, how, query_id)
select $RUN_ID, seq, from_layer, from_object, to_layer, to_object, how, $QID from table(result_scan($QID));
insert into <loc.run>.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id)
select $RUN_ID, 'E15-jobs', '02', 'Today''s estate: what each batch job read and wrote', 'evidence/e15_estate_lineage.sql', $QID;

-- 2. consumer views: every table on the path to each scoped view (GET_LINEAGE; domain TABLE for views too; masked
--    objects the role cannot see are left out and counted in the summary)
with g as (
  select source_object_schema || '.' || source_object_name src, source_object_schema src_schema,
         target_object_schema || '.' || target_object_name tgt, target_object_schema tgt_schema, distance
  from table(snowflake.core.get_lineage('<db>.<schema>.<view>', 'TABLE', 'UPSTREAM', 5))
  where source_status = 'ACTIVE' and target_status = 'ACTIVE' and source_object_domain = 'TABLE'
  -- union all: the same for every scoped view
)
select distinct 1000 + dense_rank() over (order by src, tgt) seq,
       case when src_schema in (<landing schemas, quoted>) then 'FEED' when src_schema in (<consumer schemas, quoted>) then 'VIEW' else 'MART' end from_layer,
       src from_object,
       case when tgt_schema in (<consumer schemas, quoted>) then 'VIEW' else 'MART' end to_layer,
       tgt to_object, 'GET_LINEAGE' how
from g;
set QID = last_query_id();
insert into <loc.run>.ESTATE_LINEAGE (run_id, seq, from_layer, from_object, to_layer, to_object, how, query_id)
select $RUN_ID, seq, from_layer, from_object, to_layer, to_object, how, $QID from table(result_scan($QID));
insert into <loc.run>.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id)
select $RUN_ID, 'E15-lineage', '02', 'Today''s estate: every table on the path to each scoped view', 'evidence/e15_estate_lineage.sql', $QID;

-- 3. reports: which app or report reads each scoped view (reading.md recipe 10; the report name from the query tag or app)
select 2000 + row_number() over (order by v, rpt) seq, 'VIEW' from_layer, v from_object, 'REPORT' to_layer, rpt to_object,
       'access history: ' || n || ' reads' how
from (select split_part(o.value:"objectName"::string, '.', 2) || '.' || split_part(o.value:"objectName"::string, '.', 3) v,
             coalesce(nullif(q.query_tag, ''), s.client_application_id, q.role_name) rpt, count(*) n
      from snowflake.account_usage.access_history a
      join snowflake.account_usage.query_history q on q.query_id = a.query_id
      left join snowflake.account_usage.sessions s on s.session_id = q.session_id
      , lateral flatten(a.base_objects_accessed) o
      where a.query_start_time >= '<legacy.history_baseline>' and q.role_name not in (<usage_exclude_roles, quoted>)
        and o.value:"objectName"::string in (<scoped views, fully qualified and quoted>)
      group by 1, 2);
set QID = last_query_id();
insert into <loc.run>.ESTATE_LINEAGE (run_id, seq, from_layer, from_object, to_layer, to_object, how, query_id)
select $RUN_ID, seq, from_layer, from_object, to_layer, to_object, how, $QID from table(result_scan($QID));
insert into <loc.run>.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id)
select $RUN_ID, 'E15-reports', '02', 'Today''s estate: the reports that read each scoped view', 'evidence/e15_estate_lineage.sql', $QID;

select from_layer, to_layer, count(*) edges, count(distinct query_id) queries from <loc.run>.ESTATE_LINEAGE
where run_id = $RUN_ID group by 1, 2 order by 1, 2;
