alter session set statement_timeout_in_seconds = <seconds>;
alter session set query_tag = 'dpf:<run id>:<section>:<file>';
-- dp-factory target logical data model (LDM): the customer's model the build is matched and checked against.
-- Estate-level (one table for every run), in the run location (<loc.run>: prereqs.py show). Filled by
-- scripts/ldm.py load (<PKG>/framework/ldm/load_target_ldm.sql) from the file or table named by the estate file's
-- target_model: {source, name, version, owner}. A re-load of the same model_version replaces its rows; other versions stay
-- as history. The current version of a model is the model_version of its latest load (query below).
-- Read by ldm.py match (section 02, results ldm_match, ldm_unsourced, ldm_unmodelled); ldm.py conformance (section 04,
-- result ldm_conformance) reads the LDM file itself.
create table if not exists <loc.run>.TARGET_LDM (
  model_name string, model_version string, entity string, entity_description string, attribute string,
  attribute_description string, data_type string, is_key boolean, key_type string, references_entity string,
  references_attribute string, nullable boolean, domain string, owner string, classification string, synonyms array,
  source_file string, loaded_at timestamp_ltz default current_timestamp(), loaded_query_id string);

-- the current version of one model
-- select * from <loc.run>.TARGET_LDM where model_name = '<model name>'
--   qualify model_version = first_value(model_version) over (order by loaded_at desc);
