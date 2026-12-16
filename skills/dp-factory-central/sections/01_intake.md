# Section 1: Scope: confirm the estate and agree what this product rebuilds

**Precondition:** the estate file exists (`/dp-factory-central setup`) and its prerequisites are in place (`references/prerequisites.md`), including this product's schemas. The skill only reads the legacy estate; it never changes it. The only input is the product name.

## Steps

All steps are read-only. Each query goes in a `.sql` file under `<RUN>/analysis/` and runs with `snow sql -c <connection> -f <file>` (SKILL.md, "SQL first").

0. **New product: choose what to rebuild.** There is no file to write. If `runs/<name>/run.yaml` (or a pinned demo record) does not exist:
   - list the consumer views in `legacy.consumer_schemas`, ranked by reads since `legacy.history_baseline` (access history, excluding `legacy.usage_exclude_roles` and the current user), with readers and last read; views no one reads at the bottom. Save it as `<RUN>/analysis/view_ranking.md` (`View | Reads | Read by | Last read | Used inside`; the report draws it on the scope tab). If the framework lists this product, pre-select the views it names;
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
   - consumer and landing schemas, with objects and rows;
   - the latest closed business date (the profile's `business_date_clock`, recipe 8);
   - the batch since the baseline (recipes 4, 5). An empty statement or job log at the opening position is normal;
   - consumers of the scoped views: app, role, query count, which columns are read (recipe 10);
   - what the legacy batch costs for the latest closed business date (recipe 9): the baseline section 06 compares with;
   - declared view-to-view dependencies (recipe 14).
4. **Hop 1 as it is:** for each scoped view, its generated Snowflake SQL read in this run (recipe 2, saved as `<RUN>/analysis/q0N_view_sql.sql`), summarised in at most 5 lines: what runs and what hop 2 rebuilds. Never summarise from memory of an earlier run; cite the query file in the details.
5. **Scope:** `scope.views`; the landing feeds (the input contract); the target database. Out-of-scope views in one line.

**History rules for every query and access history check in this skill:**
- Only history at or after `legacy.history_baseline`. Report how much was excluded in one line.
- Query tags are `legacy.query_tag_format` (`key=value;...`): `regexp_substr(query_tag, 'app=([^;]+)', 1, 1, 'e')`.
- Dependencies on fully qualified names (`GET_LINEAGE` or exact `<db>.<schema>.<object>`), never on plain names.
- A business date ahead of the wall clock is a risk, unless `test_harness.simulated_clock` is true.

**Outputs:** `<RUN>/run.yaml` (step 0), `<RUN>/run_state.json`, `<RUN>/gates/01_scope.md`; check detail in `<RUN>/gates/details/01_scope.md`.

## 🛑 Gate 01: scope

**Evidence before the card** (`references/evidence.md`): `evidence/e05_report_migration.sql` with one row per report the scoped views serve (tool, owner, legacy view; replay result `not yet run`, ready false). Gate 04 updates the same rows.

Card (`references/gate_protocol.md`): what you are approving (the views and dates, in plain words); the views in scope with their readers, the business date, the batch cost baseline (say which build it was measured on), and any NOT FOUND or risk. Approved by the factory role once the user answers.

**Next:** load `sections/02_analyse_and_design.md`.
