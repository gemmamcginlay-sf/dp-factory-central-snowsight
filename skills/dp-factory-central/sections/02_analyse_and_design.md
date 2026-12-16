# Section 2: Analyse and design: evidence from Snowflake, data quality rules, the data model, and the hydrated data gap analysis

**Purpose:** learn the subject area from what Snowflake knows about the data (metadata, lineage, usage, classification, values, quality), test every assumption the design rests on, turn the results into data quality rules, and refine the framework's data model into this product's. One gate approves evidence, rules and design together.

**Inputs:**
- the run record and estate file (profile read with `sub-skills/aimv-estate/references/reading.md`);
- the framework (`framework:`), including `shared_models`, its `analysis/data_model.md` and the validator's NOTE lines;
- `references/assumption_checklist.md` (what to test, and the rule each test becomes);
- `references/hydration_gap_analysis.md` (part D, only when the estate file names a lake: `lake.database`);
- `references/modelling_methods.md` (layers, the data model page), `references/rule_placement_decision_tree.md`, `references/projects_and_change_control.md` (owners, folder ownership, change control).

Narrate each step in one line: what you check, the result (counts only), what it means. Queries go in `<RUN>/analysis/qNN_<topic>.sql`.

## A. Evidence

1. **Scope from the consumers back.** `GET_LINEAGE('<db>.<schema>.<view>', 'TABLE', 'UPSTREAM', 5)` from each scoped view, plus batch lineage from the generated batch statements (recipe 6). Lineage stops at the virtualisation layer's session tables; take the landing-to-mart edges from the statements that read landing and write marts.
2. **Usage:** apps, roles and columns read per scoped view (recipe 10), and how reports query it (recipe 11). Columns never read are retire candidates for the mapping. Each report with its own query shape is a **use-case candidate**: a UC model if its filters, thresholds or aggregations are not answered by BDP or the semantic view, otherwise nothing. Record each report's parameter values (`?` in the shape) from the query text before literals are stripped, or mark them assumed: the section 04 replays need them. With a history baseline less than one reporting cycle old, say on the card that usage rests on that window.
3. **Classify first** (`governance.mode` apply or analyse; with `off`, skip this step, say so in one line, and treat every column as sensitive: counts and distinct counts only, never codes or values). Load `data-governance` with the skill tool (`skill data-governance`; it is bundled with Cortex Code, so do not look for its files on disk), then read only `workflows/sensitive-data-classification.md` (analyse results step). On the legacy estate run `SYSTEM$CLASSIFY` with `{'auto_tag': false}` on the scoped landing tables (add `'classification_profile'` only if the estate file names one under `governance.use`): the estate is read-only. Flatten the result in SQL (the result is an OBJECT keyed by column: `flatten(r.$1)`). The categories found become the `PII_TYPE` values (section 03). If you reuse an earlier run's result for the same tables, say so on the card as evidence ("classification: reused from <run>, same tables"), never silently. Clear PII where tokens were expected is a breach and goes on the card.
4. **Read the legacy logic from what runs.** Generated Snowflake SQL first: each view (recipe 2) and each batch statement as executed (recipe 3; query history when the statement log is empty, filtered to jobs whose targets exist in the current build). Teradata text and BTEQ only for names behind translation aliases, objects with no generated text, and the intent of an emulated construct. Each rule records: kind, where it lives, the exact fragment, and whether it came from generated SQL or Teradata text. Add one rule per translation trait in the profile (recipe 7). Audience copies: compare their definitions after alias normalisation (recipe 21). For a large estate, split the reading across sub-agents, one per job or view group. **Re-test the framework:** any framework finding about keys, joins or coverage is re-tested with the join this batch actually performs; a difference is a framework correction on the card.
5. **Test the assumptions** (`references/assumption_checklist.md`): one aggregate query each, with result and status (CONFIRMED / REFUTED / PARTIAL). Every rule from step 4 is a hypothesis until tested here. A refuted assumption is a finding with a design response (part C), not a failure.
6. **Baseline the quality.** `skill data-quality`, then read `workflows/intent-routing.md` and `workflows/adhoc-assessment.md`. Run the system DMFs inline (not attached) on the scoped landing tables' keys, codes and dates (`NULL_COUNT`, `BLANK_COUNT`, `UNTRIMMED_STRING_COUNT`, `DUPLICATE_COUNT` on a plain column, `ACCEPTED_VALUES`). Write `<RUN>/analysis/dq_baseline.md`: `Table.column | Metric | Value | What it means | Becomes` (the DQ rule or design response, or "nothing: clean"). Run nothing that attaches a DMF to the estate.

## B. Data quality rules

7. **Write `<RUN>/analysis/dq_rules.yaml`** (template `assets/dq_rules_template.yaml`). One rule per thing the product must keep true:
   - each assumption, through the checklist's "rule it becomes" column;
   - each refuted assumption's design response (e.g. cleaned codes → accepted values on the cleaned column);
   - each baseline finding that needs one (step 6, `from: recommended`).

   Every rule is a dbt test. Each rule says what it measures **today** on legacy (the step 5–6 result) and what is **expected** on the product; thresholds come from those results, not from the agent. A `warn` rule's threshold is the level expected, so it does not warn on every build. **No DMFs here:** they are chosen at gate 05 on the built tables. Check it: `validate_framework.py <product>`.

