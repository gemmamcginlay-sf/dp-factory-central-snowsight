# Evidence: the proof the pages show

Every number a gate card or the run report shows comes from an evidence table in `<factory.database>.RUN`
(`assets/sql/evidence_tables.sql`), filled by a `.sql` file in `<RUN>/evidence/` with native SQL. Nothing on a page is
typed. `render_gate.py` and `render_report.py` read the tables through the factory connection and keep
`<RUN>/evidence/snapshot.json`, so a page opened offline still shows the data with the query ids behind it.

**Saving a result.** Detailed analysis results are kept the same way: every analysis query (sections 01 and 02: lineage, usage, the view and batch SQL read, each business rule, each assumption test, the quality baseline, the scope ranking) is followed in its file by one statement that saves every result row, as a `VARIANT`, with the query id:

```sql
insert into <loc.run>.ANALYSIS_RESULTS (run_id, result_id, section, purpose, sql_file, seq, row_data, query_id)
select $RUN_ID, '<result id>', '<section>', '<what it shows>', '<file>', row_number() over (order by 1),
       object_construct_keep_null(*), last_query_id(-1)
from table(result_scan(last_query_id(-1)));
```

`result_id` names the result (`lineage`, `usage`, `view_sql_<view>`, `rule_<n>`, `assumption_A-03`, `dq_baseline`, `scope_ranking`, ...); re-running a file first deletes that run's rows for its `result_id`. Read a result back with `select row_data:<COLUMN> ... from <loc.run>.ANALYSIS_RESULTS where run_id = $RUN_ID and result_id = '<id>' order by seq`. The design gate refuses approval while sections 01 and 02 have saved no result. No result is kept in a local file: `findings.md`, `dq_rules.yaml` and the design cite the `result_id` behind each number.

**This file is the one home of two rules:** every query result is saved to a table in `<factory>.RUN` (`ANALYSIS_RESULTS`, `LAKE_RESULTS`, `BUILD_OBJECTS`, `ESTATE_LINEAGE`, `DESIGN_LINEAGE`, `DBT_RESULTS`, `LEGACY_BASELINE` and the proof tables below), and no number on a page is typed ("Result references"). Other files link here in one line.

**Cap before saving.** Aggregate a large result before it is saved (per view, per date, per column), and save at most 5,000 rows per `result_id`; a result that would be larger is grouped further or kept as a count. Estate rows are never saved raw, except the scoped legacy views in `LEGACY_BASELINE`.

**Every SQL file starts with the same head:**

```sql
alter session set statement_timeout_in_seconds = <600, or 3600 for builds, parity and the lake>;
alter session set query_tag = 'dpf:<run>:<section>:<file>';
```

The tag makes the factory's own cost measurable (`select sum(credits_attributed_compute) from snowflake.account_usage.query_attribution_history where query_tag like 'dpf:<run>:%'`) and lets `e07` find its queries. A statement that hits the timeout is a finding: narrow it (fewer dates, the extracts, a sample), never raise the timeout silently. Parity, the lake comparison and dbt builds may run on `target.factory_heavy_warehouse` when the estate file names one (optional; the default is the factory warehouse).

**dbt results** are saved by the `dpf_save_results` on-run-end macro (vars `dpf_run_id` and `dpf_results_table`) to `<loc.run>.DBT_RESULTS`: one row per node per invocation, with status, failures, the dbt query id and the invocation's query id. Pass / warn / error counts on cards, in `REPEAT_RUNS` and in `RUN_FACTS` are counted from it, never read from `run_results.json` or the dbt log.

**Result references: no number is typed.** A number on a gate card, a details file or a results file
(`assumptions.md`, `rules.md`, `dq_baseline.md`, `findings.md`, `view_ranking.md`, `parity_ledger.md`) is written as a
reference to the saved result it comes from, never typed. The renderers fill each one from Snowflake and mark it with
its query id; a reference to a result that is not saved shows a warning on the page.

| Write | Reads |
|---|---|
| `{{R:<result_id>.<COLUMN>}}` | `RUN.ANALYSIS_RESULTS`: that column of the result's first row |
| `{{R:<result_id>.<COLUMN>#<n>}}` | the n-th row |
| `{{R:<result_id>.<COLUMN>\|<KEY>=<value>}}` | the row whose KEY column is value, for a result with one row per item (e.g. `{{R:assumptions.V\|A=A1 balance key+date dups}}`) |
| `{{R:<result_id>#rows}}` | how many rows the result has |
| `{{R:<result_id>}}` | the whole result as a table (first 20 rows) |
| `{{L:<source>/<kind>.<COLUMN>...}}` | the same on `RUN.LAKE_RESULTS` (the gap analysis), the full scope before the sample |

