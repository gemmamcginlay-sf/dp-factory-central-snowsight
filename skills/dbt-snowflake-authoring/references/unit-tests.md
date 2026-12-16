# Unit tests: test logic on static inputs

Adapted from dbt Labs `adding-dbt-unit-test` (SKILL.md and its references for incremental models, overrides, versioned models and Snowflake data types), Apache-2.0. Run behaviour was verified on dbt Projects on Snowflake (dbt 1.9.4).

A unit test checks a model's SQL logic against small, fixed inputs. In `build`, a model's unit tests run first; if one fails, the model is not built.

## When to write one

- Complex logic: case statements with many branches, date maths, window functions, regular expressions, truncation, joins with non-trivial conditions.
- Custom parsing: sign conventions, number-as-text, sentinel dates, blank versus NULL codes.
- A bug fix: the test reproduces the bug, then passes once it's fixed.
- Edge cases not yet in the data.
- Before a significant refactor.
- High-criticality models: consumer-facing, contracted, or feeding an exposure.

**Don't** unit-test built-in functions, or trivial selects.

## Format

```yaml
unit_tests:
  - name: <model>_<behaviour>
    description: >
      Scenario: <what>. Given <inputs>. Then <expected>.
    model: <model>
    given:
      - input: ref('<parent>')          # one input for EVERY ref/source the model uses
        rows:
          - {key: 1, status: ' closed '}
      - input: source('<src>', '<tbl>')
        rows: []                        # needed but irrelevant (beware joins dropping rows)
    expect:
      rows:
        - {key: 1, status_code: CLOSED}
```

- **`dict` is the default.** List only the columns the test needs.
- Use `format: sql` (all columns required) when an input is an **ephemeral** model, or when a type isn't supported by dict.
- Use `format: csv` for fixture files in `tests/fixtures/`.
- **Every** `ref` and `source` must have an input, or compilation fails with "node not found".
- Alias the tables inside the model so join logic can be tested.

**Fixture data:**
- Prefer hand-made rows that exercise the edge case.
- If you base rows on real data, take shapes and code sets from **aggregate profiling**, not copied rows.
- Never put values from sensitive (classified) columns into fixtures: use obviously fake values (`TOKEN_0001`, `Customer A`).

**Snowflake literals in dict rows:**
```yaml
- {int_col: 1, float_col: 2.0, str_col: "my,cool'string", date_col: 2020-01-02,
   ts_col: 2013-11-03 00:00:00-0, variant_col: 3,
   object_col: {'k1':'v1','k2':'v2'}, array_col: ['a','b'], geography_col: POINT(-122.35 37.55),
   binary_col: 19E1FFDCCB6CDEE788BF631C1C4905D1}
```

## Incremental models

The expected output is **what the run will insert or merge**, not the final table.

```yaml
unit_tests:
  - name: <model>_full_refresh
    model: <model>
    overrides:
      macros: {is_incremental: false}
    given:
      - input: ref('<parent>')
        rows: [{id: 1, business_date: 2026-11-23}]
    expect:
      rows: [{id: 1, business_date: 2026-11-23}]

  - name: <model>_incremental_only_new
    model: <model>
    overrides:
      macros: {is_incremental: true}
    given:
      - input: ref('<parent>')
        rows: [{id: 1, business_date: 2026-11-23}, {id: 2, business_date: 2026-11-24}]
      - input: this                       # current contents of the model
        rows: [{id: 1, business_date: 2026-11-23}]
    expect:
      rows: [{id: 2, business_date: 2026-11-24}]
```

**Test the reprocessing rule too.** Give `this` an older row, change a joined reference input, and expect that row to be re-emitted (`references/modelling.md`).

**First build of an incremental model (verified live).** A unit test that mocks `this` fails while the model's table doesn't exist yet ("Not able to get columns for unit test … from relation"). So on a new project or a new incremental model:
1. `build --select <models> --exclude-resource-type unit_test` creates the tables (data tests still run);
2. `build --select <models>` runs the unit tests from then on.

## Other overrides

- **Vars:** `overrides: {vars: {business_date: '2026-11-23'}}`.
- **Env vars:** `overrides: {env_vars: {DBT_X: 'y'}}`.
- **Introspective macros** (e.g. `dbt_utils.star`, or any macro that queries the warehouse at compile time): override them, or unit tests can't run. Models that run introspective queries can't be unit tested.
- **Versioned models:** unit tests run against **all** versions by default; restrict with `versions: {include: [2]}`.

## Running them

| Goal | Command (via the project object; bundled `execute/SKILL.md`) |
|---|---|
| Unit tests, then build, then data tests | `build --select <model>` |
| Unit tests only (model already built) | `test --select "<model>,test_type:unit"` |
| Build parents cheaply so a model can be unit-tested | `build --select +<model> --exclude <model> --empty`. **Warning:** `--empty` replaces existing models with zero-row versions; only use it on models with no data you need |
| Production runs without unit tests | add `--exclude-resource-type unit_test` |

Unit tests don't run on Python models, snapshots, seeds, sources, materialised views, recursive SQL, or models from packages.

## When one fails

The log shows "actual differs from expected", with a diff of the rows. Decide which it is:
- the test was built wrong (a false positive): fix the test **and say so**;
- the model is wrong (a true positive): fix the model.

A test that expresses an agreed rule must not be changed to fit the model (`references/troubleshooting.md`).
