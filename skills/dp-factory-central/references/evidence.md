# Evidence: the proof the pages show

Every number a gate card or the run report shows comes from an evidence table in `<factory.database>.RUN`
(`assets/sql/evidence_tables.sql`), filled by a `.sql` file in `<RUN>/evidence/` with native SQL. Nothing on a page is
typed. `render_gate.py` and `render_report.py` read the tables through the factory connection and keep
`<RUN>/evidence/snapshot.json`, so a page opened offline still shows the data with the query ids behind it.

**Rules**
- Each file `eNN_<what>.sql` sets `RUN_ID`, deletes this run's rows from its table, inserts with `insert ... select`, then
  records itself in `EVIDENCE_QUERIES` (`last_query_id(-1)`), and ends with a `select` summary the agent shows in chat.
- Measure, never restate: a row's value is a query result. A value that only exists in a file (the DQ rule count, the
  legacy batch cost from gate 01) names that file in `label`.
- A consumer role's result is measured **as that role** (`use role <role>; use secondary roles none`) and saved by the
  factory role with `result_scan(<query id>)` (session variables survive the role change).
- Re-measure after any rebuild, grant change or fix that could move a number, before the gate. The pages show the latest.
- `run_state.py approve` refuses a gate whose evidence is missing or failing (`GATE_EVIDENCE` in `run_state.py`).

| Table | Section (file) | One row per | What the query computes | Gate check |
|---|---|---|---|---|
| `ESTATE_INVENTORY` | 01–02 `e09` | legacy object, or problem | feeds, batch jobs, staging and mart tables, consumer views: what each does (read from the generated SQL), rows and columns from `information_schema`, statements from the statement log, what it feeds; then one `problem` row per finding with the decision that answers it | 02: rows exist |
| `LAKE_SOURCES`, `LAKE_GAPS` | 02 part D `e14` (written by `hydration_gaps.py evidence`) | lake source; gap | per source: landing and lake table, columns matched, rows on the same keys, history on each side, values equal, status; every gap with evidence, fix or rule, owner. Drawn as the Lake readiness tab | shown when the estate names a lake |
| `DESIGN_LINEAGE` | 02 `e13` | edge | every landing feed through FDP, shared BDP and domain BDP to the use-case BDP, semantic view, facades and reports, as gate 02 designs it; `added_at` marks edges added later (drawn dashed); each object is checked to exist after the build | 02: rows exist |
| `COLUMN_LINEAGE` | 02 `e10` | legacy column a report reads | the rule today and now **in plain words** (not the SQL), the layer it lives in, the target table and column (`target_found` from `information_schema`), the semantic view field, what changes, the decision | 02: rows exist; 03: every target found |
| `REPORT_TRACE` | 02 / 04 `e11` | one report: path step, query, result row | the path today (view → marts → jobs → feeds) beside the path on the product; the report's query and its rewrite; both result sets, row by row | 04: every result row equal |
| `PRINCIPLE_CHECK` | 03 `e12` | principle | each of the estate's modelling principles: met / partly / not met, how, what was measured, the item for a gap | 03: rows exist |
| `REPORT_MIGRATION` | 01 (list), 04 (results) `e05` | report | tool, owner, legacy view, new source, replay result from the dbt test run (query id), parameters confirmed, ready and why | 01, 04: rows exist |
| `DECISION_IMPACT` | 02 `e08` | value-changing decision × scope | on the legacy views: rows that change, their GBP, the before / after value of the measure reports use, the reports affected | 02: rows exist |
| `RUN_FACTS` | 03 to 06 `e07` | fact | objects per layer from `information_schema`, dbt nodes passed from the logs, parity counts, GBP legacy vs new, reports ready, open items, build seconds from SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY for the R3 dbt query ids (information_schema history keeps only the latest 10,000 queries; task history can come back empty) | 03: rows exist |
| `PARITY_BY_DATE` | 04 `e01` | legacy view × business date | legacy rows and GBP total vs the facade's, full outer join on view and date; `ledger_id` = the L-id that explains a difference, else `unexplained` | 04: rows exist, 0 `unexplained` |
| `RECON_FUNNEL` | 04 `e02` | layer, one business date | rows and balance at landing → FDP (+ rejects) → shared BDP → domain BDP (account currency, then GBP) → facade → legacy view, and why each step changes | 04: rows exist |
| `REPEAT_RUNS` | 04 `e03` | repeat run × incremental model | `assets/sql/repeat_runs_check.sql` after R1, R2, R3 (R4): rows, keys, measure, latest date, dbt query id and pass / warn / error; `matches_r1` | 04: rows exist, all match R1 |
| `ROLE_PROOF` | 05 `e04` | consumer role × object | rows and entities seen as the role, beside the legacy audience copy on the same date; shared BDPs the role can read | 05: rows exist, all match |
| `EXCEPTIONS` | any `e06` | departure | a step skipped, an approval out of order, a grant lost, a skill not loaded: impact, owner, status | shown at the top of every card while open |
| `CARRIED_ITEMS` | any `e06` | deferred item | an item a gate defers (a policy review, a breach report, an owner confirmation): raised at, due at, outcome | shown on the gates it was raised or is due at |

