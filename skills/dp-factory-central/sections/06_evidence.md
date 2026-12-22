# Release handover (section 06): the evidence page

**Purpose:** one page an auditor, a data owner or the next team can read: what was built, how it was proven, who decided. It cites ids and links to the cards; it does not retell them. It is written after the release gate is approved and has no gate of its own.

## Steps

1. **Lineage** from `SNOWFLAKE.CORE.GET_LINEAGE('<landing table>', 'TABLE', 'DOWNSTREAM', 5)` for each landing table in scope, drawn at table level (one box per table or view, never a box for a schema or layer), with the layers as subgraphs: each landing table → its FDP model → central BDP → domain BDP → UC, semantic view, agent, exposures (facades drawn apart: they are for testing). The run report's end-to-end diagram (`RUN.ESTATE_LINEAGE` and `RUN.DESIGN_LINEAGE`) is the same picture; use it when it is complete. Leave out dbt test-audit tables.
2. **Who decided:** `select gate, decision, approver_user, note, decided_at, superseded_at from <factory db>.RUN.APPROVALS where run_id = '<run id>' order by decided_at`. Then `run_state.py verify --runspec <product>`: every approved gate whose evidence or card changed since approval is listed in EVIDENCE.md with the result ids that moved, and either explained (a planned re-measure) or the gate is reopened (`references/evidence.md`, "Approval and verification").
3. **Cost**, one method: compare one business date on the new product with one legacy business date (recipe 9). **Time:** `RUN_FACTS.build_seconds_new`, which `e07` summed from `information_schema.query_history_by_warehouse` for the R3 query ids right after R3 (section 04); task history is not used. If only full-history builds exist, write "not measured" and why. **Credits:** `sum(credits_attributed_compute)` from `SNOWFLAKE.ACCOUNT_USAGE.QUERY_ATTRIBUTION_HISTORY` for the R3 query ids (new) and the legacy batch's query ids for the same date (legacy); the factory's own cost from the same view by `query_tag like 'dpf:<run>:%'`. That view lags up to 8 hours and omits very short queries: state the cut-off, and write "not yet available" rather than an estimate when R3 is newer than the cut-off. Save the result and cite it.
4. **Refresh the evidence** (`references/evidence.md`): close or carry every `CARRIED_ITEMS` row, add any late `EXCEPTIONS`, then re-run `e07_run_facts.sql`. EVIDENCE.md cites the outcome from these tables; the report's first screen draws it.
5. **Skills used:** for each section, the skills loaded. A skill the section names but this run did not load goes in `skill_feedback.md` with the reason.
6. **Write `<RUN>/EVIDENCE.md`**, at most one page:
   - **Exceptions first:** the open `EXCEPTIONS` and `CARRIED_ITEMS`, each with owner and status, above everything else.
   - **Outcome:** one table, legacy vs new at the business date (rows, entities, GBP from `RECON_FUNNEL`, totals over the parity dates from `PARITY_BY_DATE`); reports ready to move from `REPORT_MIGRATION`; tests pass / warn / error per layer; consumer replays. Every legacy cell is filled or says why not.
   - **Lineage** (step 1).
   - **Handover, one page in two parts:** **project** (FDP models and shared BDPs added or changed in this run, their readers, ledger entries owned by the project, open requests from this domain); **domain** (the domain's folders `bdp/<domain>/`, `use_case/<domain>/`, `facade/<domain>/`, `semantic/<domain>/`, its owner, the use cases, the reports proven ready to move off AIM-V by their replays). Each part names who signed it at each gate. Update the project README (`<PKG>/<framework.central.run_dir>/dbt/README.md`, from `assets/dbt/project/README.md`): the "Domains in this project" table has a row for this domain (owner, BDP schema, data products, this product included).
   - **Lake readiness** (with a lake): the product status, each source's status, the blocking gaps (HG ids) and the change requests, linking `analysis/hydration/register.md`.
   - **Target model** (with one): conformance counts by status from `ldm_conformance`, and each departure with its conclusion id.
   - **Data quality:** DQ id → dbt test result → DMF expectation status (or "dbt only").
   - **Decisions:** DD ids and ledger L ids with one line each, plus the approvals table (step 2).
   - **Skills used** (step 5).
   - **Limits:** what was not demonstrated (parallel-run dates, out-of-scope views, unconfirmed items, breaking BDP changes whose readers were not all rebuilt).
   - **Links:** the gate cards, `design/design_decisions.md`, `design/parity_ledger.md`, `analysis/dq_rules.yaml`, `analysis/hydration/register.md` (with a lake), the project `README.md`.

**Outputs:** `<RUN>/EVIDENCE.md`, then `run_state.py done --runspec <product> --section 06` and `render_gate.py --runspec <product> --all`.