So a query answering several questions returns one row per question with a name column, and each table row on the page
reads its numbers from it. `render_gate.py` warns about every typed number in tables and in prose (ids, dates, file
names and SQL in code spans are not numbers), and `run_state.py approve` refuses a gate while its card, details file or
results files have typed numbers, or reference a result that is not saved. Words, ids and decisions are typed as before.
On the page each filled number carries a ⓠ link to its entry on the report's Results tab (`#res-<result_id>`), which
shows the query file, the query id and the first rows.

## Conclusions

A number is a result; a decision, assumption or rule is a **conclusion** drawn from results. Each one is a row in
`<loc.run>.CONCLUSIONS` (template `assets/sql/conclusions.sql`), so a card's claim traces to the results it rests on.

| Column | Holds |
|---|---|
| `run_id`, `conclusion_id` | the run, and the id used on the pages: `DD-nn`, `A1b`, `DQ-nn`, `HG-nn`, `L-nn`, `AIBI-<question>-<role>`, `ROLE-<role>`, `READY-<report>`, `D-n` |
| `kind` | `decision`, `assumption`, `dq_rule`, `gap`, `parity`, `ai_vs_bi`, `readiness`, `convention` |
| `statement` | the conclusion in one plain sentence |
| `status` | e.g. CONFIRMED / REFUTED / PARTIAL, APPROVED, EXPLAINED, MATCH, READY |
| `rests_on` | array of `{kind: R\|L, id: <result_id or source/kind>, column}`: the saved results it is drawn from |
| `rule_sql` | the SQL condition over those results that makes `status` true, when it can be computed (e.g. `OBSERVED = EXPECTED`) |
| `decided_by` | `sql` (rule_sql decides), `agent` (judgement), `human` (a gate answer) |
| `reasoning` | for `agent`: the inputs read and why they lead to the status. Required for rule reading, rule placement, classification, a parity difference's explanation and column matching |
| `gate`, `recorded_at`, `superseded_at` | the gate it is approved at; when it was recorded; when a later row replaced it |

**How to record.** The SQL file that produces the results inserts the conclusion right after the save statement, with
`rests_on` naming those results. Where a status can be computed, compute it in the query and reference it: an
assumption query returns `EXPECTED`, `OBSERVED` and `STATUS` per assumption, and the conclusion's `rule_sql` is that
comparison, `decided_by: sql`. A typed status where SQL could decide it is refused like a typed number.

**How to supersede.** A changed conclusion (a threshold moved at a gate, a ledger entry re-explained, a reopened
decision) is a new row with the same `conclusion_id`; the old row gets `superseded_at`. Never update `statement` or
`status` in place. The superseding row's `reasoning` names the gate decision id that changed it.

**What approval checks.** `run_state.py approve` refuses a gate whose card, details file or results files name a
`DD-`, `A`, `DQ-`, `HG-` or `L-` id that has no current `CONCLUSIONS` row, or whose row rests on a result that is not
saved. The report's Conclusions card lists every current row with links to the results in `rests_on`.

## Approval and verification

`run_state.py approve` writes one `RUN.APPROVALS` row with:

- `evidence_hash`: a hash of every result and conclusion the gate's pages reference, as saved at approval;
- `card_hash`: a hash of the card and details file text;
- `result_query_ids`: the query ids behind those results.

`run_state.py verify --runspec <runspec>` recomputes both hashes for every approved gate and lists each gate whose
evidence or card changed since approval, with the result ids that moved. **Drift handling:** a re-measure that gives the
same values changes no hash. A changed value is either expected (a later section re-measured after a rebuild: say so on
the next card) or it changes what was approved: then reopen the gate (`run_state.py reopen`), which supersedes every
approval recorded after it, and take the gate again. Run `verify` before the handover page (06) and before rendering the final
report; the report shows its result.

**Rules**
- Each file `eNN_<what>.sql` sets `RUN_ID`, deletes this run's rows from its table, inserts with `insert ... select`, then
  records itself in `EVIDENCE_QUERIES` (`last_query_id(-1)`), and ends with a `select` summary the agent shows in chat.
