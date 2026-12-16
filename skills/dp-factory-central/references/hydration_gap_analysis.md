# Hydrated data gap analysis

Section 02, part D. It runs when the estate file names a lake (`lake.database`); without one it is skipped and the card says so in one line. It answers one question per product: **can the hydrated lake feed this product today, and if not, exactly what is missing?** The answer is measured on the data, with the AIM-V landing layer and the lake side by side, under the factory role. Both are read-only.

The product is still built from the AIM-V landing layer. The analysis decides, source by source, when its FDP model can read the lake instead, and what the hydration team must change first.

## Files (`<RUN>/analysis/hydration/`)

| File | Written by | Holds |
|---|---|---|
| `demand.yaml` | agent (step D1) | the landing tables and columns the product's marts and views use, who needs each, the lake candidates |
| `q_match_<source>.sql` | `hydration_gaps.py match` | lake columns ranked for each demanded column, by value fingerprints |
| `column_map.yaml` | agent (step D2), from the match results | each pair: landing, lake, keys, date, columns, with similarity or who confirmed it |
| `q_rows_`, `q_history_`, `q_values_<source>.sql` | `hydration_gaps.py compare` | rows, history and values compared on the matched keys |
| `gaps.yaml` | agent (step D6) | one entry per gap, with its evidence and effect |
| `register.md`, `change_requests.md` | `hydration_gaps.py register` | the register with each source's and the product's status; the change requests, ranked |

```yaml
# demand.yaml
sources:
  - id: cba_account                                   # lower case; names the query files
    landing: <DB>.<SCHEMA>.<TABLE>
    columns: [ACCOUNT_IDR, TRADING_ENTITY, CLIENT_MONIES_IND]   # only what lineage and the batch SQL use
    needed_by: [<view or report>, ...]
    lake_candidates: [<LAKE_DB>.<SCHEMA>.<TABLE>]      # empty: not hydrated (a missing_rows gap)

# column_map.yaml
pairs:
  - source: cba_account
    landing: <DB>.<SCHEMA>.<TABLE>
    lake: <LAKE_DB>.<SCHEMA>.<TABLE>                   # null: no counterpart
    keys: [{landing: ACCOUNT_IDR, lake: account_id}]
    date: {landing: "try_to_date(extract_bus_dte, 'YYYYMMDD')", lake: business_date}   # daily tables only
    version_date: {landing: AMEND_EFF_DTE, lake: as_of_date}                          # history check, optional
    landing_latest_by: "extract_bus_dte desc, record_seq desc"   # when the lake is current state: the latest delivery
    landing_where: "<filter>"                          # optional, both sides: lake_where
    columns:
      - {landing: TRADING_ENTITY, lake: legal_entity, similarity: 1.0}
      - {landing: NON_PERF_IND, lake: is_non_performing, lake_expr: "iff(is_non_performing, 'Y', 'N')", confirmed_by: "name and q_values"}
      - {landing: CLIENT_MONIES_IND, lake: null}       # missing column

# gaps.yaml
business_dates: <first> to <latest> (<n> closed)
gaps:
  - id: HG-01
    type: missing_column            # see Gap types
    source: cba_account             # a demand.yaml source
    landing: CLIENT_MONIES_IND
    lake: null
    evidence: "no lake column above 0.8; BY KEY check finds no counterpart"   # the query result, counts only
    needed_by: [<view or report>]
    effect: blocking                # blocking | rule | none
    fix: "add the flag to the cba.account hydration job"   # blocking: the change request
    fix_owner: hydration            # hydration | central | domain   (central = the central team, FDP)
    rows_affected: "6,382 accounts"
  # effect rule needs rule: what FDP applies, with its coverage ("x100: 35,738 of 35,738 rows")
```

## Steps

Narrate each in one line: what you check, the result (counts only), what it means.

**D1. Focus on what is used.** From part A (lineage, the batch statements, usage), list the landing tables and the columns the scoped marts and views actually use, and who needs each. Only these are compared, so a full estate stays manageable. Find lake candidates by table and column names in `lake.database` (`information_schema.tables`, `.columns`); a landing table with none is a `missing_rows` gap for the whole source. A demanded table written by a SAS job (query and access history: the writer is a SAS client) with no lake counterpart is `written_by_sas`. Write `demand.yaml`.

**D2. Find the matching lake data.** `hydration_gaps.py match --runspec <R>`, then run each `q_match_<source>.sql`. Each demanded column gets its best three lake columns by MinHash similarity of the normalised values (trimmed, upper-cased; dates as `YYYYMMDD`; booleans as `Y`/`N`), with distinct counts on each side. Verdicts:

