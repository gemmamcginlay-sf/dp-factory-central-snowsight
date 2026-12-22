# Understand and design, part 1: scope (section 01). Confirm the estate and agree what this product rebuilds

**Precondition:** the estate file exists (`/dp-factory-central setup`) and its prerequisites are in place (`references/prerequisites.md`), including this product's schemas. The skill only reads the legacy estate; it never changes it. The only input is the product name.

## Steps

All steps are read-only. Each query goes in a `.sql` file under `<RUN>/analysis/` and runs with `snow sql -c <connection> -f <file>` (SKILL.md, "SQL first").

0. **New product: choose what to rebuild.** There is no file to write. If `runs/<name>/run.yaml` (or a pinned demo record) does not exist:
   - list the consumer views in `legacy.consumer_schemas`, ranked by reads since `legacy.history_baseline` (from `AH_EXTRACT`, created at setup: `reading.md` recipe 0; excluding `legacy.usage_exclude_roles` and the current user), with readers and last read; views no one reads at the bottom. Save it as `<RUN>/analysis/view_ranking.md` (`View | Reads | Read by | Last read | Used inside`; the report draws it on the scope tab). If the framework lists this product, pre-select the views it names;
   - one `ask_user_question` call: which views (multi-select, top readers pre-selected); a business-date limit (default none; 2 for a thin slice); and confirm the target database the estate's pattern gives (`target.database_pattern`) and the one project the framework names (`central.database`, `central.project_object`, `central.run_dir`; a sandbox or slice run may use its own, written as `target.central_database`, `target.central_project_object` and `target.central_run_dir`). The run record names no project object of its own: every product extends the one project;
   - write the record: `<PY> <SKILL>/scripts/run_state.py new --name <name> --views <schema.view,...> [--max-dates N] [--framework-product P]`. Ask which domain the product belongs to (pre-filled from the framework's product list; `run_state.py new --domain <domain>`): the record takes the domain's locations (`bdp`, `uc`, `facade`, `semantic`) from the estate's `{DOMAIN}` patterns. Products of one domain share its schemas and its folder block in the project: show them (`prereqs.py show --runspec <product>`), confirm or change them in the same question, write the request (`prereqs.py md` and `sql --runspec <product>`) and let the live check list anything the platform team has still to create or grant.
1. **Validate** and show the connection banner:
   ```
   <PY> <SKILL>/scripts/validate_framework.py <product> --live
   ```
   - The banner names the account, role and warehouse the skill works in.
   - **TEST HARNESS RUN:** say once that the estate is a test replica, and apply its rules.
   - A NOT FOUND comes with the closest names Snowflake has: offer them with `ask_user_question` and change the record only with the user's answer.
2. **Start or resume** (`run_state.py show`, then `init` or `init --fresh`, as SKILL.md says).
3. **Estate content** (history rules below):
   - **history extracts first** (`reading.md` recipe 0): check `AH_EXTRACT` against the baseline, rebuild both extracts only if the baseline moved, and add the scoped views' consumer queries to `QH_EXTRACT`. Every later history step in this run reads the extracts. State the cut-off in one line;
   - consumer and landing schemas, with objects and rows;
   - the latest closed business date (the profile's `business_date_clock`, recipe 8);
   - the batch since the baseline (recipes 4, 5). An empty statement or job log at the opening position is normal;
   - consumers of the scoped views: app, role, query count, which columns are read (recipe 10);
   - what the legacy batch costs for the latest closed business date (recipe 9): the baseline section 06 compares with;
   - declared view-to-view dependencies (recipe 14).
4. **Hop 1 as it is:** for each scoped view, its generated Snowflake SQL read in this run (recipe 2, the query in `<RUN>/analysis/q0N_view_sql.sql`, its result saved to `RUN.ANALYSIS_RESULTS` as `view_sql_<view>`), summarised in at most 5 lines: what runs and what hop 2 rebuilds. Never summarise from memory of an earlier run; cite the query file in the details.
5. **Scope:** `scope.views`; the landing feeds (the input contract); the target database. Out-of-scope views in one line. **A thin slice builds the parity dates** (section 04, "Parity dates"): the dates are chosen in SQL from the calendar at this step and saved as `parity_dates`, so the slice and parity use the same dates.

**Every query result is saved** (`references/evidence.md`, "Saving a result"), section `01`: the estate content, consumers, batch cost and the scope ranking.

**History rules for every query and access history check in this skill:**
- Only history at or after `legacy.history_baseline`, read from `AH_EXTRACT` and `QH_EXTRACT`. Report how much was excluded and the cut-off in one line.
- Query tags are `legacy.query_tag_format` (`key=value;...`): `regexp_substr(query_tag, 'app=([^;]+)', 1, 1, 'e')`.
- Dependencies on fully qualified names (`GET_LINEAGE` or exact `<db>.<schema>.<object>`), never on plain names.
- A business date ahead of the wall clock is a risk, unless `test_harness.simulated_clock` is true.

**Outputs:** `<RUN>/run.yaml` (step 0), `<RUN>/run_state.json`; the scope checks go in `<RUN>/gates/details/02_design.md` under "Scope".

## Scope is confirmed here, approved at the design gate

There is no scope gate. At step 0 the user picks the views and confirms the dates and targets in the conversation; the run record holds the choice. Show the scope in 3-5 plain lines before going on: the views with their readers, the business date, the batch cost baseline (say which build it was measured on), and any NOT FOUND or risk. Then go straight on to section 02 in the same turn.

**Evidence for the design card** (`references/evidence.md`): `evidence/e05_report_migration.sql` with one row per report the scoped views serve (tool, owner, legacy view; replay result `not yet run`, ready false). The proof gate updates the same rows. The design card opens with this scope as confirmed, and its approval approves it.

**Next:** load `sections/02_analyse_and_design.md`.
