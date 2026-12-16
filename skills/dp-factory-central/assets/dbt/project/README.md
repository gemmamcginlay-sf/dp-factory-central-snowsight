# <CENTRAL NAME> data products project

The estate's one dbt project, generated and extended by the Data Product Factory (dp-factory-central). Every product
run adds to it. It builds and passes its tests as handed over.

## What it holds

| Folder | Layer | What | Owner |
|---|---|---|---|
| `models/fdp/<source>/` | Foundational (FDP) | one model per source: types, trims, the source's own codes, latest delivery, rejects, history as it arrived | <central team> |
| `models/bdp/shared/` | Shared BDP | sources combined into one entity, keys across systems, conformed dimensions, shared facts, reference data, definitions every domain uses | <central team> |
| `models/bdp/<domain>/` | Domain BDP | the domain's facts and dimensions with its rules; what its reports read, with row access | <domain team> |
| `models/use_case/<domain>/<use case>/` | Use case (UC) | one report's or use case's shape | <use-case owner> |
| `models/facade/<domain>/` | Facade (for testing) | the legacy shape rebuilt from BDP for the parity tests; no BI is built on it; removed with its legacy view | <migration team> |
| `semantic/<domain>/` | Semantic | semantic views over BDP | <domain team> |

## Domains in this project

| Domain | Owner | BDP schema | Data products |
|---|---|---|---|
| SHARED | <central team> | <loc.bdp@SHARED> | shared BDPs |
| <DOMAIN> | <domain team> | <loc.bdp@DOMAIN> | <PRODUCT> |

## Rules

- FDP reads the landing (or the lake, source by source); nothing else reads landing.
- BDPs read FDP and shared BDPs with `ref()`. Reports, use cases and semantic views read BDP only, never FDP.
- A source or feed problem is fixed in its FDP model, never in a BDP.
- A definition a second domain needs moves from `bdp/<domain>/` to `bdp/shared/` (owner: <central team>).
- One report's logic that a second use case needs moves from `use_case/` to the domain's BDP.

## Change control

Folder ownership decides who approves a change (`CODEOWNERS` in the repository):

| Folder | Changed by | Approved by | Must pass |
|---|---|---|---|
| `fdp/` | central team | central lead | parsing, accepted values, duplicates per delivery, SCD2 integrity |
| `bdp/shared/` | central team | central lead and steward; every reading domain notified | key uniqueness, relationships, reconciliation to FDP, contract |
| `bdp/<domain>/` | domain team | domain data owner | grain, unit tests per rule, contract |
| `use_case/` | use-case team | use-case owner | grain, report expectations |
| `facade/` | migration team | domain data owner | legacy parity |

A change to a BDP column others read (removed, renamed, type, grain or meaning) is shown at the gate with its impact
list: the models that `ref()` it, the roles that read it (query history) and the objects downstream (lineage). It is
released in one dbt release; every reader in the list is built and tested in the same release.

## Running

One build per business date: `execute dbt project <framework.central.project_object> args = '...'`. A domain can be
built on its own with `--select bdp.<domain>+ use_case.<domain>+`. Warehouse `<target.warehouse>`.

A `--full-refresh` of a BDP table recreates it and drops its row access policy. Re-bind it straight after:
`alter table <bdp location>.<table> add row access policy <policy> on (<audience column>)`.

## Evidence

Gate cards, decisions and the parity ledger for each run: `runs/<product>/gates/`, `runs/<product>/design/design_decisions.md`,
`runs/<product>/design/parity_ledger.md`.
