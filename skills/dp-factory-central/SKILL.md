---
name: dp-factory-central
description: "Modernise a Teradata workload that already runs on Snowflake through a virtualisation layer (AIM-V / Datometry, 'hop 1') into governed dbt data products on Snowflake ('hop 2'). Starts from the existing virtualised estate (it does not build it): discover the estate and write its settings from a short interview; analyse it from what runs on Snowflake (generated SQL, query and access history, cost, column-level usage, report query patterns, lineage, classification, profiling and data quality); turn the evidence into data quality rules; draft the estate's data product framework; design layers; build and deploy one dbt Project on Snowflake per estate, extended by every product run, with three data layers: foundational (FDP, one model per source), business data products (BDP: shared BDPs owned by the central team and domain BDPs, with enforced contracts) and use-case BDPs (UC) that reports are built on, with tests, incremental logic and legacy-parity tests; where a cloud data lake is being hydrated, a data-level gap analysis of the lake against the AIM-V landing layer (readiness per product, gap register, change requests); then governance, semantic view and Cortex Agent, with a human gate at every step. Use when: Teradata migration hop 2, AIM-V / Datometry estate, legacy data product rebuild, data product factory, TD modernisation. Triggers: dp-factory, dp-factory-central, hop 2, data product factory, modernise Teradata, AIM-V, Datometry, legacy to dbt data product, data product framework, hydrated lake gap analysis, lake readiness."
---

# dp-factory-central: Teradata hop 2 data products on Snowflake, one dbt project per estate

## Principle

Snowflake sees the **data**, not only the code: values, profiles, lineage, usage, classification and quality, where the legacy estate already runs. The agent queries that evidence and shows each result. In every section it:
- states what it is about to check;
- writes and runs native Snowflake SQL;
- shows the result;
- proposes;
- stops at a human gate.

| Who | Does |
|---|---|
| **Snowflake** (deterministic) | evidence and enforcement: `SYSTEM$CLASSIFY`, `GET_LINEAGE`, `ACCESS_HISTORY`, system DMFs, tag-based masking, row access, semantic views |
| **dbt** (deterministic) | build and prove: models, contracts, tests from the DQ rules, legacy parity, unit tests |
| **agent** (probabilistic) | reads the evidence and the generated SQL, proposes rules, design, models and tests |
| **human** | decides at each gate |

A proposal stands only after a query, a dbt test or a gate confirms it.

## Layers and projects

landing (legacy, read-only) → **FDP** (foundational: one model per source, fixes the delivery: types, trims, the source's own codes, dedup, latest delivery, rejects, SCD2 as it arrived; no joins across sources) → **BDP** (business data product: sources combined into one entity, keys across systems, conformed dimensions, shared facts, reference data and code lists, domain definitions, derivations, metrics, scope, the row-access column; enforced dbt contract) → **UC** (optional use-case BDP: one report's filters, thresholds, aggregations, layout) and **SEMANTIC** (semantic view, agent, over BDP). **FACADE** views rebuild the legacy shape from BDP and are **used for testing**; by convention no BI is built on them (a soft rule: a BI reader is flagged, not blocked).

- **One project per estate** (the central project, object `framework.central.project_object`, folder `<PKG>/<framework.central.run_dir>/dbt/`, default `runs/central/dbt/`). Every product run extends it; it is never recreated. Folders: `models/fdp/<source>/`, `models/bdp/shared/`, `models/bdp/<domain>/`, `models/use_case/<domain>/<use case>/`, `models/facade/<domain>/`, `semantic/<domain>/`. Each domain has its own folder block in `dbt_project.yml` with its own locations.
- **BDPs read FDP and shared BDPs with `ref()`.** A dimension or fact more than one domain uses is a **shared BDP** in `models/bdp/shared/`, owned by the central team; domain BDPs are in `models/bdp/<domain>/`, owned by the domain.
- **Reports and apps read a BDP, a use-case BDP or a semantic view**, never FDP. Existing reports keep running on AIM-V until they move. A legacy view whose output consumers need becomes a BDP with modern names, a contract and the corrections applied.
- Each rule is placed with its layer and its **owner** (project, domain or use case); split rules are placed part by part. Logic is promoted one way: UC → domain BDP → shared BDP, when a second consumer needs it.
- Ownership is by folder (CODEOWNERS style): one project, one release process. A breaking change to a BDP others read is shown at the gate with its impact list (the dbt `ref` graph, query history, lineage) and released in one dbt release; dbt model versions are not used.

