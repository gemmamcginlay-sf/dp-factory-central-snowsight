# Section 0: Draft the data product framework (framework mode)

**Purpose:** draft the estate's data product framework so every product follows one set of layers, conventions and shared models. The draft rests on two things: **what the estate means** (its entities, relationships, derivations and shared reference data, read from what runs on Snowflake) and **the business's own modelling principles**. Run once per estate, before the first product, and again when the estate or the principles change. **The AI proposes; every proposal cites its evidence and the principles it follows; the framework approver decides.**

**Invoked by:** `/dp-factory-central framework`. The run record is the estate file (`mode: framework`): `<PKG>/framework/estate.yaml`, written by `/dp-factory-central setup`.

**Inputs:**
- the estate file: the whole estate's consumer and landing schemas, history baseline, estate profile (`profile:`) and factory role;
- **the modelling principles** (`principles:` in the run record; template `assets/modelling_principles_template.yaml`): the business's own rules, each `must` or `should`. Without a principles file, say so at the start and draft from the evidence and the template defaults; the gate card then lists "no principles supplied" as an open risk;
- `assets/framework_template.yaml`: the starting structure and defaults;
- `references/modelling_methods.md`: dbt Labs layering, Kimball dimensional modelling, data mesh product boundaries, and how they map onto the layers;
- the estate profile, read with `sub-skills/aimv-estate/references/reading.md`.

All steps are read-only on the estate. Narrate each one: what you are trying to learn, the query, the result, and what it means for the framework. Never show row values of classified columns.

**Evidence comes from the estate only.** An existing framework file, earlier runs (`runs/`, including archives) and product run records are not evidence: never cite a product's gate, decision or override as a reason. If the framework file names products, owners or shared models, treat them as proposals to re-test against the estate; keep only what this run's queries support, and say on the card which earlier entries were dropped or kept and why. Use every closed business date the clock holds (from the first to the latest closed date), not only the latest; state the range at step 2.

## Steps

1. **Connection, principles and estate profile.**
   - `<PY> <SKILL>/scripts/validate_framework.py framework --live`. Show the connection banner, **FRAMEWORK MODE** (which framework file this run drafts, and whether it exists) and the principles count.
   - Read the principles and restate them as a short table (id, statement, strength, areas). These steer every later step.
   - No estate profile yet: run `/dp-factory-central setup` first.
   - `run_state.py init --runspec framework` (or show and resume, as in `SKILL.md`).
2. **Map the estate** (sizes and activity, briefly): the closed business dates (first, latest, count; recipe 8); schemas, objects, rows and growth (recipe 13); consumers and query counts per consumer schema (recipe 10); batch jobs, what they write and what they cost (recipes 6, 9). This sets the scale; it is not the framework.
3. **Understand what the estate means.** This is the core of the draft. **Read what runs first:** the generated Snowflake SQL of every view (the profile's `original_sql` generated text, recipe 2) and of every batch statement as executed (the statement log, or query history for the profile's `batch_identity` when the log is empty: recipe 3's query-history path). Teradata text and BTEQ scripts only for readable names where the generated SQL has translation aliases, and for objects with no generated text; mark anything taken from them as inferred. For each finding, record the evidence and whether it is **declared** (stated by the estate), **observed** (shown by queries, lineage or values) or **inferred** (the agent's reading of SQL; must be confirmed by a query or raised at the gate).
   - **Declared meaning** (recipe 16): comments, constraints, tags, Teradata primary indexes and `TITLE`/`FORMAT` clauses. If the estate declares little, say so in one line: everything after is observed or inferred.
   - **Entities and relationships** (recipe 17): the join graph from the generated SQL of every view and batch statement, from report queries, and from co-access. Name the entities (party/customer, account, product, legal entity, facility, rate, calendar ...) and the relationships between them. Draw it.
   - **The same entity across sources** (recipe 18): key overlap between candidate key columns in different source systems; key formats per source. This finds the conformed dimensions and the key harmonisation each shared BDP needs. Test the join the batch performs (read it from the generated SQL), not the one the column names suggest.
   - **How columns are derived** (recipe 19): column lineage from access history. Separate pass-throughs from derivations; find the **business elements** derived in more than one place (one definition, implemented several times today). At the opening position (no batch since the baseline) or when the batch stages through session tables, skip recipe 19 and read the batch statements (recipe 3) instead; say so in one line.
   - **Business rules and definitions:** read the generated SQL of the consumer views and batch steps (recipe 2, 3) for the definitions that recur across subject areas (scope filters, routing, flags, derived measures). Name each, where it is implemented today, and how many times.
   - **Reference data and code lists** (recipe 20): code columns with the same value set across tables and subject areas; case and padding variants.
   - **History in practice:** how each master entity keeps history today (SCD2 column pairs and open-end values, daily snapshots, overwrites), from the DDL and the batch statements (DELETE-then-INSERT, close-off UPDATEs).
   - **Personal data:** which entities hold classified columns (classification categories from section 2 runs, or `SYSTEM$CLASSIFY` on a sample of the base tables).
   - **Grain:** for each candidate fact (recipes 11, 17), the grain sentence, tested with `count(*)` against `count(distinct <keys>)`.
   - **Domains and ownership:** which roles and apps use which subject areas (recipe 10 by role and app); which feeds each subject area depends on.
