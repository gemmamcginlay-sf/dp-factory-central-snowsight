# Modelling methods for the data product framework

Used by framework mode (`sections/00_framework_draft.md`) to draft the framework, and by section 02 to fit each product into it. **The business's own modelling principles** (`principles:` in the estate file, template `assets/modelling_principles_template.yaml`) come first: where a principle and a method default disagree, the principle wins, and the gate card says so. Three methods, each answering a different question:

| Method | Question it answers | Where it lands |
|---|---|---|
| dbt Labs layering and model planning | How is each model planned, and which layer holds which logic? | layer purposes; `dbt-snowflake-authoring` → `references/modelling.md` (plan backwards from the output, extend or create) |
| Kimball dimensional modelling | Which business processes and shared dimensions does the estate have, and at what grain? | the bus matrix, the fact grain, the shared conformed dimensions, the history convention |
| Data mesh | Where are the product boundaries, who owns each product, and how do products use each other? | `products` (one domain folder each in the one project), owners, `shared_models` (shared BDPs) owned by the central team, build order |

## How they fit the layers

Place each model by what it **does** and who must own it. Layers, owners, folders and change control: `references/projects_and_change_control.md`.

| Layer | Question | Holds | Method | Owner |
|---|---|---|---|---|
| Foundational (FDP) | What did the feed say? | one model per feed: casts, trims, units, sign conventions within the source, dedupe, rejects, history close-off. Single-source reference data stays here, typed | dbt Labs (staging) | central |
| Shared business (shared BDP, `models/bdp/shared/`) | What is true whoever asks? | several sources made into one entity (e.g. CBA, GTX and LMS accounts unioned into one account table), keys harmonised across systems, **shared** facts and conformed dimensions, reference data and code lists, regulated definitions signed off by a steward. Read by domain BDPs with `ref()`; enforced contract | dbt Labs (intermediate, marts); Kimball conformed dimensions; data mesh shared interface | central |
| Domain business (domain BDP, `models/bdp/<domain>/`) | What does it mean to this domain? | the domain's facts and dimensions: domain definitions (CASE logic, flags, scope, routing, derived measures), domain-only entities, point-in-time joins to shared BDPs. What the domain's consumers read: enforced contract, `access: public`, row access | Kimball facts and dimensions; dbt Labs "define once" | domain |
| Use case (UC, optional) | What does this one report or use case need? | filters, thresholds, aggregations and layout for one consumer, from BDP | dbt Labs marts | domain |
| Facade (for testing) | Does the new product give the legacy answers? | the legacy shape rebuilt from BDP: legacy names, keys, retention, a defect kept for comparison. Used by the parity tests; soft rule: not a base for BI | migration only | domain |
| Semantic | What can be asked in plain language? | semantic view: dimensions and metrics over BDP | Kimball dimensions and measures | domain |

**Sharing decides between shared and domain BDP.** An entity or rule more than one domain uses is a shared BDP, owned by the central team. One domain's entity stays in that domain's BDP, even when it is master data (e.g. a netting structure used only by liquidity), until a second domain needs it: then it is promoted to a shared BDP. A use-case model is promoted to the domain BDP when a second use case copies it.