Layers, owners, folder ownership and change control: `references/projects_and_change_control.md`. The data model is proposed at the conventions gate and refined at the design gate, each time in `analysis/data_model.md` (`references/modelling_methods.md`, "The data model page"). With a target logical data model, both start from it ("Target logical data model" below).

### Where it builds: prerequisites first

**Everything the skill runs on is a prerequisite an administrator provides before the first command:** the factory role
and the people who hold it, warehouses, Cortex access, the databases and schemas the skill builds in, read on the estate
and Snowflake's records, the governance grants, and the consumer roles the access proof uses. The skill creates no role,
warehouse, database or schema and grants nothing (`references/prerequisites.md`). Setup asks for the names, checks each
live, and when something is missing writes the request for the administrator (`prereqs.py md`, `prereqs.py sql`) and
stops there.

Every schema is a **location** (9 keys): factory `run`, `governance` (apply mode only); central `dbt` (the one
project object), `fdp`, `audit`; and per **domain** `bdp`, `uc`, `facade`, `semantic`. Domain locations are a
pattern with `{DOMAIN}` (the run record's `domain`, else its product; `{DOMAIN}` is allowed in domain keys only), so each
domain's schemas can be granted to that domain only. Shared BDPs build in the `bdp` location of domain `SHARED`
(or `locations.bdp_shared` if given). Old keys are still read: `central_dbt`/`domain_dbt` as `dbt`,
`central_audit`/`domain_audit`/`product_audit` as `audit`; `edp` and `contract` are refused. Locations are resolved by
`<PY> <SKILL>/scripts/prereqs.py show --runspec <run>` (or `--product <name>`) from the estate file's `locations:`.
Schema names written elsewhere in this skill (`<target db>.BDP`, `<factory db>.RUN`) are only defaults: always use the
resolved location.

### Storage: standard tables or Snowflake-managed Iceberg

`storage:` in the estate file decides how the physical tables (FDP, BDP: incremental models) are built, for all
layers or each area apart (`storage: {central: {...}, domain: {...}}`: `central` is FDP, `domain` is BDP). Views
(use-case BDPs, facades) are views either way.

| `format` | Tables are | Needs |
|---|---|---|
| `native` (default) | standard Snowflake tables | nothing more |
| `iceberg` | Snowflake-managed Iceberg (Snowflake is the catalog) on the organisation's `external_volume`, `iceberg_version` 2 or 3 | `USAGE` on the volume, and the volume verified (`system$verify_external_volume`); a prerequisite |

With iceberg: fill `<storage.central.*>` and `<storage.domain.*>` in the project's `dbt_project.yml` (`table_format: iceberg`, `external_volume`, and `iceberg_version`
on dbt 1.12+); contract data types must be ones Iceberg holds (`varchar` with no length, `timestamp_ntz(6)` or
`timestamp_ltz(6)`, no `timestamp_tz`; the validator checks every contract); tags and policies are set with
`alter iceberg table` (the macro does it), DMFs still with `alter table`. `external_volume: SNOWFLAKE_MANAGED` cannot be
used: dbt Projects on Snowflake sends a `BASE_LOCATION` that Snowflake rejects for Snowflake-managed storage (seen on
dbt 1.9.4 and 1.12.3). Switching an existing model to Iceberg needs `--full-refresh` (a gate decision). dbt's own
temporary tables during incremental runs stay standard and are dropped.

### Governance: optional

`governance.mode` (estate file; a run record may override) decides how far the skill goes. Only `apply` creates or binds
anything.

| Mode | Design (02) | Build (03) | Release (05) | Prerequisites |
|---|---|---|---|---|
| `apply` | classify (`SYSTEM$CLASSIFY`, `auto_tag: false`), choose the audience column | `meta.pii_type`, tags set by `dpf_apply_tags` | create or reuse tags, masking and row access; bind them; contacts; per-role proof | governance location, `APPLY` grants, consumer roles for the proof |
| `analyse` (default) | classify read-only, propose the audience column and entitlements | `meta.pii_type` documented, **no tags** (`dpf_governance: analyse`) | write the proposed tag, masking and row access bodies and entitlement rows to `<RUN>/governance/proposed/` with the evidence; create, tag, bind and grant nothing; no per-role proof | `SNOWFLAKE.CLASSIFICATION_ADMIN` only |
| `off` | no classification: **every column is treated as sensitive**, so only counts and distinct counts are ever shown, never codes or row values | no tags | governance steps skipped; the card says so in one line | none |