- Measure, never restate: a row's value is a query result. A count of a decision file (the DQ rules in `dq_rules.yaml`)
  is counted by the evidence query and names the file in `label`; the legacy batch cost is the saved section 01 result.
- A consumer role's result is measured **as that role** (`use role <role>; use secondary roles none`) and saved by the
  factory role with `result_scan(<query id>)` (session variables survive the role change).
- Re-measure after any rebuild, grant change or fix that could move a number, before the gate. The pages show the latest.
- `run_state.py approve` refuses a gate whose evidence is missing or failing (`GATE_EVIDENCE` in `run_state.py`).

`eNN` numbers are ids, not run order.

| Table | Section (file) | One row per | What the query computes | Gate check |
|---|---|---|---|---|
| `ESTATE_INVENTORY` | 01–02 `e09` | legacy object, or problem | feeds, batch jobs, staging and mart tables, consumer views: what each does (read from the generated SQL), rows and columns from `information_schema`, statements from the statement log, what it feeds; then one `problem` row per finding with the decision that answers it | 02: rows exist |
| `ANALYSIS_RESULTS` | 01 to 05 (every analysis query file, AI vs BI `ai_vs_bi_<id>_<role>_<bi\|ai\|adv>`) | result row of one query | the result itself, as `row_data`, with `result_id`, file and query id | 01, 02: rows exist for the section |
| `CONCLUSIONS` | 00 to 05, with the query that supports each | conclusion version | id, kind, statement, status, `rests_on`, `rule_sql`, `decided_by`, `reasoning` ("Conclusions") | every D / DD / A / DQ / HG / L id named on the gate's pages has a current row |
| `DBT_RESULTS` | 03, 04 (`dpf_save_results` on-run-end) | dbt node × invocation | status, failures, node query id, invocation query id | read by `e03`, `e07` |
| `LEGACY_BASELINE` | 02 `e11`, 04 (recipe 15) | scoped legacy view × parity date × row | the view's rows for that date as `row_data`, query id; every legacy comparison reads it | read by `e01`, `e02`, `e11` |
| `AH_EXTRACT`, `QH_EXTRACT` | 01 (recipe 0) | query × object; query | access and query history since the baseline, once per run | read by every history recipe and `e15` |
| `APPROVALS` | each gate (`run_state.py approve`) | gate decision | decision, approver, note, `evidence_hash`, `card_hash`, `result_query_ids`, superseded by a reopen | checked by `run_state.py verify` |
| `LAKE_RESULTS` | 02 part D (every `q_*.sql` from `hydration_gaps.py`) | result row of one gap query | match, rows, history, versions and values results per source, with file and query id | read by `e14` |
| `BUILD_OBJECTS` | 03 (`build/o01_objects.sql`) | object built | location, database, schema, name, type, rows, MB, columns, comment, measured in the target | 03: rows exist |
| `LAKE_SOURCES`, `LAKE_GAPS` | 02 part D `e14` (written by `hydration_gaps.py evidence`, computed in SQL from `LAKE_RESULTS`) | lake source; gap | per source: landing and lake table, columns matched, rows on the same keys, history on each side, values equal, status; every gap with evidence, fix or rule, owner. Drawn as the Lake readiness tab | shown when the estate names a lake |
| `ESTATE_LINEAGE` | 01-02 `e15` (`assets/sql/estate_lineage.sql`) | edge | today's estate at table level: each landing feed, batch job (what its statements read and wrote, from access history), staging table, mart, consumer view (`GET_LINEAGE`) and the report that reads it | 02: rows exist |
| `DESIGN_LINEAGE` | 02 `e13` | edge | every landing feed through FDP, shared BDP and domain BDP to the use-case BDP, semantic view, facades and reports, as the design gate designs it; `added_at` marks edges added later (drawn dashed); each object is checked to exist after the build | 02: rows exist |
| `COLUMN_LINEAGE` | 02 `e10` | legacy column a report reads | the rule today and now **in plain words** (not the SQL), the layer it lives in, the target table and column (`target_found` from `information_schema`), the semantic view field, what changes, the decision | 02: rows exist; 03: every target found |
| `REPORT_TRACE` | 02 (legacy side) / 04 (rewrite) `e11` | one report: path step, query, result row | the path today (view → marts → jobs → feeds) beside the path on the product; the report's query on `LEGACY_BASELINE` and, at the proof gate, its rewrite; both result sets, row by row | 02: legacy side rows exist; 04: every result row equal |
| `PRINCIPLE_CHECK` | 03 `e12` | principle | each of the estate's modelling principles: met / partly / not met, how, what was measured, the item for a gap | 03: rows exist |
| `REPORT_MIGRATION` | 01 (list), 04 (results) `e05` | report | tool, owner, legacy view, new source, replay result from the dbt test run (query id), parameters confirmed, ready and why | 01, 04: rows exist |
| `DECISION_IMPACT` | 02 `e08` | value-changing decision × scope | on the legacy views: rows that change, their GBP, the before / after value of the measure reports use, the reports affected | 02: rows exist |
| `RUN_FACTS` | 03 to 06 `e07` | fact | objects per layer counted from `BUILD_OBJECTS`, dbt nodes passed from `DBT_RESULTS`, parity counts, GBP legacy vs new, reports ready, open items, build seconds summed from `information_schema.query_history_by_warehouse` for the R3 query ids in `DBT_RESULTS`, run right after R3 (it keeps 7 days and the latest 10,000 queries, so run `e07` before either runs out) | 03: rows exist |
| `PARITY_BY_DATE` | 04 `e01` | legacy view × business date | legacy rows and GBP total from `LEGACY_BASELINE` vs the facade's, full outer join on view and date; `ledger_id` = the L-id that explains a difference, else `unexplained` | 04: rows exist, 0 `unexplained` |
| `RECON_FUNNEL` | 04 `e02` | layer, one business date | rows and balance at landing → FDP (+ rejects) → shared BDP → domain BDP (account currency, then GBP) → facade → legacy view (from `LEGACY_BASELINE`), and why each step changes | 04: rows exist |
| `REPEAT_RUNS` | 04 `e03` | repeat run × incremental model | `assets/sql/repeat_runs_check.sql` after R1, R2, R3 (R4): rows, keys, measure, latest date, dbt query id and pass / warn / error from `DBT_RESULTS`; `matches_r1` | 04: rows exist, all match R1 |
| `ROLE_PROOF` | 05 `e04` | consumer role × object | rows and entities seen as the role, beside the legacy audience copy on the same date; shared BDPs the role can read | 05: rows exist, all match |
| `TARGET_LDM` | setup (`ldm.py load` writes `framework/setup/load_target_ldm.sql`) | target model × version × entity attribute | the target logical data model as given: entity, attribute, their descriptions, data type, key and key type, the entity and attribute referenced, nullable, domain, owner, classification, synonyms. Estate level: every product run reads it | conventions: rows exist for `target_model.name` and `version` (with a target model) |
| `EXCEPTIONS` | any `e06` | departure | a step skipped, an approval out of order, a grant lost, a skill not loaded: impact, owner, status | shown at the top of every card while open |
| `CARRIED_ITEMS` | any `e06` | deferred item | an item a gate defers (a policy review, a breach report, an owner confirmation): raised at, due at, outcome | shown on the gates it was raised or is due at |


