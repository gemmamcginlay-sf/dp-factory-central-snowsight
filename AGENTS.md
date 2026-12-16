# dp-factory-central workspace

**If `/dp-factory-central` is not in the `/` menu** (the skill was uploaded as ordinary files, not with Upload Skill Folder): when
the user asks for dp-factory-central, a data product, setup or the framework, read `dp-factory-central/SKILL.md` in this workspace and
follow it as the skill. `<SKILL>` is then `dp-factory-central/`; `dbt-snowflake-authoring/SKILL.md` is its companion.

This workspace runs the **dp-factory-central** skill (`/dp-factory-central`) in Cortex Code in Snowsight. The skill and its companion
`dbt-snowflake-authoring` are installed as workspace skills in `.snowflake/cortex/skills/`.

- **Where things are.** `<SKILL>` is `.snowflake/cortex/skills/dp-factory-central` in this workspace (or `dp-factory-central/`, see above). `<PKG>` is the workspace root:
  `framework/` holds the estate file and the framework, `runs/<product>/` each product run, `runs/central/dbt/` the estate's
  one dbt project. Keep every file the skill writes in the workspace, not in a temporary folder: the session's sandbox is
  cleared when the session ends.
- **Python.** `<PY>` is `python3` (3.9 or later). Install nothing: the scripts need only the standard library and the
  PyYAML copy shipped in `<SKILL>/scripts/yaml/`. Never run `pip install`.
- **The sandbox never connects to Snowflake.** Scripts only read and write workspace files. Every query, DDL and DML runs
  through the SQL tool, as the factory role.
- **SQL.** There is no `snow` CLI connection here. Run each `.sql` file the skill writes with the SQL tool, statement by
  statement, starting with its `use role` line. When a script prints `SQL TOOL: run <file>`, follow SKILL.md "Where it runs".
- **dbt.** Deploy from the workspace: `create dbt project <object> from 'snow://workspace/<this workspace>/versions/live/<project folder>'`
  the first time, `alter dbt project <object> deploy from '...'` after that. Run dbt as `execute dbt project <object> args = '...'`.
- **Gates.** Ask the gate questions with the question tool and wait for the answer. Never record a decision the user has
  not given.