In `analyse` and `off`, AI vs BI runs as the factory role only (no policy, so every role sees the same rows), and
quality monitors (DMFs) stay optional as before: they are data quality, not governance.

### Target logical data model: optional

`target_model: {source, name, version, owner}` in the estate file names the organisation's target logical data model.
`source` is a CSV, XLSX or YAML path or a table FQN; the columns are those of `assets/target_ldm_template.csv`
(entity, attribute, descriptions, data type, keys and references, nullable, domain, owner, classification, synonyms).
Setup asks whether there is one and where; it is given, never searched for. `ldm.py check` then `ldm.py load` put it in
`RUN.TARGET_LDM` (estate level, versioned). With it:

| Stage | What the target model does |
|---|---|
| Estate conventions | target entities become the planned central BDPs (`models/bdp/shared/`) or domain BDP entities; the bus matrix comes from its relationships; naming from its attributes |
| Understand and design | `ldm.py match`: each legacy column reports read is matched to a target attribute (`ldm_match`); gaps both ways (`ldm_unsourced`, `ldm_unmodelled`) are decisions on the design card. The mapping is legacy column → target attribute → model column |
| Build and prove | `ldm.py contract --entity E` writes the dbt YAML stubs the BDP contracts start from; `ldm.py conformance` (`e16`) compares the built model with the target on the proof card |
| Release | target classification and owner seed the tags and row access (Snowflake classification still confirms them); descriptions and synonyms feed the semantic view |

Every departure from the target is a conclusion with its reason. Without a target model, the model is derived from the
estate. Details: `references/modelling_methods.md`, "Target logical data model".

## One role

The factory role (`target.factory_role`) reads the estate, builds, tags, creates or reuses and binds the governance policies, sets contacts, attaches DMFs and records every gate decision. The control is the human answer at the gate: **never record an approval before the user has answered.** Consumer roles are used only to prove what each audience sees.

## When invoked: do this without being told

### Where it runs

| | Cortex Code Desktop or CLI | Cortex Code in Snowsight (a workspace) |
|---|---|---|
| `<SKILL>` (this folder) | `<PKG>/skill` | `<workspace>/.snowflake/cortex/skills/dp-factory-central` |
| `<PKG>` (estate file, framework, runs) | `dirname "$(readlink ~/.snowflake/cortex/skills/dp-factory-central)"` | the workspace root (`DPF_HOME` overrides) |
| `<PY>` | `<PKG>/.venv/bin/python` | `python3` (3.9 or later). Nothing to install: the scripts use the standard library and the PyYAML copy in `<SKILL>/scripts/yaml/` |
| SQL | `snow sql -c <connection> -f <file>` as the factory role | the SQL tool, running the same `.sql` file statement by statement, after `use role <factory role>; use secondary roles none; use warehouse <factory warehouse>;` |
| dbt deploy | `snow dbt deploy` | `create dbt project <object> from 'snow://workspace/<workspace FQN>/versions/live/<project folder>'` (first time), then `alter dbt project <object> deploy from '...'` |

In a workspace the sandbox never logs in to Snowflake (no DDL, DML or queries from scripts; `DPF_ALLOW_LOGIN=1` overrides). A script that needs Snowflake writes the SQL file (`<RUN>/sql/`, `analysis/hydration/sql/` or `semantic/sql/`) and prints `SQL TOOL: run <file>`; run it with the SQL tool and carry on as the script says:
- `validate_framework.py --live` → `sql/live_check.sql`: every query must return a row; one that returns none or fails is a NOT FOUND or a missing privilege, reported the same way;
- `run_state.py init` → `sql/init_approvals.sql`;
- `run_state.py approve` → `sql/approve_<gate>.sql`: it inserts the decision only when the gate's evidence is complete; if its last query returns the decision, run `run_state.py confirm --gate <gate> --user <APPROVER_USER>`, otherwise the gate is not approved (say why, from the evidence checks);
- `ai_vs_bi.py` → one file per consumer role: run each in a session with only that role; each answer is saved to `RUN.ANALYSIS_RESULTS` by the statement after it;
- before rendering cards or the report: `<PY> <SKILL>/scripts/evidence.py snapshot-sql --runspec <product>`, run it, save the value as `<RUN>/evidence/snapshot.json` (a render cache of the evidence tables, never cited as evidence).

