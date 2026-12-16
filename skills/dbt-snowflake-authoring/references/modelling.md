# Modelling: plan a model backwards from its output

Adapted from dbt Labs `using-dbt-for-analytics-engineering` (planning-dbt-models, evaluating-impact), Apache-2.0.

## Before anything: extend or create?

In order of preference:

| Situation | Do |
|---|---|
| A central contract produces it (the project's framework lists it as a shared model) | Use the contract view as a source; don't rebuild it. If it needs a change, ask its owner (a breaking change goes through a candidate) |
| A model already produces this at the right grain | Use it |
| A model is close (same grain, missing columns or logic) | Extend it: add the column or logic there |
| Nothing fits: a different grain, or a real performance need | Create a model, and record why as a design decision |

Before adding anything, search the project for the logic: `list --select <area>+ --output json --output-keys name description`, then read those models' SQL and YAML.

## The planning steps

1. **Mock the output** as a small markdown table:
   - the primary key, or the columns that make a row unique;
   - business-friendly column names;
   - two or three sample rows (the values don't need to be real);
   - **the grain**, in one sentence ("one row per account per business date");
   - the **materialisation**, given its cost and freshness needs.

   If a legacy object or report already produces this output, take its column list, grain and rules as the mock.
2. **Mock the SQL** that would produce it, with `???` for unknown sources. If you can't write this query, the output design needs work. Revise step 1.
3. **List the gaps** the query exposes. Running total or daily sum? What happens on a day with no rows? Late-arriving records? Which date drives "as at"?
4. **Mock the upstream model(s)** the query needs, each with its own grain sentence and sample rows.
5. **Rewrite the final SQL** against the mocked upstream models, with CTEs and `{{ ref() }}` / `{{ source() }}`, never hard-coded names.
6. **Match to what exists.** For each mocked upstream model, apply the extend-or-create table above. Recurse into steps 1–5 for anything you must create.
7. **Write failing unit tests first** for the edge cases found in step 3 (`references/unit-tests.md`). They pass once the model is right.
8. **Implement**, then build with a selector (`SKILL.md` rule 5) and profile the output with aggregates (rule 4).

Keep the plan with the model (a markdown file next to it, or the project's design document): the goal, the output grain, the upstream grains, the transformations, and the unit tests planned.

## Materialisation

Decide per model, in the plan:

| Model kind | Default |
|---|---|
| Cleans and types one source feed | incremental (`delete+insert`, `unique_key` = business key + date), or a view for small feeds |
| Joins, conforms or applies business rules | incremental, with a **reprocessing rule** for late changes to joined inputs (below) |
| Consumer-facing interface | view over the model above, with a contract (`references/contracts-and-versions.md`) |
| Needs automatic incremental refresh across joins | dynamic table, only as a recorded exception. Rules and limits: bundled `materializations/SKILL.md` and `references/materializations/dynamic-tables.md` (dynamic tables can't have contracts) |

**Reprocessing rule (incremental models that join several inputs).** Decide which rows must be rebuilt when a joined input changes late. For example: the keys whose reference rows changed since the last run, or the restated date window after a backdated amendment. Implement it inside `{% if is_incremental() %}`, and unit-test it with a late change (`references/unit-tests.md`). It is the one real design decision in an incremental model.

After changing an incremental model's logic, key or strategy, rebuild it with `--full-refresh` (bundled skill, "Incremental Model Fixes Require --full-refresh").

## Before changing an existing model: impact

1. List what depends on it:
   ```
   list --select <model>+ --resource-type model --output json --output-keys name
   ```
   For consumers outside dbt (views, reports, agents), use Snowflake lineage (the `lineage` skill).
2. For a column change, search the downstream models' SQL for the column name.
3. Classify:

   | Downstream models | Impact | Do |
   |---|---|---|
   | 1–5 | Low | Build `<model>+` |
   | 6–15 | Medium | Consider limiting depth (`<model>+2`) |
   | 16+ | High | Ask the user how far to build |

4. If the change renames, removes or retypes a column on a model with consumers, it is a **breaking change**. Don't edit it in place: version the model (`references/contracts-and-versions.md`).

For building only what changed against production state (Slim CI, `state:modified`, defer), use bundled `state/SKILL.md`.