4. **Draft the framework** from `assets/framework_template.yaml`, applying the principles to the understanding. If the framework file exists, **revise it**: show the changes as a diff, never overwrite silently.
   - **layers:** keep the required layers (FDP, BDP, SEMANTIC; UC where use cases are found; FACADE for testing) with the template's purposes and owners (`references/projects_and_change_control.md`): all in the one project; FDP and shared BDPs owned by the central team, domain BDPs and semantic views by the domain, UC models by their use case. Adjust allowed logic only where a principle requires it.
   - **central:** the one project's name, owner, stewards (`steward_roles`), database, project object and run folder. Ask the user for the owner and stewards if the evidence cannot say.
   - **contracts:** `enforced`, `access` and the freshness window (ask the user for the window; the template's is a placeholder).
   - **naming, history, keys, quality, governance:** each convention states the principle it follows (e.g. `P04`) and the evidence it rests on.
   - **bus_matrix:** business processes × conformed dimensions, each process with its product and grain.
   - **products:** one per domain found (each becomes a domain folder block in the one project), with owner (ask the user if the evidence cannot say), run name, status `planned`. The product name is the run name in upper case (`LIQUIDITY` for `runs/liquidity`), with no organisation prefix: the target database pattern adds that.
   - **shared_models:** each entity, code list or fact **more than one domain uses**, as a **shared BDP** (`layer: BDP`, in `models/bdp/shared/`) owned by `central.name`, with steward, grain, keys, the sources it conforms (`conforms:`), readers (the products that use it), status `planned`, and the key harmonisation it needs (recipe 18). No `contract:` key: the BDP model's enforced dbt contract is its interface. An entity only one domain uses is not a shared model: list it on the data model page as that domain's BDP.
   - **build_order:** the FDP models and shared BDPs first, then the products.
5. **Check the draft against the principles.** For every principle, record one line: **follows**, **departs** (a `should` principle, with the reason and evidence), or **conflict** (the evidence or an existing decision contradicts a `must` principle, or two principles pull different ways). A conflict is never resolved by the agent: put both options, with their consequences, to the gate.
6. **Write the outputs:**
   - the framework file named by `framework:` in the estate file;
   - **`<RUN>/analysis/data_model.md`** (`references/modelling_methods.md`, "The data model page"): the modelling style, FDP per source, the shared BDPs, each domain's BDP star and the use cases found, and a model table saying why each model is in its layer and who owns it. This is the page the user reads to see how the model was conceived; gate 02 of each product refines it;
   - **`<RUN>/analysis/source_to_target.md`**: (1) a mermaid flowchart of the estate **today** (landing feeds → batch marts → consumer views, named as in the estate; group the feeds and marts so it stays readable); (2) a mermaid flowchart of the **proposed** layers, with FDP, shared BDP and each domain as subgraphs (FDP per source, shared BDP, domain BDP, UC; facades apart, as test support), with proposed model names; (3) a table `Today (legacy) | Proposed (target) | Owner | What changes | Evidence`, one row per legacy object or group, saying in plain words what moves, merges, is defined once, is retired or becomes row access. It does not restate decisions;
   - `<RUN>/framework_rationale.md`: one row per convention, product and shared model, with the principle(s) it follows, the evidence query and its result, and whether the evidence is declared, observed or inferred; decisions are written out here as `D<n>: Today | Proposed | Why` and cited elsewhere;
   - `<RUN>/analysis/estate_model.md`: the entity-relationship diagram, conformed dimensions with key overlap, business elements derived more than once, shared code lists, history patterns, grain checks;
   - `<RUN>/analysis/principles_check.md`: the step 5 table.
7. **Check it:** `validate_framework.py framework` (structure, products, shared models, bus matrix, principles). Fix structure errors before the gate; they are not decisions.

**Outputs:** the framework file, `analysis/data_model.md`, `analysis/source_to_target.md`, `framework_rationale.md`, `estate_model.md`, `principles_check.md`, and `<RUN>/gates/00_framework.md`.

## 🛑 Gate 00: framework

Card format and word budget: `references/gate_protocol.md`. The card opens with what is being approved in two sentences and links `analysis/data_model.md` (the model) and `analysis/source_to_target.md` (where it comes from); then the decisions, each as today → proposed (owners and stewards the evidence could not decide, principle conflicts, inferences not yet confirmed, the freshness window); the other diagrams and tables go in `gates/details/00_framework.md`. Sign-off: the central lead for the layers, central block, FDP and shared BDPs (project part); each domain owner for their product's boundary (`references/projects_and_change_control.md`, "Who signs which gate").

Record the decision with `run_state.py approve --runspec framework --gate framework ...` once the user has answered, then `run_state.py done --runspec framework --section 00`.

**Next:** each product run (`/dp-factory-central <product>`) uses this framework. Its section 02 checks the product against it, re-tests its key findings with the batch's own joins, and refines `data_model.md`.