**Target model results** (only with `target_model:`), saved in `ANALYSIS_RESULTS` by `ldm.py`:

| `result_id` | Section | One row per | Holds |
|---|---|---|---|
| `ldm_match` | 02 | legacy column a report reads | the best target attribute, the name score, the description embedding score (Cortex), the synonym hit, type compatibility, and the status MATCH, CONFIRM or NONE |
| `ldm_unsourced` | 02 | target attribute in scope | a target attribute with no source in the estate or the lake |
| `ldm_unmodelled` | 02 | legacy column a report reads | a legacy column with no target attribute |
| `ldm_conformance` | 04 `e16_ldm_conformance.sql` | target attribute or built column | CONFORMS, MISSING (in the target, not built), EXTRA (built, not in the target), TYPE_DIFF, NAME_DIFF or DESC_MISSING |

**Gate checks per gate** (`run_state.py approve` refuses the gate while any holds; `GATE_EVIDENCE` in `run_state.py`). Old ids map to the new ones: `framework` → conventions; `scope`, `design` → design; `build`, `parity` → proof; `serve_govern` → release.

| Gate | Refused while |
|---|---|
| conventions | a `D-n` on the card has no current conclusion; with a target model, `TARGET_LDM` has no rows for its name and version |
| design | sections 01 and 02 saved no result; no rows in `REPORT_MIGRATION`, `ESTATE_INVENTORY`, `ESTATE_LINEAGE`, `DESIGN_LINEAGE`, `COLUMN_LINEAGE`, `DECISION_IMPACT` or the legacy side of `REPORT_TRACE`; an id on the card has no current conclusion; with a target model, `ldm_match`, `ldm_unsourced` or `ldm_unmodelled` is not saved, or a gap in them has no current `DD-nn` |
| proof | no rows in `BUILD_OBJECTS`, `PRINCIPLE_CHECK`, `RUN_FACTS`, `RECON_FUNNEL` or `REPEAT_RUNS`; a `COLUMN_LINEAGE` target not found; a `PARITY_BY_DATE` row `unexplained`; a repeat run that does not match R1; a `REPORT_TRACE` rewrite row not equal; no replay results in `REPORT_MIGRATION`; an L id with no current conclusion; with a target model, `ldm_conformance` not saved, or a row other than CONFORMS with no current conclusion |
| release | no rows in `ROLE_PROOF`, or a role whose rows do not match its legacy copy; an item carried to this gate still open and not carried on |

