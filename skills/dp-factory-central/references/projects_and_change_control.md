# Projects, ownership and change control

Used by sections 00, 02, 03, 04 and 06. The estate is built as **one dbt project**. Every product run adds its models to that project; ownership is by folder.

## Layers, owners and folders

| Layer | Purpose | Holds | Never holds | Owner | Folder |
|---|---|---|---|---|---|
| **FDP** foundational | One clean, typed, historised copy of each source, one-to-one | casts, trims and case, a source's own code decodes, dedupe, latest delivery, rejects, SCD2 as delivered | joins across sources, business definitions | central team | `models/fdp/<source>/` |
| **Shared BDP** | One version of each entity and fact more than one domain reads | unions of sources, keys across systems, conformed dimensions, reference data and code lists, shared facts (sign, currency), regulated definitions signed off by a steward | rules for one domain, report shaping | central team, with stewards | `models/bdp/shared/` |
| **Domain BDP** | The business view of one domain, with its rules built in | domain definitions and derivations, domain-only entities (until a second domain needs them), domain metrics, the audience column for row access | source cleansing, one report's filters | domain owner | `models/bdp/<domain>/` |
| **UC** use-case BDP (optional) | Data shaped for one use case or a small set of reports | filters, thresholds, aggregations, layout, timing for one consumer | a definition another use case needs (promote it) | use-case owner | `models/use_case/<domain>/<use case>/` |
| **FACADE** (for testing) | The legacy shape rebuilt from BDP, so parity tests compare like with like | legacy names, keys, retention, a legacy defect kept for comparison | new logic. Soft rule: not a base for BI (flagged if a report reads it) | migration team, removed with the legacy view | `models/facade/<domain>/` |
| **SEMANTIC** | Semantic view and agent | dimensions and metrics over BDP | anything not in BDP | domain owner | `semantic/<domain>/` |

Every model reads with `ref()`. FDP reads the dbt sources (`landing`, or the lake per source). A shared BDP reads FDP and other shared BDPs. A domain BDP reads FDP, shared BDPs and its own domain's BDPs. UC reads BDP. FACADE and SEMANTIC read BDP or UC. Every BDP model has an enforced dbt contract (`contract: {enforced: true}`, every column's `data_type`), because it is what readers query.

**Reports and apps read** a BDP (shared or domain), a use-case BDP or a semantic view; never FDP. Existing reports stay on AIM-V, unchanged, until their owners move them to a BDP, a use-case BDP or the semantic view; facades are for testing and new BI does not read them. A legacy view whose output is still needed becomes a BDP (modern names, contract, corrections applied) and does not copy the legacy shape.

**Promotion is one way**, each time a second consumer needs the logic: UC → domain BDP when a second use case copies it; domain BDP → shared BDP when a second domain needs it. A promotion moves the model to the new folder, changes its owner and goes through the change process below.

## The project

- One per estate. Folder `<PKG>/<framework.central.run_dir>/dbt/` (default `runs/central/dbt/`), deployed as `framework.central.project_object`. A scoped or sandbox run may override the project object and folder in its run record (`target.central_project_object`, `target.central_run_dir`), so the real project is untouched.
- Template `assets/dbt/project/`. Created by the first product run; **every later run extends it** (new FDP, shared BDP, domain BDP, UC, facade and semantic files). Never recreate it: show additions as a diff on the design and proof gates.
- Schemas come from the run's locations (`references/prerequisites.md`): FDP and the audit schema are central; BDP, UC, FACADE and SEMANTIC are per domain (`{DOMAIN}`); shared BDPs go in the `bdp` location of domain `SHARED` (or `locations.bdp_shared`).
- Sources: `landing` (read by FDP only), the lake (FDP only), `legacy` (the consumer views, parity only).
- The template's `README.md` says how to add a domain, a use case or a promotion.

## Ownership

Ownership is by folder, recorded as a CODEOWNERS-style file in the project.

| Folder | Owner | Also signs |
|---|---|---|
| `models/fdp/` | central lead | — |
| `models/bdp/shared/` | central lead | the steward for a shared or regulated definition; reading domains are notified of every change |
| `models/bdp/<domain>/`, `semantic/<domain>/` | domain owner | — |
| `models/use_case/<domain>/<use case>/` | use-case owner | — |
| `models/facade/<domain>/` | migration team | domain owner |

