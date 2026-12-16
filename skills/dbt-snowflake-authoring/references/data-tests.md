# Data tests: choose few, high-value tests, with thresholds

Adapted from dbt Labs `using-dbt-for-analytics-engineering` (writing-data-tests), Apache-2.0. The syntax is rewritten for dbt 1.9: arguments go **directly under the test name**, with no `arguments:` key. The examples use only dbt's built-in tests, plus singular and custom generic tests in the project. Package tests (`dbt_utils.*`) need the package installed in the project object (bundled `migrate/SKILL.md`, Step 5: an external access integration, or vendored `dbt_packages/`).

A test should catch a real data problem and lead to an action. Don't use tests to check that SQL ran; use unit tests for logic.

## Priority tiers

| Tier | When | Tests |
|---|---|---|
| **1. Always** | Every model's key; every foreign key | `unique` + `not_null` on the key (or a singular/custom test for a composite key); `relationships` on foreign keys |
| **2. When the data confirms it** | Profiling shows a closed code set, or 0% nulls on a column used in logic | `accepted_values` (values **taken from the data**, never guessed); `not_null` |
| **3. Selectively** | A rule spanning columns; a constrained range | One singular test per invariant (`tests/<name>.sql` returning violating rows), or a range check |
| **4. Avoid** | — | `not_null` on every column; several expression tests per model; `unique` on non-key columns |

**Use the profiling findings to decide:**

| Finding | Test |
|---|---|
| Unique, no nulls | `unique` + `not_null` |
| A known % of orphan records | `relationships` with `severity: warn` and a threshold (below) |
| A small, stable set of values | `accepted_values` with those values |
| Nulls are expected (some rate) | **No** `not_null`. Describe the null meaning in the column description |
| Dates always in the past | a singular test: `select * from {{ ref('m') }} where <date> > current_date` |

## Where tests belong (by layer)

- **Source-aligned / cleaning layer:** hygiene. Keys, nulls, code sets, parseable numbers and dates, duplicates.
- **Joining / conforming layer:** test only where the **grain changes** or a join could duplicate or drop rows: the new key, and row-count expectations.
- **Business / consumer-facing layer:** a small number of business invariants. Don't re-test pass-through columns already tested upstream.

## Severity and thresholds (dbt 1.9 syntax)

```yaml
columns:
  - name: customer_key
    data_tests:
      - not_null
      - relationships:
          to: ref('customer')
          field: customer_key
          config:
            severity: error
            warn_if: ">0"
            error_if: ">100"         # up to 100 orphans warns, more fails
            where: "business_date >= dateadd(day, -7, current_date)"   # limit scope on big tables
      - accepted_values:
          values: ['CA', 'SA', 'LN']   # from profiling
          config:
            severity: warn
```

- `severity: warn` is for known, tolerated conditions, described in the test's `description`. Everything else is `error`.
- `warn_if` / `error_if` take a comparison against the failure count (`">0"`, `">=10"`).
- `where:` narrows a test on large tables.
- Store failures (`+store_failures: true` in `dbt_project.yml`) so a failing test leaves the failing rows in the audit schema for diagnosis. The audit schema is `<target database>.DBT_TEST__AUDIT` unless configured otherwise.

## Singular test for one invariant

```sql
-- tests/assert_balance_sums_to_components.sql
-- Fails when the total does not equal its components. Debug: query the rows, then check the upstream component model.
select *
from {{ ref('account_balance') }}
where abs(total_balance - (ledger_balance + accrued_interest)) > 0.005
```

Write **one** invariant per singular test. Put the first debugging steps in a comment, or in the test's `description`.

## Document why a test exists

For any non-obvious test, add a `description` that says what failure means and the first two debugging steps. When it fails months later, whoever is on call knows where to look.

## Never

- Change a test, its values, its severity or its threshold to make it pass (`references/troubleshooting.md`).
- Guess `accepted_values` without looking at the data.
- Add a test the data contradicts today, unless it's a known defect marked `severity: warn` and described.