Only Snowflake's row in `RUN.APPROVALS` counts as a decision. Use absolute paths.

| Command | Does | Needs |
|---|---|---|
| `/dp-factory-central setup` | records the AIM-V estate, the hydrated lake, the target logical data model (if any) and the build locations as the user and administrator give them, checks each live, and writes `framework/estate.yaml` from at most 4 short screens (`sections/setup.md`) | a Snowflake connection, and the estate's and lake's names |
| `/dp-factory-central conventions` (alias `framework`) | drafts the estate conventions: the data product framework (`sections/00_framework_draft.md`), ending at the conventions gate | the estate file |
| `/dp-factory-central <name>` | runs the product's next stage: understand and design, build and prove, or release. A new product starts with the views: the user picks them in the conversation and the skill records them in `runs/<name>/run.yaml` | the estate file and the framework |
| `/dp-factory-central <name> design\|proof\|release` | runs that one stage; every earlier gate must be approved | as above |

**Gate records** (`references/gate_protocol.md`, `references/evidence.md` "Approval and verification"): `run_state.py approve` (stores `evidence_hash`, `card_hash`, `result_query_ids`), `run_state.py verify --runspec <run>` (lists approved gates whose evidence or card changed since approval), `run_state.py reopen --gate <gate>` (supersedes that gate's approval and every later one).

The user writes no YAML. Setup writes the estate file; the conventions stage writes the framework; the design stage writes the run record when the views are confirmed. Each is a record of answers given in the conversation, and can be edited by hand.

1. **Resolve.** `<name>` resolves to `runs/<name>/run.yaml`; with none, the design stage starts the product with its scope questions (`sections/01_intake.md` step 0). `conventions` (or `framework`) resolves to `framework/estate.yaml`; with none, run setup first (it asks the questions and writes it). A path to an estate file or run record is used as given, without the questions. No argument: list the runs under `runs/` and the products in the framework, and ask.
2. **Read `references/snowflake_gotchas.md`, `references/gate_protocol.md`, `references/evidence.md` and `references/prerequisites.md`** before the first command. Create the evidence tables once per factory (`assets/sql/evidence_tables.sql`, as the factory role): every number a gate card or the report shows comes from them.
3. **Validate:** `<PY> <SKILL>/scripts/validate_framework.py <product> --live`. Show the connection banner and say the skill works on this connection, which may differ from the chat session's. **TEST HARNESS RUN:** say so once; the `test_harness` rules apply. A NOT FOUND comes with the closest names: offer them, and change the run record only with the user's answer.
4. **New or resume:** `run_state.py show --runspec <product>` if `<RUN>/run_state.json` exists (ask: resume or fresh), else `run_state.py init`.
5. **One stage at a time, each ending at its gate** (`references/gate_protocol.md`). Inside a stage, load its sections in order and go from one to the next without a stop. After an approval, go straight on to the next stage in the same turn; never end a turn at a stage boundary.
6. **Log skill problems as they happen**, one line each in `<RUN>/skill_feedback.md`: `section | what happened | what you did instead | suggested fix`. Before each gate, check the section left a line for every workaround (a failed query pattern, a missing command, a step that did not fit); a gate with workarounds and no feedback lines is not ready.

The run record's connection and warehouses override workspace or session defaults (e.g. an AGENTS.md "use warehouse X").

## Stages

One stage per estate, then three per product. Section files keep their numbers; the user works in stages.

| Stage | Sections (files) | Main outputs | Gate (card) | Approvers (parts) |
|---|---|---|---|---|
| Estate conventions (once per estate) | `sections/setup.md`, `sections/00_framework_draft.md` | `framework/estate.yaml`, `RUN.TARGET_LDM` (with a target model), the framework file, rationale, data model | 🛑 conventions (`gates/00_conventions.md`) | central lead; each domain owner for their boundary |
| 1. Understand and design | `sections/01_intake.md` (scope), `sections/02_analyse_and_design.md` | run record, run id, scope; findings, assumptions, rules, **`dq_rules.yaml`**, design, mapping, decisions; with a lake, the gap analysis D1-D7 (`analysis/hydration/register.md`); with a target model, the match to it | 🛑 design (`gates/02_design.md`) | central, domain, each use case, hydration (with a lake) |
| 2. Build and prove | `sections/03_build.md`, `sections/04_deploy_and_test.md` | the one project extended (`<central run_dir>/dbt/`): FDP, shared BDP, the domain's BDP, UC and facade models, with a test per DQ rule; verifier results, repeat runs, parity ledger | 🛑 proof (`gates/04_proof.md`) | central, domain |
| 3. Release | `sections/05_serve_and_govern.md`, `sections/06_evidence.md` | row access, role proof, DMFs where needed, contacts, semantic view, agent, AI vs BI; then the one-page `EVIDENCE.md` (project and domain handover) and the project `README.md` updated | 🛑 release (`gates/05_release.md`), before 06 | domain / data owner |

Setup has no gate: it is confirmed screen by screen and reviewed at the conventions gate. Scope (01) has no gate: the views are confirmed in the conversation and approved as part of the design gate. Section 06 is the release handover, written after the release gate. Never skip a gate. Gate ids: `conventions`, `design`, `proof`, `release`; the old ids (`framework`, `scope`, `design`, `build`, `parity`, `serve_govern`) are still accepted for runs started before. `run_state.py` takes `--stage` as well as `--gate`.

## Skills, by step

Each section names the skill at the step that needs it. Load it with the skill tool (`skill data-governance`, `skill data-quality`, `skill agent-studio`, `skill dbt-projects-on-snowflake`, `skill dbt-snowflake-authoring`): they are bundled with Cortex Code or installed as add-ons, so never decide one is missing from a file search. Then load only the named file; the gate answers the skill's own approval stops. If the skill tool really cannot load one, log it in `skill_feedback.md` and use the section's own SQL.

| Step | Skill → file |
|---|---|
| setup: check the estate objects the user names | `sub-skills/aimv-estate` CONFIRM; the `snowflake-object-discovery` agent only for an object the user does not know |
| 00–06: read the estate | `sub-skills/aimv-estate` → `references/reading.md` (generated SQL first) |
| 02: native classification; 03, 05: tags, policies (`assets/sql/governance_objects.sql` unless `governance.use` names central ones), contacts | `data-governance` → `workflows/sensitive-data-classification.md`, `workflows/data-policy.md`, `workflows/object-contacts.md` |
| 02: quality baseline and recommendations; 05: DMFs | `data-quality` → `workflows/adhoc-assessment.md`, `workflows/monitor-recommendations.md`, `workflows/expectations-management.md`, `workflows/dmf-filter.md`, `workflows/circuit-breaker.md` |
| 04: data diff on a failing parity test | `data-quality` → `workflows/compare-tables.md` |
| 02, 03: modelling, YAML, tests, contracts | `dbt-snowflake-authoring` (companion skill, installed beside this one); `references/projects_and_change_control.md` |
| 02 part D (estate file names a lake): hydrated data gap analysis | `references/hydration_gap_analysis.md`, `scripts/hydration_gaps.py` |
| setup, 00, 02-05 (estate file names a `target_model`): target logical data model | `references/modelling_methods.md` "Target logical data model", `scripts/ldm.py` |
| 03, 04: deploy, execute, monitor, schedule | `dbt-projects-on-snowflake` → `deploy/`, `execute/`, `monitoring/`, `schedule/` |
| 03, 04: independent check | `dbt-verify` agent with `references/dbt_verify_brief.md` |
| 05: semantic view, agent | `agent-studio` → `semantic-view/creation/SKILL.md`, `agent/creation/SKILL.md`, `agent/test/SKILL.md` |
| 05: listing (optional) | `data-products` |

Section 06 lists the skills each section actually loaded.

## SQL first

- Every query goes in a `.sql` file under `<RUN>/` and runs with `snow sql -c <connection> -f <file>` (zsh traps: `!`, globs and heredocs in inline `-q`). On Desktop or the CLI, never run a run query through the chat session's own SQL tool: that is a different connection and role (often ACCOUNTADMIN), so the check would not be the factory role's. In a Snowsight workspace the SQL tool is the only way: run the file's statements in order, starting with its `use role` line ("Where it runs").
- Write files with the file tool; never use heredocs or a command that starts with a bare `cat` (it waits for keyboard input and stalls the session).
- **Results live in tables, and no number is typed.** Both rules have one home: `references/evidence.md` ("Saving a result", "Result references", "Conclusions"). Never write a query result to a CSV, JSON or text file; Markdown and YAML hold decisions and narrative only.
- **Efficiency guards** (`references/evidence.md`): every SQL file sets `statement_timeout_in_seconds` and `query_tag = 'dpf:<run>:<section>:<file>'`, so the factory's own cost is measurable by tag; history is read once per run into `AH_EXTRACT` and `QH_EXTRACT` (`sub-skills/aimv-estate/references/reading.md`, recipe 0); each scoped legacy view is evaluated once per parity date into `LEGACY_BASELINE` (recipe 15); large results are aggregated or capped before saving; every history step states its cut-off (`references/snowflake_gotchas.md`, "ACCOUNT_USAGE latency"). Optional: `target.factory_heavy_warehouse` for parity, the lake comparison and builds.
- JSON results are flattened in SQL (`RESULT_SCAN(LAST_QUERY_ID())`, `FLATTEN`), not parsed in Python.
- dbt runs as `execute dbt project <object> args = '...'` from a `.sql` file.
- Python only through the shipped scripts in `<SKILL>/scripts/`: `validate_framework.py`, `run_state.py` (including `set` for a gate choice written to the run record or framework), `render_gate.py`, `dq_rules.py`, `hydration_gaps.py`, `ldm.py`, `prereqs.py`, `ai_vs_bi.py`. Write no per-run Python, including `python -c` one-liners: to read query output, select fewer columns or query the saved result table; to read a result, query its saved table; to change YAML, use `run_state.py set` or the editor. If you find you need a script, log it in `skill_feedback.md` as a missing command.
- **No provisioning.** Never create a role, warehouse, database or schema, and never grant a role or a privilege to the factory role: those are prerequisites. When one is missing, write the request (`prereqs.py md`, `prereqs.py sql`) for the administrator and stop. Inside the locations the factory role creates its own tables, views, dbt projects, policies, tags, semantic views and agents, and grants consumers `SELECT` on what it built (section 05).
- **Admin statements** (`prerequisites.sql`, `assets/bootstrap/factory.sql`, anything as ACCOUNTADMIN) are shown to the user and run by an administrator, never by the agent.

## Guardrails

- **Read-only estate.** Never create, change or tag anything in the legacy database. Classify it with `auto_tag: false`; no DMFs on landing tables.
- **Classify before reading values. Aggregates only;** never row values of classified columns. With `governance.mode: off` nothing is classified, so treat every column as classified.
- **Business date, not wall clock:** from the estate profile's `business_date_clock`, never `CURRENT_DATE`.
- **No silent fixes.** Models may change; a test threshold, `where`, tolerance or policy changes only through a gate.
- **No access claims before the proof:** who sees which rows is stated only after the policy body is read and the per-role proof runs (section 05).
- **Follow the run record.** Never substitute a similarly named object for one that is missing.
- **Respect the line.** Reports, apps and semantic views read BDP, UC or semantic only, never FDP. A source or feed issue is fixed in its FDP model, never in a BDP. A change to a BDP others read follows `references/projects_and_change_control.md`.
- **Read-only lake.** The hydrated lake (`lake.database`) is compared, never changed: no objects, tags or DMFs in it. FDP reads a source from the lake only after its gaps are closed and parity passes on it.
- **Off-limits material** (`test_harness.off_limits`, excluded databases) is never read or used as evidence.

## Output

Under `<RUN>`: `analysis/`, `design/`, `build/`, `governance/`, `semantic/`, `gates/` (cards, `details/`, HTML), `report.html`, `EVIDENCE.md`. The one dbt project is under `<PKG>/<framework.central.run_dir>/dbt/` (a sandbox run may override it with `target.central_run_dir`, `target.central_project_object`, `target.central_database`). Decisions are recorded in `<factory.database>.RUN.APPROVALS`.