**What each card shows from them** (the proof block, under the headline):

| Gate | Proof block |
|---|---|
| design | the reports this product replaces, with tool, legacy view and owner; what each value-changing decision changes (rows, GBP, before / after, reports); with a target model, the match counts and gaps |
| proof | objects built per layer and the DQ rule count; the balance funnel; legacy vs new for every view and date; repeat runs; whether each report can move; with a target model, conformance by status |
| release | what each consumer role sees against its legacy copy; report readiness |

Every card also gets: a date line (business date, the parity dates and why those), the open exceptions and the items
carried to or from it, a summary strip, and a glossary of the ids and terms it uses.

**The run report tells one story, each fact once:**

| Tab | Reader question it answers | Drawn from |
|---|---|---|
| Overview | What is this, can the legacy views be switched off, what is needed from me? | `RUN_FACTS`, `REPORT_MIGRATION` (ready and what stops it), before-production items (open `EXCEPTIONS` and `CARRIED_ITEMS`, controls first) |
| Today | What runs today and what is wrong with it? | the flow diagram (`analysis/source_to_target.md`), `ESTATE_INVENTORY` |
| 01 Scope | Which reports and views does this replace? | `REPORT_MIGRATION` (list), view ranking |
| Lake readiness | Can the hydrated lake replace the landing layer, source by source, and what must change? | `LAKE_SOURCES`, `LAKE_GAPS` (the register, each gap with its results), `LAKE_RESULTS`: sample or full, the filters and amounts missing, the load's logic found in the data, the hypotheses |
| Results | What was each number read from? | every saved result in `ANALYSIS_RESULTS` and `LAKE_RESULTS` (anchor `#res-<result_id>`), with its query file, query id and first rows; the Evidence queries table (`EVIDENCE_QUERIES`: each `eNN` file and its query id); the Conclusions card (`CONCLUSIONS`, current rows, each linked to its results); the `run_state.py verify` result |
| 02 From today to the design | How was each problem answered, what is the model, where does every column go? | `design_decisions.md` (open), the model diagrams with how to read them, `COLUMN_LINEAGE`, `REPORT_TRACE`, `DECISION_IMPACT` |
| 03 Build | What was built, against which principles, what changed after approval? | `RUN_FACTS` layers, `PRINCIPLE_CHECK`, the details file's changes and verification |
| 04 Parity | Does it match, is every difference explained, can each report move? | `RECON_FUNNEL`, `PARITY_BY_DATE`, the ledger (open), `REPORT_MIGRATION`, `REPEAT_RUNS` |
| 05 Serve & govern | Who sees what, and are earlier controls in place? | `ROLE_PROOF`, policy bodies, items carried to the release gate, semantic view, DMFs |
| 06 Handover | What must close, how do I run it, who decided? | open items, runbook, delivered objects, approvals, limits |

Audit detail (every check and its query file, every object, dbt runs, assumptions, legacy rules as SQL) is folded under
"Audit" on its tab. Money is £ with 2 decimals in tables and £m / £bn in tiles; times are UTC; statuses are words, not
enums. Each number has a ⓠ link to its Results entry; decision ids link to their conclusion. Lineage diagrams with more
than about 60 edges get a filter (by view, layer or feed) instead of drawing every edge at once.

**Tracing a number:** click its ⓠ; the Results entry shows the query file, query id and rows; copy the query and run it
(or `select * from table(result_scan('<query id>'))` within 24 hours).
