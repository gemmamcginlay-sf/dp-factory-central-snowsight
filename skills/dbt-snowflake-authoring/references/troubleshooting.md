# Troubleshooting a failing build or test

Adapted from dbt Labs `troubleshooting-dbt-job-errors` and `using-dbt-for-analytics-engineering` (debugging-dbt-errors), Apache-2.0. The dbt Cloud Admin API and dbt-mcp steps are replaced by the project object's own output and logs (bundled `monitoring/SKILL.md`).

## The rule

**Never change a test to make it pass without understanding why it fails.** A failing test is evidence. Changing its values, severity, threshold or `where` clause, disabling it, or deleting it all need the user's explicit decision. That holds under time pressure too.

| If you're thinking… | Instead |
|---|---|
| "Just make it pass" | The test is reporting a real difference; find it |
| "Add the new value to accepted_values" | Is it valid business data, or a defect? Check the data first |
| "It's flaky" | A flaky test means a real instability. Find the cause |

## 1. Get the evidence (no dbt Cloud needed)

- The `EXECUTE DBT PROJECT` result: `SUCCESS`, `EXCEPTION`, `STDOUT`, where the first error is named.
- The full log: `select system$get_dbt_log('<query_id>')`.
- The artefacts (`run_results.json`, compiled SQL, `manifest.json`): `select system$locate_dbt_artifacts('<query_id>')`, then download them as bundled `monitoring/SKILL.md` describes.
- The failing rows of a data test: the audit schema, if `store_failures` is on.
- Recent changes: git history of the project, or the last deployed version (bundled `manage/SKILL.md`).

## 2. Classify

| Type | Signs | Look at |
|---|---|---|
| **Project / YAML** | "Parsing Error", "did not find expected key", unknown property | The YAML file and line named; property placement (configs under `config:`; test arguments under the test name on 1.9) |
| **Infrastructure** | permission denied, object does not exist, warehouse or timeout errors | Role grants, warehouse, the profile target (bundled `references/dbt-projects-profiles.md`), schema naming |
| **Code / compilation** | SQL compilation error, duplicate model, undefined macro, a unit test "actual differs from expected" | The compiled SQL in the artefacts; recent edits |
| **Data** | a data test fails ("Got N results, configured to fail if != 0") | The failing rows (aggregates only for sensitive columns), and which upstream model or source introduced them |

## 3. Fix, at the right place

- **Fix data problems as early in the chain as possible**, ideally where the source is cleaned, not in the consumer-facing model.
- **Fix the same pattern everywhere.** If a bug was in one model, search sibling models for the same code.
- **Add a test that would have caught it**, preferably a unit test that reproduces the case.
- If no root cause is found, write down what was checked, what was ruled out and the next steps, rather than guessing a fix.

## 4. Confirm with the cheapest run that proves it

| Problem was | Run |
|---|---|
| YAML / project | `parse` (no warehouse work) |
| One model or its tests | `build --select <model>` |
| An upstream fix | `build --select <model>+` (check the impact first: `references/modelling.md`) |
| Incremental logic, key or strategy | `build --select <model> --full-refresh` |

Always include a selector. A full-project build needs the user's approval.