## C. Design

8. **Fit to the framework.** Any convention the data contradicts gets a design response or a proposed framework change (a diff, on this card, applied after approval with `run_state.py set --file framework` or the editor). Shared BDPs (`shared_models`, layer BDP, in `models/bdp/shared/`, owned by the central team):
   - one this product uses that is **built** is read with `ref()` and a `relationships` test, never re-implemented;
   - one that is **planned** is **added to `models/bdp/shared/` in this run** (project part of the design, signed by the central lead), and its status set to `built` after gate 04. The validator lists each as "this product reads shared BDP X (planned): add it to models/bdp/shared/ in this run (project part of gate 02)";
   - one that must **change** for this product: a non-breaking change (a new column) goes in the project part; a breaking one (a column removed or renamed, a type, grain or meaning change) goes on the card with its impact list (the models that `ref()` it, the roles that read it from query history, the objects downstream from lineage) and is released in one dbt release with every reader built and tested (`references/projects_and_change_control.md`). dbt model versions are not used.
   - an entity only this product uses stays in this domain's BDP; if the evidence shows a second domain needs it, propose it as a new shared BDP (framework change).
   - **Input check before the gate:** list every landing table each BDP model needs (from the mapping) and the FDP model or shared BDP it reaches the BDP through. A landing input with no FDP model needs one added to the project part now: nothing but FDP reads landing. A gate 02 design with an unmapped input is not ready.
   - **Audience roles and shared BDPs:** if row access restricts an audience (gate 02 audience column), say on the card whether that audience reads any shared BDP directly. A shared BDP carries every audience value, so an audience-restricted role either reads only its domain BDP, use-case BDPs and the semantic view, or the project part adds row access to the shared BDP. Decide it here, not at gate 05.
9. **Refine the data model** (`<RUN>/analysis/data_model.md`, `references/modelling_methods.md` "The data model page"). Start from the framework's model. Plan each BDP model backwards from the legacy view (`dbt-snowflake-authoring` → `references/modelling.md`, and `contracts-and-versions.md`): grain, business key (cite its assumption), surrogate key, history, consumers. Place models by what they do and who owns them:
   - **FDP** (project part, central team): one per source, one-to-one; single-source reference data stays here, typed.
   - **Shared BDP** (project part, central team, `models/bdp/shared/`): several sources made one entity, keys across systems, shared facts and conformed dimensions, reference data and code lists, definitions used by more than one domain.
   - **Domain BDP** (domain, `models/bdp/<domain>/`): the domain's facts and dimensions with its business logic (CASE logic, flags, scope, point-in-time joins to shared BDPs, FX conversion), and domain-only entities; reads FDP and shared BDPs with `ref()`. A star: dimension attributes live in the dimensions and are not folded into the fact.
   - **UC** (domain, owned by the use case): only for the use-case candidates from step 2.
   - **FACADE** (domain, for testing): the legacy shape rebuilt from BDP where a parity test needs it (legacy names, keys, retention, a kept defect). Soft rule: no BI is built on it.
   - A legacy view whose output consumers need becomes a **BDP** (or a use-case BDP): modern names, contract, corrections applied. Reports are built on BDPs only.

   The page's "what changed" table says, model by model, what the framework proposed, what the data showed, and what the model is now.
10. **Place every rule** (decision tree), with its layer, folder and owner; split a rule that mixes concerns and place each part:

    | Rule kind | Layer | Owner |
    |---|---|---|
    | 1. fixes how one source delivers: casts, units, dedupe latest delivery, rejects, SCD2 close-off | FDP | project (central team) |
    | 2. several sources into one entity, keys across systems, code lists, rules true whoever asks or regulated (sign, account currency, trading entity, regulatory flags), anything used by more than one domain | shared BDP | project (central team; steward for definitions) |
    | 3. domain definitions two reports agree on: scope, routing, flags, defaults, derived measures, point-in-time joins, FX conversion, domain-only entities | domain BDP (in the fact or dimension it describes) | domain |
    | one report's filters, thresholds, aggregations | UC | use case |
    | report codes, formats, legacy keys, legacy retention, legacy defects | FACADE (for testing) | migration |
    | one wide row a report needs | UC (use-case BDP) | use case |
    | audit columns | retire | — |
    | audience copies | row access on BDP (section 05) | platform |

    `rules.md` gets the columns `Layer | Folder | Owner`. Promotion runs one way: UC → domain BDP → shared BDP.

