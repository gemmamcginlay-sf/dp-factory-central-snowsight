# Assumption checklist: what to test on the data, and the rule each test becomes

The agent writes and runs the queries; this list is the domain judgement. **One query per table** tests every assumption on that table and returns one row per assumption: `A` (the id), `ASSUMPTION`, `EXPECTED`, `OBSERVED` and `STATUS` (CONFIRMED / REFUTED / PARTIAL, computed in the query, e.g. `iff(observed = expected, 'CONFIRMED', iff(observed <= <tolerance>, 'PARTIAL', 'REFUTED'))`). Save it as `assumptions_<table>` and record each row as an `assumption` conclusion with `rule_sql` = the status expression and `decided_by: sql` (`references/evidence.md`, "Conclusions"). `<RUN>/analysis/assumptions.md` cites the rows (`{{R:assumptions_<table>.STATUS|A=A1}}`); no status or number is typed. Then write the rule in `<RUN>/analysis/dq_rules.yaml` (section 02, part B): a confirmed assumption is a rule that keeps it true; a refuted one is a rule that proves its design response.

Test on the business-date range the product builds (`scope.max_business_dates`, else every closed date it will build). Use full history only for an assumption about history itself (2: SCD2 overlaps, 10: backdated amendments, 12: retire candidates), and say which range each row used.

| # | Assumption | If refuted, the design... | Rule it becomes (`check`) |
|---|---|---|---|
| 1 | Each table has a business key, unique per snapshot date, or on current rows for history tables | finds the real grain; dedupe or a wider key | `unique_combination` on the key + date (DMF `DUPLICATE_COUNT` on the BDP model, `why: consumer_signal`) |
| 2 | History is clean SCD2: one current row per key, no overlaps or gaps, open end = framework marker | closes off overlapping versions in FDP; a known-defect test on legacy | `scd2_single_current`, `scd2_no_overlap` |
| 3 | Each record arrives in one delivery | applies "latest delivery wins" in FDP | `unique_combination` on key + extract date in FDP |
| 4 | Every child key has a master across all source systems | sets the unmapped policy (synthetic key or reject) | `relationship_asof` (point in time) or `relationship` |
| 5 | Code columns are clean: no blank vs NULL ambiguity, no case/space variants | standardises in FDP (`upper(trim())`); emulates NOT CASESPECIFIC | `accepted_values` on the cleaned column, values from the data |
| 6 | Numbers and dates held as text parse cleanly | writes cast rules; malformed rows go to rejects | `expect_empty` on the rejects model |
| 7 | Amount sign and scale match the framework | adds a sign rule; normalises for parity | unit test (not a DQ rule) |
| 8 | The consumer view's retention pattern (e.g. current month daily, month-ends before) | builds a date spine; parity on served dates | `custom_sql` on the dates the use-case BDP serves, if served dates matter to a report; otherwise a parity `where` only |
| 9 | Reference data covers every date and code used (FX same-day or last-available) | chooses the point-in-time join rule | `relationship_asof` to the reference model |
| 10 | Backdated amendments occur, and legacy restates the periods affected | sets the reprocessing rule (section 02, step 11) | unit test (not a DQ rule) |
| 11 | Every rule read from the generated SQL behaves on the data as stated | re-reads the SQL when a rule affects 0 rows or doesn't reproduce legacy | parity test (section 04) |
| 12 | Views nobody reads in a full reporting cycle, with no downstream lineage, can retire | proposes the retire list at the gate | none |
| 13 | Each feed arrives every business day (or on a known cadence) | sets the freshness threshold from arrivals | `freshness_business_date` on the landing source (dbt only; landing tables get no DMF) |
| 14 | The BDP model (and each shared BDP it reads) is never empty for a closed business date | treats an empty date as a failed load | `row_count` (DMF `ROW_COUNT`, `why: consumer_signal` or `circuit_breaker`) |

**Privacy:**
- Aggregates only.
- Top values only for code columns that classification did not flag.
- Never select row values of a classified column.
