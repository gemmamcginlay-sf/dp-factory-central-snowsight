-- dp-factory: the objects the build created, for the report's "Objects built" card. One block per location that holds
-- models (fdp, bdp, uc, facade; bdp once for SHARED and once for the domain), each with its <database> and <schema> from `prereqs.py show`, joined with
-- union all. Copy to <RUN>/build/o01_objects.sql, fill <...>, and run it after every build that changes objects
-- (snow sql -c <connection> -f ... --format csv > <RUN>/build/objects.csv, or the SQL tool in a workspace).
select '<location key>' as location, t.table_schema, t.table_name, t.table_type, t.row_count,
       round(t.bytes / 1024 / 1024, 2) as mb, left(t.comment, 160) as comment, t.last_altered::timestamp_ntz(0) as last_altered,
       (select count(*) from <database>.information_schema.columns c
         where c.table_schema = t.table_schema and c.table_name = t.table_name) as columns
from <database>.information_schema.tables t
where t.table_schema = '<schema>'
-- union all  (the same block for the next location)
order by location, table_name;