11. **Materialisation.** Default dbt incremental, `delete+insert`. Record per model: `unique_key` (a snapshot model replaces whole dates, so its key is the date column), the `is_incremental()` filter, and the reprocessing rule for late reference changes (in a domain BDP, from the change dates its FDP and shared BDP inputs carry). Every BDP model (shared and domain) carries the enforced contract. A dynamic table only as a recorded exception. Cite the legacy cost and volumes (recipes 9, 13).
12. **Mapping** (`<RUN>/design/mapping.yaml`): BDP column ← legacy column(s) ← source column(s), with rule ids, DQ ids, classification and description. Every column a consumer reads is mapped, or retired with its read count.
13. **Source to target** (`<RUN>/analysis/source_to_target.md`): today's lineage of the scoped views (landing → marts → views, named), the proposed models, the legacy-to-target table at **model** level, and the same at **column** level for every column a consumer reads (`Legacy view.column | Read by | Today: how it is derived | Proposed: model.column | What changes`). It does not restate decisions.
14. **Design decisions** (`<RUN>/design/design_decisions.md`): one DD-nn per non-obvious choice, as `Today | Proposed | Why | Evidence`. This file is the only place a decision is written out; every other file cites the id.

## D. Hydrated data gap analysis (when the estate file names a lake)

15. **Can the lake feed this product?** Follow `references/hydration_gap_analysis.md`, steps D1 to D7, on the landing tables part A found: what is used (`demand.yaml`), matching lake columns by value (`hydration_gaps.py match`), rows, history and timing, and values on the matched keys (`hydration_gaps.py compare`), each difference explained as a rule or a gap (`gaps.yaml`), then `hydration_gaps.py register`, then `hydration_gaps.py evidence` and run the `evidence/e14_lake_readiness.sql` it writes (the report's Lake readiness tab reads `RUN.LAKE_SOURCES` and `RUN.LAKE_GAPS`). Counts only. A rule a gap needs (effect `rule`) is placed in FDP with owner project (central team); a legacy rule the lake already applies is recorded so it is not built twice. The design says, per source, what FDP reads: the AIM-V landing layer (the default; always while BLOCKED) or the lake (READY or READY WITH RULES, covering every business date built). With no `lake:` in the estate file, say in one line that the gap analysis was skipped.

**Outputs:**
- `analysis/findings.md`: **the narrative**, at most 10 numbered items, each "what we found (one number) → what it means → design response (id)". The tables behind it are appendices: `assumptions.md`, `rules.md`, `dq_baseline.md`.
- `analysis/dq_rules.yaml`, `analysis/data_model.md`, `analysis/source_to_target.md`;
- `design/design.md` (layer and materialisation tables split into **project** (FDP, shared BDP) and **domain** (domain BDP, UC, facade), the shared BDPs this product reads, adds or changes, unit test list), `mapping.yaml`, `design_decisions.md`, and `design/bdp_impact_<name>.md` for any breaking change to a BDP others read;
- with a lake: `analysis/hydration/` (`demand.yaml`, `column_map.yaml`, `gaps.yaml`, the `q_*.sql` queries, `register.md`, `change_requests.md`);
- `gates/02_design.md` and `gates/details/02_design.md`.

## 🛑 Gate 02: evidence & design

**Evidence before the card** (`references/evidence.md`): `evidence/e09_estate_inventory.sql` (the legacy estate in scope, measured: feeds, jobs, marts, views, what each does in plain words, then one row per problem with the decision that answers it), `evidence/e10_column_lineage.sql` (every column a report reads: the rule today and now in plain words, the target column, the semantic view field), `evidence/e11_report_trace.sql` (the most-read report traced end to end, both queries and both results), `evidence/e13_design_lineage.sql` (every feed to every report through each layer, one row per edge: the design the build will follow; an input with no FDP model shows as a gap here, before the build), and `evidence/e08_decision_impact.sql`, one row per decision that changes a value a report shows (a split rule, a default, an exclusion): rows that change and their GBP on the legacy views, the before / after value of the measure the report uses, the reports affected. A decision whose impact is not measured is not ready. Items the card defers to a later gate (a policy review, a breach report) go in `CARRIED_ITEMS`; departures from this section go in `EXCEPTIONS` (`evidence/e06`).

Card (`references/gate_protocol.md`): what you are approving in two sentences; the data model in one line linking `analysis/data_model.md`; the design in **parts, each with its approver** (`references/projects_and_change_control.md`, "Who signs which gate"): **project** (the central lead: FDP models and shared BDPs added or changed, with any impact list; the steward for any shared definition), **domain** (the domain owner: domain BDP, semantic, the parity approach), each **use case** (its UC models), and, with a lake, **hydration** (the hydration team: the product status, the register's blocking gaps and the change requests, ranked; one evidence row per source status). Then the decisions, each citing its DD; including the rules that were split, the audience column for row access (candidates found in the data; written with `run_state.py set --key governance.audience_column` once chosen) and who sees which audience values (the evidence: legacy audience copies and their filters, and which roles read them; these become the entitlement rows at gate 05), shared BDP choices and any framework change; at most 6 evidence rows, each saying why it matters; real risks only. A refuted assumption without a design response blocks approval. Ask one question per part in the same `ask_user_question` call; the gate is approved only when every part is.

**Next:** load `sections/03_build.md`.