| Verdict | Means | Do |
|---|---|---|
| `MATCH` | similarity at or above `lake.match_threshold` (default 0.8) | pair them |
| `CONFIRM` | half the threshold or more | pair them only if the name, type and D5 agree; record `confirmed_by` |
| `NONE` | nothing close | a `missing_column` gap, unless D5 shows a transform |
| `BY KEY` | at most `lake.low_cardinality` (default 20) distinct values: flags and short codes cannot be told apart by fingerprint | pair by name and type, and decide on the matched keys in D5 |

Write `column_map.yaml`: keys first (they must be `MATCH`), then the business date for daily tables, then the columns. Ask the user only about `CONFIRM` pairs you cannot settle.

**D3. Check the rows line up.** `hydration_gaps.py compare --runspec <R>`, then each `q_rows_<source>.sql`: keys only in the landing layer, only in the lake, or in both, per business date where both sides have one. Landing-only rows on every date mean a filtered population (`missing_rows`); split them by source system or record type with one query. Lake rows for many landing rows, or the reverse, is a `grain_mismatch`.

**D4. Check history and timing.** `q_history_<source>.sql`: first and last date, number of dates, rows per key, and the latest closed business date from the estate's clock. Compare with what the product needs:
- the lake starting later than the history the marts and reports use: `missing_history`;
- one row per key in the lake against several versions in the landing layer: current state only, so `missing_history` for SCD2, point-in-time joins and backdated amendments;
- no lake rows on the latest closed date: `late_arrival`;
- a monthly or aggregated lake table where the marts use daily values: `grain_mismatch`.

**D5. Compare the values.** `q_values_<source>.sql` compares every mapped column on the matched keys (and dates). When the lake is current state, set `landing_latest_by` to the delivery order (extract date, then record sequence) so the latest *delivered* record is compared; ordering by an amendment date picks a different record and shows false differences. Verdicts:

| Verdict | Means |
|---|---|
| `EQUAL` | identical on every matched row |
| `EQUAL NORMALISED` | identical once trimmed and upper-cased |
| `RATIO r` | the lake is the landing value times a constant (units, minor units, percent) |
| `MAPPED` | a one-to-one code mapping (`code_map`, listed for unclassified columns with at most 20 codes) |
| `COLLAPSED` | several landing codes become one lake value: information is lost |
| `DIFFERENT` | none of these: explain in D6 |

Classified columns (part A step 3) show counts only, never the code map.

**D6. Explain the differences.** Each consistent difference becomes a rule with its coverage ("trimmed and upper-cased: 1,601 of 1,601 rows"), attributed to the legacy load or the lake's load job (`lake.loaded_by`). A `DIFFERENT` column needs one more query on the rows that differ: often a legacy rule the lake already applies (a duplicate delivery removed, a sign applied, rejects dropped), which must not be rebuilt twice; or a defect in the lake's job. Anything no rule fits is an `unexplained_difference`, effect `blocking`, for the feed owner. Write `gaps.yaml`, then `hydration_gaps.py register --runspec <R>`.

**D7. Decide product by product.** The register gives each source a status, and the product the worst of its sources:

| Status | When |
|---|---|
| **READY** | every gap has effect `none` |
| **READY WITH RULES** | the worst gap has effect `rule`: FDP applies the rule (project part of the design) |
| **BLOCKED** | at least one gap has effect `blocking`: a change request to the hydration team |

The design records, per source, what FDP reads: the AIM-V landing layer (the default, and always while a source is BLOCKED) or the lake. A switch from landing to lake is a central change: the FDP model's source changes and the product's parity (section 04) must pass on the lake as it did on landing. Propose a switch only for a READY or READY WITH RULES source, and only where the lake covers every business date the product builds.

## Gap types

| Type | Found in | Usual fix |
|---|---|---|
| `renamed_column` | D2 | none: recorded in the column map (effect none) |
| `missing_column` | D2, D5 | extend the lake's load job, or source elsewhere |
| `missing_rows` | D1, D3 | hydrate the feed, or change its filter |
| `missing_history` | D4 | backfill; keep history in the lake |
| `grain_mismatch` | D3, D4 | change the hydration, or derive the grain in FDP |
| `transformed_values` | D5, D6 | a rule in FDP (effect rule), or ask for the raw value where parity needs it |
| `written_by_sas` | D1 | rebuild the logic as a data product, or have SAS write to Snowflake natively |
| `late_arrival` | D4 | change the schedule or service level |
| `unexplained_difference` | D6 | investigate with the feed owner |

## Rules

- Counts, distinct counts, similarities and verdicts only. A code map only for unclassified columns.
- The lake is read-only: no tags, DMFs or objects in `lake.database`.
- No gap without its query result. No `READY` claim for a column D5 did not compare.
- The register is evidence for the gate, not a decision: switching a source to the lake follows the project release of `references/projects_and_change_control.md`.
- The hydration team signs the hydration part of gate 02: the register and its change requests.