## Changing a BDP column others read

- **Non-breaking** (new column, new rows, tighter quality): released in the next dbt release, with notice to its readers.
- **Breaking** (removed or renamed column, changed type, grain or meaning):
  1. **Impact list:** every model downstream in the dbt `ref` graph (`dbt ls --select <model>+`), every user and role that read it since the baseline (access history), every object downstream outside the project (`GET_LINEAGE`). Save it as `<RUN>/design/bdp_impact_<name>.md`.
  2. Show the change and the impact list at the gate. The owner of each model and report on the list signs off.
  3. **One release:** the change and every fix to its readers inside the project go in the same dbt release; every reader is built and tested in that release. dbt model versions are not used.
  4. Readers outside the project (reports, apps on the list) are told the release date and the changed columns.
- The control is the impact list: a reader missing from it breaks at release. Before the release, check access history covers at least one full reporting cycle (month end); if it does not, say so on the gate card.

## Change control by layer

| Layer | Changed by | Approved by | Released | Tests that must pass | Impact check |
|---|---|---|---|---|---|
| FDP | central engineers | central lead | project release | parsing, accepted values, dedupe, SCD2 integrity, unit tests | BDP models built on it (`ref` graph) |
| Shared BDP | central engineers | central lead; the steward for a shared definition; every reader's owner for a breaking change | project release | keys, relationships, reconciliation to FDP, contract, freshness | `ref` graph + access history + lineage |
| Domain BDP | domain team | domain owner; every reader's owner for a breaking change | project release, as often as needed | grain, unit tests per rule, business expectations, contract | UC models, semantic view, reports (exposures), access history |
| UC | use-case team | use-case owner | pull request, next project release | grain, report expectations | its report |
| FACADE | migration team | domain owner | changes only with a parity finding | legacy parity, consumer replays | testing; any BI reader found in access history is flagged at the release gate. Removed when the legacy view is retired (no reads through AIM-V in a full reporting cycle) |
| SEMANTIC | domain team | domain owner | project release | answers match direct queries per role | agents, analysts |

Requests between owners:
- **Domain → central team:** a new column or entity, a source fix, a promotion to shared BDP. Raised with evidence (rows affected, reports held up). A source or feed issue is fixed in FDP, never patched in a domain BDP.
- **Central team → domains:** notice of every shared BDP change; the impact list and release date for a breaking one.

## Running

1. The batch clock closes a business date.
2. The project builds and tests FDP, then shared BDPs, then domain BDPs, UC, facades and semantic views, in `ref` order (`dbt build`).
3. A domain can be built on its own with a selector (`dbt build --select models/bdp/<domain>+`) once its FDP and shared BDP parents pass for that date.
4. A failure stops only the models downstream of it; other domains build.
5. Reprocessing: the central team restates history in FDP and shared BDPs; their change dates (`valid_from_date`, `updated_at` or the business date) tell each domain which business dates to rebuild.

The project runs as one dbt Project on Snowflake object. Cost per domain shows by warehouse or query tag per selector. Snowflake records column lineage across the project.

## Who signs which gate

| Gate | Project part | Domain part | Use-case part |
|---|---|---|---|
| conventions (estate) | central lead: layers, project block, shared BDPs | each domain owner: their product's boundary | — |
| design (stage 1; includes the scope) | central lead (+ steward for shared definitions): FDP and shared BDP added or changed, with impact lists | domain owner: domain BDP, semantic, the parity approach | each use-case owner: their UC models |
| proof (stage 2: build and parity) | central lead: the FDP and `bdp/shared/` diff, ledger entries owned by central | domain owner: the `bdp/<domain>/`, facade and semantic diff, the rest of the ledger | — |
| release (stage 3) | — | domain owner: governance, semantic view, agent, role proof | — |

With a lake in the estate file, the design gate has a **hydration part**, signed by the hydration team's lead: the product's readiness status, the blocking gaps and the change requests (`references/hydration_gap_analysis.md`). Switching an FDP model's source from the landing layer to the lake is a central change, signed in the project part of the design and proof gates.

Record one approval per gate. Its note names each part and who answered it (`--note "project: <answer>; domain: <answer>; uc: <answer>; hydration: <answer>"`). A gate is approved only when every part on it is approved.