**What each card shows from them** (the proof block, under the headline):

| Gate | Proof block |
|---|---|
| 01 | the reports this product replaces, with tool, legacy view and owner |
| 02 | what each value-changing decision changes (rows, GBP, before / after, reports) |
| 03 | objects built per layer and the DQ rule count |
| 04 | the balance funnel; legacy vs new for every view and date; repeat runs; whether each report can move |
| 05 | what each consumer role sees against its legacy copy; report readiness |

Every card also gets: a date line (business date, the parity dates and why those), the open exceptions and the items
carried to or from it, a summary strip, and a glossary of the ids and terms it uses.

**The run report tells one story, each fact once:**

| Tab | Reader question it answers | Drawn from |
|---|---|---|
| Overview | What is this, can the legacy views be switched off, what is needed from me? | `RUN_FACTS`, `REPORT_MIGRATION` (ready and what stops it), before-production items (open `EXCEPTIONS` and `CARRIED_ITEMS`, controls first) |
| Today | What runs today and what is wrong with it? | the flow diagram (`analysis/source_to_target.md`), `ESTATE_INVENTORY` |
| 01 Scope | Which reports and views does this replace? | `REPORT_MIGRATION` (list), view ranking |
| Lake readiness | Can the hydrated lake replace the landing layer, source by source, and what must change? | `LAKE_SOURCES`, `LAKE_GAPS`, `analysis/hydration/register.md` |
| 02 From today to the design | How was each problem answered, what is the model, where does every column go? | `design_decisions.md` (open), the model diagrams with how to read them, `COLUMN_LINEAGE`, `REPORT_TRACE`, `DECISION_IMPACT` |
| 03 Build | What was built, against which principles, what changed after approval? | `RUN_FACTS` layers, `PRINCIPLE_CHECK`, the details file's changes and verification |
| 04 Parity | Does it match, is every difference explained, can each report move? | `RECON_FUNNEL`, `PARITY_BY_DATE`, the ledger (open), `REPORT_MIGRATION`, `REPEAT_RUNS` |
| 05 Serve & govern | Who sees what, and are earlier controls in place? | `ROLE_PROOF`, policy bodies, items carried to gate 05, semantic view, DMFs |
| 06 Handover | What must close, how do I run it, who decided? | open items, runbook, delivered objects, approvals, limits |

Audit detail (every check and its query file, every object, dbt runs, assumptions, legacy rules as SQL) is folded under
"Audit" on its tab. Money is £ with 2 decimals in tables and £m / £bn in tiles; times are UTC; statuses are words, not
enums. `render_gate.py` warns when a count typed on a card disagrees with `RUN_FACTS`.
