-- dp-factory prerequisites for role <FACTORY_ROLE>. An administrator runs this before the skill: the skill itself
-- creates no role, warehouse, database or schema and grants nothing. Run as SECURITYADMIN, with SYSADMIN (or the
-- owning roles) for the create lines. Every statement is idempotent. Nothing here changes the legacy estate.
-- The create lines are for an administrator who also creates the objects; drop any that already exist.

-- 1. The factory role and who holds it
create role if not exists <FACTORY_ROLE>;
grant role <FACTORY_ROLE> to role SYSADMIN;
grant role <FACTORY_ROLE> to user <EACH_TEAM_MEMBER>;   -- one line per person who runs the skill

-- 2. Compute
create warehouse if not exists <FACTORY_WAREHOUSE> warehouse_size = xsmall auto_suspend = 60 auto_resume = true initially_suspended = true;
grant usage on warehouse <FACTORY_WAREHOUSE> to role <FACTORY_ROLE>;
create warehouse if not exists <BUILD_WAREHOUSE> warehouse_size = xsmall auto_suspend = 60 auto_resume = true initially_suspended = true;
grant usage on warehouse <BUILD_WAREHOUSE> to role <FACTORY_ROLE>;

-- 2b. Iceberg storage: the organisation's external volume(s), set up by its cloud and Snowflake administrators
-- (ALLOW_WRITES = TRUE; the storage trust policy lets Snowflake's principal assume the role it names)
grant usage on external volume <EXTERNAL_VOLUME> to role <FACTORY_ROLE>;
-- check: select system$verify_external_volume('<EXTERNAL_VOLUME>');   -- "success": true

-- 3. Cortex Code (skip if SNOWFLAKE.CORTEX_USER is granted to PUBLIC)
grant database role SNOWFLAKE.CORTEX_USER to role <FACTORY_ROLE>;

-- 4. Databases that hold the skill's schemas
create database if not exists <DB>;
grant usage on database <DB> to role <FACTORY_ROLE>;

-- 5. Schemas: Factory (once per estate)
create schema if not exists <DB>.<RUN_SCHEMA>;
grant usage, create table on schema <DB>.<RUN_SCHEMA> to role <FACTORY_ROLE>;   -- run: gate approvals and the evidence tables behind every card and report
-- optional: grant create task on schema <DB>.<RUN_SCHEMA> to role <FACTORY_ROLE>;

-- 6. Schemas: The one dbt project: FDP and shared BDPs (once per estate)
create schema if not exists <DB>.<DBT_SCHEMA>;
grant usage, create dbt project on schema <DB>.<DBT_SCHEMA> to role <FACTORY_ROLE>;   -- dbt: the estate's one dbt project object
create schema if not exists <DB>.<FDP_SCHEMA>;
grant usage, create table, create view on schema <DB>.<FDP_SCHEMA> to role <FACTORY_ROLE>;   -- fdp: foundational models: one per source, fixes the delivery; shared by eve
create schema if not exists <DB>.<TEST_AUDIT_SCHEMA>;
grant usage, create table on schema <DB>.<TEST_AUDIT_SCHEMA> to role <FACTORY_ROLE>;   -- audit: failing test rows of the project
create schema if not exists <DB>.SHARED_BDP;
grant usage, create table, create view on schema <DB>.SHARED_BDP to role <FACTORY_ROLE>;   -- bdp: business data products reports read (domain SHARED: the BDPs every dom

-- 7. Schemas: Each domain: BDP, use case, facade, semantic (once per domain)
create schema if not exists <DB>.<DOMAIN>_BDP;
grant usage, create table, create view on schema <DB>.<DOMAIN>_BDP to role <FACTORY_ROLE>;   -- bdp: business data products reports read (domain SHARED: the BDPs every dom
create schema if not exists <DB>.<DOMAIN>_UC;
grant usage, create view on schema <DB>.<DOMAIN>_UC to role <FACTORY_ROLE>;   -- uc: use-case models (optional)
create schema if not exists <DB>.<DOMAIN>_FACADE;
grant usage, create view on schema <DB>.<DOMAIN>_FACADE to role <FACTORY_ROLE>;   -- facade: legacy-shape views for parity tests only
create schema if not exists <DB>.<DOMAIN>_SEMANTIC;
grant usage, create semantic view, create agent on schema <DB>.<DOMAIN>_SEMANTIC to role <FACTORY_ROLE>;   -- semantic: the semantic view and Cortex Agent

-- 8. Read the AIM-V estate (read-only)
grant usage on database <AIMV_ESTATE_DATABASE> to role <FACTORY_ROLE>;
grant usage on schema <AIMV_ESTATE_DATABASE>.<CONSUMER_SCHEMA> to role <FACTORY_ROLE>;
grant select on all tables in schema <AIMV_ESTATE_DATABASE>.<CONSUMER_SCHEMA> to role <FACTORY_ROLE>;
grant select on all views in schema <AIMV_ESTATE_DATABASE>.<CONSUMER_SCHEMA> to role <FACTORY_ROLE>;
grant select on future tables in schema <AIMV_ESTATE_DATABASE>.<CONSUMER_SCHEMA> to role <FACTORY_ROLE>;
grant select on future views in schema <AIMV_ESTATE_DATABASE>.<CONSUMER_SCHEMA> to role <FACTORY_ROLE>;
grant usage on schema <AIMV_ESTATE_DATABASE>.<LANDING_SCHEMA> to role <FACTORY_ROLE>;
grant select on all tables in schema <AIMV_ESTATE_DATABASE>.<LANDING_SCHEMA> to role <FACTORY_ROLE>;
grant select on all views in schema <AIMV_ESTATE_DATABASE>.<LANDING_SCHEMA> to role <FACTORY_ROLE>;
grant select on future tables in schema <AIMV_ESTATE_DATABASE>.<LANDING_SCHEMA> to role <FACTORY_ROLE>;
grant select on future views in schema <AIMV_ESTATE_DATABASE>.<LANDING_SCHEMA> to role <FACTORY_ROLE>;

-- 9. Snowflake's records of the estate, and classification
grant database role SNOWFLAKE.GOVERNANCE_VIEWER to role <FACTORY_ROLE>;   -- access history, policies and tags: lineage and usage evidence
grant database role SNOWFLAKE.USAGE_VIEWER to role <FACTORY_ROLE>;   -- query history and cost: the batch logic and report query patterns
grant database role SNOWFLAKE.OBJECT_VIEWER to role <FACTORY_ROLE>;   -- object dependencies
grant database role SNOWFLAKE.CLASSIFICATION_ADMIN to role <FACTORY_ROLE>;   -- native classification of sensitive columns (SYSTEM$CLASSIFY)

-- 10. Governance mode analyse: the skill creates, tags and binds nothing, so no governance grants are needed.
-- Optional, data quality monitors only: grant execute data metric function on account to role <FACTORY_ROLE>;
-- Optional, the parallel run only:      grant execute task on account to role <FACTORY_ROLE>;
