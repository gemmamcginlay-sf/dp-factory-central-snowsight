-- dp-factory: the product's governance objects, created by the factory role when the estate has no central ones.
-- Copy to <RUN>/governance/, replace <...>, run as one file with snow sql -f. Idempotent.
-- <GOV> is governance.schema (default <factory db>.GOVERNANCE, created by assets/bootstrap/factory.sql).
-- Part A runs in section 03 (the build sets these tags). Part B runs in section 05, after gate 05 shows its bodies.
-- Skip any object the estate file lists under governance.use (an existing central object): bind that one instead.
alter session set statement_timeout_in_seconds = <timeout seconds, e.g. 600>;
alter session set query_tag = 'dpf:<run id>:<03 or 05>:governance_objects.sql';

-- ---------------------------------------------------------------- A. tags (section 03)
create tag if not exists <GOV>.DATA_PRODUCT comment = 'dp-factory: data product the object belongs to';
create tag if not exists <GOV>.DATA_LAYER allowed_values 'FDP','BDP','UC','FACADE','SEMANTIC' comment = 'dp-factory: layer';
create tag if not exists <GOV>.DATA_OWNER comment = 'dp-factory: accountable owner';
create tag if not exists <GOV>.CLASSIFICATION allowed_values 'PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED' comment = 'dp-factory: information classification';
-- PII_TYPE values: the semantic categories classification found at gate 02 (e.g. 'EMAIL','NAME','IDENTIFIER')
create tag if not exists <GOV>.PII_TYPE allowed_values <PII_TYPE_VALUES> comment = 'dp-factory: sensitive data type; drives tag-based masking';
-- Tags left by an earlier run keep their old allowed values (`create tag if not exists` does not change them).
-- Check with `show tags in schema <GOV>` and add what this build sets, e.g.:
--   alter tag <GOV>.DATA_LAYER add allowed_values 'UC';
-- Before tagging, check what PII_TYPE already drives:
--   select * from table(<factory db>.information_schema.policy_references(ref_entity_domain => 'tag', ref_entity_name => '<GOV>.PII_TYPE'));
-- A masking policy bound to PII_TYPE masks a tagged FDP column for every BDP that reads it: tag BDP tables only.

-- ---------------------------------------------------------------- B. policies (section 05, after the gate shows them)
-- Masking follows the tag: every column tagged PII_TYPE is masked unless the role is in governance.unmask_roles.
create masking policy if not exists <GOV>.MP_PII_STRING as (val varchar) returns varchar -> '****';
alter masking policy <GOV>.MP_PII_STRING set body ->
  case
    when val is null then null
    when <UNMASK_CONDITION> then val            -- is_role_in_session('<ROLE>') or ...; 'false' when no role may unmask
    when system$get_tag_on_current_column('<GOV>.PII_TYPE') in ('EMAIL','FREE_TEXT') then '[REDACTED]'
    else '****' || right(val, 4)
  end;
alter tag <GOV>.PII_TYPE set masking policy <GOV>.MP_PII_STRING;   -- fails harmlessly if already set: check policy_references first

-- Row access by entitlement: one row per role and audience value, seeded from the evidence at gate 02
-- (e.g. a legacy audience copy filtered on one value) and approved at gate 05. '*' = every value.
create table if not exists <GOV>.AUDIENCE_ENTITLEMENT (
  data_product varchar, role_name varchar, audience_value varchar, evidence varchar, granted_at timestamp_ltz default current_timestamp());
merge into <GOV>.AUDIENCE_ENTITLEMENT t using (
  select * from values <ENTITLEMENT_ROWS>        -- ('<PRODUCT>','<ROLE>','<VALUE or *>','<evidence id>'), ...
  as s(data_product, role_name, audience_value, evidence)) s
on t.data_product = s.data_product and t.role_name = s.role_name and t.audience_value = s.audience_value
when not matched then insert (data_product, role_name, audience_value, evidence) values (s.data_product, s.role_name, s.audience_value, s.evidence);

create row access policy if not exists <GOV>.RAP_<PRODUCT> as (audience varchar) returns boolean -> false;
alter row access policy <GOV>.RAP_<PRODUCT> set body ->
  is_role_in_session('<FACTORY_ROLE>')            -- the factory role builds and reconciles the product
  or exists (select 1 from <GOV>.AUDIENCE_ENTITLEMENT e
             where e.data_product = '<PRODUCT>' and is_role_in_session(e.role_name)
               and (e.audience_value = '*' or e.audience_value = audience));
alter row access policy <GOV>.RAP_<PRODUCT> set comment = 'dp-factory: deny by default; rows by <AUDIENCE_COLUMN> from AUDIENCE_ENTITLEMENT';

-- ============================================================ part C: consumer read grants (section 05)
-- Consumers read BDP, use-case and semantic locations only (never FDP). One block per reader role and location the
-- gate 05 decision names; the future grants keep every rebuild readable.
-- grant usage on database <BDP_DB> to role <READER_ROLE>;
-- grant usage on schema <BDP_LOCATION> to role <READER_ROLE>;
-- grant select on all tables in schema <BDP_LOCATION> to role <READER_ROLE>;
-- grant select on future tables in schema <BDP_LOCATION> to role <READER_ROLE>;
-- grant select on all views in schema <UC_LOCATION> to role <READER_ROLE>;
-- grant select on future views in schema <UC_LOCATION> to role <READER_ROLE>;
