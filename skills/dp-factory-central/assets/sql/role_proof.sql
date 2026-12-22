-- dp-factory: what each role sees on the BDP table consumers read (section 05). One block per role; aggregates only.
-- Run as one file: snow sql -c <connection> -f <RUN>/governance/role_proof.sql. Its results go to RUN.ROLE_PROOF (evidence/e04).
-- Copy this to <RUN>/governance/, replace <...>, and repeat the block for every consumer role (runspec governance.consumer_roles).
-- `use secondary roles none` matters: the policies use IS_ROLE_IN_SESSION, which sees secondary roles.
-- A role without a SELECT grant fails its block with "does not exist or not authorized": that is a result, not an error to fix.
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:05:role_proof.sql';

use role <CONSUMER_ROLE>;
use secondary roles none;
use warehouse <CONSUMER_WAREHOUSE>;
select '<CONSUMER_ROLE>' as role_name,
       count(*) as rows_all_dates,
       count_if(<DATE_COLUMN> = '<BUSINESS_DATE>') as rows_on_business_date,
       count(distinct iff(<DATE_COLUMN> = '<BUSINESS_DATE>', <ENTITY_KEY>, null)) as entities_on_business_date,
       listagg(distinct coalesce(<AUDIENCE_COLUMN>::varchar, 'NULL'), ',') within group (order by coalesce(<AUDIENCE_COLUMN>::varchar, 'NULL')) as audience_values,
       count_if(<AUDIENCE_COLUMN> is null) as null_audience_rows
       -- for each PII column: , count_if(<PII_COLUMN> like '****%' or <PII_COLUMN> in ('[REDACTED]', '[QUARANTINED]')) as <pii_column>_masked
from <loc.bdp>.<TABLE>;   -- the bdp location (prereqs.py show)

-- repeat from `use role` for the next role