**Modelling style.** BDP is a star: facts at a declared grain with keys to dimensions (the domain BDP's own, or shared BDPs). Consumers that want one wide row get it from a use-case BDP or the semantic view, never by folding dimension attributes into the fact. Reports read BDP, UC or the semantic view, never FDP. State the style on the data model page.

## The data model page (`<RUN>/analysis/data_model.md`)

Written at gate 00 (proposed) and rewritten at gate 02 (refined from the data). The user reads it to see where every model comes from. Plain words, no ids without their meaning.

1. **Style, layers and folders, in five lines:** FDP per feed; shared BDPs for what more than one domain reads; star in the domain BDP; use-case BDPs for single use cases; facades for testing. All in the one project.
2. **The model:** a mermaid `erDiagram` of the BDP facts and dimensions and the shared BDPs they join, with their keys; and a flowchart (sources → FDP → shared BDP → domain BDP → UC, semantic; facades drawn apart, as test support), with the owners' folders as subgraphs.
3. **Model table:** `Model | Layer | Folder | Owner | Fact or dimension | Grain | Why this layer | Comes from (legacy)`. "Why this layer" says what the model does that puts it there ("unions three account sources" → shared BDP; "derives record type and limit" → BDP; "used only by report LQ05" → UC).
4. **What changed since the last page** (gate 02 only): `Framework said | Data showed | So the model is`, one row per model added, removed, split, merged, moved between layers or re-grained, each citing its evidence in words ("4 overlapping history versions in the CBA account history").
5. **How it was planned** (gate 02 only): for each BDP model, the mock from `dbt-snowflake-authoring` → `references/modelling.md` step 1 (grain sentence, key, two sample rows with made-up values, materialisation), and the gaps it exposed.

## Drafting from evidence: what to look for

Every proposal cites a query result. Aggregates only.

### Business processes and grain (Kimball)
- **Business processes** are the batch jobs and consumer view families that record an event or a state: balances per account per day, transactions, rate fixings, loan drawdowns. Group consumer views by the facts they expose (recipe 11 measures; the batch jobs that write them, recipe 6).
- **Grain:** state it as a sentence ("one row per account per business date"). Confirm it with `count(*)` against `count(distinct <keys>)` on the legacy table behind each view.
- **Fact type:** periodic snapshot (balances, positions), transaction (postings), or accumulating snapshot (a loan through its stages). Balances are semi-additive over date.

### Conformed dimensions (Kimball, owned per data mesh)
- A **candidate conformed dimension** is a reference or master entity that **more than one** business process or subject area uses: the same landing table upstream of several consumer schemas (recipes 6 and 14), or the same key column joined in several report query patterns (recipe 11).
- One entity used by one subject area only stays inside that product; it is not shared.
- For each conformed dimension, propose: name, grain, business key, surrogate key, history type, the **steward** (normally from the subject area whose feeds master the entity, or whose consumers read it most, recipe 10), and the sources it brings together (recipe 18). It is a shared BDP in `models/bdp/shared/`, owned by the central team.

### History convention (Kimball SCD types)
| Evidence in the estate | Convention |
|---|---|
| start/end date column pairs and a current flag in landing or mart tables | SCD type 2 (`valid_from`, `valid_to`, `is_current`); record the open-end value actually used |
| full daily reloads with a business date column | daily snapshot (periodic snapshot fact or snapshot dimension) |
| in-place updates, no history columns | SCD type 1 |

Count each pattern across the estate. The framework takes the dominant one as the default, and records the exceptions.

### Naming
Count column suffixes and prefixes across consumer views (`_DT`, `_DATE`, `_ID`, `_CD`, `IS_`, `_FLAG`). Propose a target convention (default snake_case, `_sk`, `_date`, `is_`), and map the legacy patterns to it, so the facades and the mapping know what each legacy column became.

### Keys
Test the candidate business keys on landing tables for uniqueness and nulls. Where the same entity has different keys per source system, a shared BDP harmonises them: propose the rule, and what happens to an unmapped key (`keys.unmapped_policy`). **Test the join the batch actually performs** (read it from the generated SQL first), not the join the column names suggest: a key-coverage finding built on an assumed join is wrong evidence.

### Product boundaries (data mesh)
- A **product** is a domain with its own consumers and owner: usually one consumer schema family (e.g. a product schema and its BI and audience copies). Each product is one domain folder set (`models/bdp/<domain>/`, `use_case/<domain>/`, `facade/<domain>/`, `semantic/<domain>/`) in the one project.
- Each product has: name, domain, owner, run record, status (`planned`, `built`).
- A domain BDP reads FDP and shared BDPs with `ref()`. It does not read another domain's BDP; where two domains need the same logic, promote it to a shared BDP. Reports and apps never read FDP.
- **Build order:** dbt builds in `ref` order: the FDP and shared BDP models a product needs are built before (or in the same release as) the product.

## Shared BDPs in the one project

A domain BDP reads a shared BDP with `ref()`, in the same project:

```sql
select f.account_id, a.trading_entity
from {{ ref('fct_liquidity_balance_base') }} f
join {{ ref('dim_account') }} a on a.account_sk = f.account_sk   -- shared BDP, owned by the central team
```

Join on its key, with a `relationships` test from the domain model to it. Shared BDP names carry no version. A breaking change is shown at the gate with its impact list and released in one dbt release that builds and tests every reader (`references/projects_and_change_control.md`, "Changing a BDP column others read").
