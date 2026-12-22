-- dp-factory: the objects the build created, saved to <loc.run>.BUILD_OBJECTS for the report's "Objects built" and
-- "Delivered in Snowflake" cards. One block per location that holds models (fdp, bdp, uc, facade, semantic; bdp once for
-- SHARED and once for the domain), each with its <database> and <schema> from `prereqs.py show`, joined with union all.
-- Copy to <RUN>/build/o01_objects.sql, fill <...>, and run it as one file after every build that changes objects
-- (snow sql -c <connection> -f ..., or the SQL tool in a workspace). Nothing is saved locally.
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:03:o01_objects.sql';
set RUN_ID = '<run id from run_state.json>';
delete from <loc.run>.BUILD_OBJECTS where run_id = $RUN_ID;

select '<location key>' as location, '<database>' as database_name, t.table_schema, t.table_name, t.table_type, t.row_count,
       round(t.bytes / 1024 / 1024, 2) as mb, left(t.comment, 160) as comment, t.last_altered::timestamp_ntz(0) as last_altered,
       (select count(*) from <database>.information_schema.columns c
         where c.table_schema = t.table_schema and c.table_name = t.table_name) as columns
from <database>.information_schema.tables t
where t.table_schema = '<schema>'
-- union all  (the same block for the next location)
order by location, table_name;
set QID = last_query_id();

insert into <loc.run>.BUILD_OBJECTS (run_id, location, database_name, schema_name, object_name, object_type, row_count, mb,
                                     column_count, comment, last_altered, query_id)
select $RUN_ID, location, database_name, table_schema, table_name, table_type, row_count, mb, columns, comment, last_altered,
       $QID
from table(result_scan($QID));

insert into <loc.run>.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id)
select $RUN_ID, 'O01', '03', 'Objects built, measured in the target', 'build/o01_objects.sql', $QID;

select location, object_type, count(*) objects, sum(row_count) row_count from <loc.run>.BUILD_OBJECTS
where run_id = $RUN_ID group by 1, 2 order by 1, 2;
