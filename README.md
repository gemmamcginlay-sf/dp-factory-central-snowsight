# dp-factory-central in Snowsight: setup guide

dp-factory-central rebuilds a Teradata estate that already runs on Snowflake through AIM-V as governed dbt data products, one
subject area at a time, with a human approval gate at every step. This package runs it from **Cortex Code in Snowsight**,
inside a workspace. No laptop, Snowflake CLI or local install is needed.

```
dp-factory-snowsight/
  README.md                    this guide
  PREREQUISITES.md             what an administrator provides first (checklist)
  prerequisites_template.sql   the matching SQL, with placeholders
  AGENTS.md                    workspace instructions Cortex Code reads in every chat
  skills/dp-factory-central/           the skill (SKILL.md, sections, references, scripts, assets, sub-skills, user guide)
  skills/dbt-snowflake-authoring/   its companion skill for modelling and dbt authoring
```

The skill's own user guide is `skills/dp-factory-central/walkthrough.html` (download it and open it in a browser).

---

## 1. Before you start

| Need | Who | How to check |
|---|---|---|
| Cortex Code in Snowsight enabled for the team's roles (`SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.CORTEX_AGENT_USER`) | account admin | the Cortex Code icon shows at the bottom right of Snowsight |
| Cloud Agents (shell and Python in each Cortex Code session) | Snowflake: on by default in commercial regions; not in government, FedRAMP, DoD, VPS or China deployments | ask Cortex Code: "run `python3 --version` in the shell" |
| Python 3.9 or later in the sandbox. **No package installs and no network:** PyYAML ships inside the skill, so PyPI, a Nexus mirror or any egress is not needed, and `COCO_CLOUD_AGENTS_NON_SNOWFLAKE_EGRESS_DISABLED = TRUE` is fine | nothing to set up | ask Cortex Code: "run `python3 --version`" |
| Cortex Code's SQL tool may run DDL and DML as the factory role (create tables, views, dbt projects and, with governance applied, policies in the schemas it was given; insert gate decisions and evidence; execute dbt projects). **The sandbox itself never connects to Snowflake**: scripts only read and write workspace files and hand their SQL to the SQL tool | admin: do not apply a read-only restriction (Restricted Session Scope) to these chats | ask Cortex Code to run `create schema if not exists <FACTORY_DB>.SCRATCH` and then `drop schema <FACTORY_DB>.SCRATCH` as the factory role |
| Read access to the AIM-V estate (the legacy database) | estate owner | the factory role can `select` from its consumer views |
| A warehouse for the factory and one for dbt builds | admin | `show warehouses` |
| Everything in `PREREQUISITES.md`, provided by an administrator (step 2) | the organisation's Snowflake administrators | setup's live check |

---

## 2. Prerequisites: an administrator provides everything first

The person running the skill needs no admin rights: they create no role, warehouse, database or schema and grant
nothing. An administrator puts all of it in place first. Hand them:

- `PREREQUISITES.md`: the checklist (role and who holds it, warehouses, Cortex access, databases, the schemas
  with what each holds and the privileges on it, read on the estate and Snowflake's records, governance grants, the
  consumer roles for the access proof, the workspace);
- `prerequisites_template.sql`: the matching SQL with `<PLACEHOLDERS>`, including the create lines for an administrator
  who also creates the objects. Replace the placeholders with the organisation's names; one statement per line.

Then tell the person running the skill the names: the role, the warehouses, and each schema's `<database>.<schema>`.
Setup asks for them, checks each one live, and if anything is still missing writes the same two files with the real
names (`runs/framework/setup/`) for the administrator, and stops until they are done.

The schemas and the privileges the role needs on each (nine locations; the `bdp` location is provided once for the
shared BDPs, domain `SHARED`, and once per domain):

| Location | Holds | Privileges |
|---|---|---|
| `run` | gate approvals, evidence | `USAGE`, `CREATE TABLE` |
| `governance` | tags, policies (only with governance applied, and not when central ones are reused) | `USAGE`, `CREATE TAG`, `CREATE MASKING POLICY`, `CREATE ROW ACCESS POLICY`, `CREATE TABLE` |
| `dbt` | the estate's one dbt project object | `USAGE`, `CREATE DBT PROJECT` |
| `fdp` | foundational models, one per source, shared by every domain | `USAGE`, `CREATE TABLE`, `CREATE VIEW` |
| `audit` | failing test rows | `USAGE`, `CREATE TABLE` |
| `bdp` (domain `SHARED`) | shared BDPs: sources combined, conformed dimensions, shared facts | `USAGE`, `CREATE TABLE`, `CREATE VIEW` |
| `bdp` (each domain) | the domain's business data products | `USAGE`, `CREATE TABLE`, `CREATE VIEW` |
| `uc`, `facade` (each domain) | use-case and parity-test views | `USAGE`, `CREATE VIEW` |
| `semantic` (each domain) | semantic view and agent | `USAGE`, `CREATE SEMANTIC VIEW`, `CREATE AGENT` |

Domain schemas are one set per domain, as a `{DOMAIN}` pattern, for example `DATA_DB.{DOMAIN}_BDP` gives
`DATA_DB.LIQUIDITY_BDP` and, for the shared BDPs, `DATA_DB.SHARED_BDP`. Products of one domain share them. There is one
dbt project for the estate; each domain's schemas can still be granted to that domain's readers only.

**Iceberg storage.** The checklist assumes the tables are Snowflake-managed Iceberg on the organisation's external
volume (`storage.format: iceberg`): the administrator provides the volume (allowing writes, with its storage trust
policy in place) and grants the role `USAGE` on it; setup runs `system$verify_external_volume` on it. Views are views
either way. `storage.format: native` builds standard Snowflake tables instead and needs no volume.

**Governance is optional.** The checklist assumes `governance.mode: analyse`, the default: the skill classifies
read-only and proposes policies as files, but creates, tags and binds nothing, so the `governance` schema and the
`APPLY` grants are not needed. `off` leaves governance out entirely (no classification either). Only `apply` needs the
`governance` schema, `APPLY` on row access and masking policies and tags, and the consumer roles for the access proof;
setup asks for the mode, and `prereqs.py md` then writes the checklist for it.

---

## 3. Create the workspace

1. **Projects » Workspaces »** the workspace menu **» Create workspace**. Name it, for example, `dp-factory-central`.
   - A workspace in **My Workspace** is personal: only you see its files and runs.
   - For a team, create it as a **shared workspace** owned by a team role, so everyone sees the same estate file,
     framework and runs. After uploading or after the skill writes files, publish them with
     `alter workspace <db>.<schema>."dp-factory-central" commit` so others see them.
   - Skills uploaded to a workspace work only in that workspace.
2. Note the workspace's full name, which dbt deploys use, for example `USER$.PUBLIC."dp-factory-central"` (personal) or
   `DPF_FACTORY.WORKSPACES."dp-factory-central"` (shared). Cortex Code can tell you: "what is this workspace's fully qualified
   name?"

---

## 4. Upload the package

1. Unzip `dp-factory-snowsight.zip` on your machine.
2. **Install the two skills.** In the workspace, use **Upload Skill Folder(s)** and select the folder
   `skills/dp-factory-central` itself (the one holding `SKILL.md`), then again for `skills/dbt-snowflake-authoring`. Snowsight
   places them in `.snowflake/cortex/skills/` of the workspace. Upload nothing else as a skill.
   - **No Upload Skill Folder(s) option** (not every role has it): upload `skills/dp-factory-central` and
     `skills/dbt-snowflake-authoring` as ordinary folders to the workspace root, so they sit at `dp-factory-central/` and
     `dbt-snowflake-authoring/`, and upload `AGENTS.md` too. `AGENTS.md` tells Cortex Code to follow `dp-factory-central/SKILL.md`.
     There is no `/dp-factory-central` in the `/` menu: ask in words, for example "run dp-factory-central setup".
   - Or ask an admin to add the two skills to the skills catalog (**AI & ML » Skills and plugins**) or to a Cortex Code
     profile for your role: nothing to upload.
3. **Upload `AGENTS.md`** to the workspace root with the normal file upload (needed for the no-skill-upload route; useful either way). The `framework` and `runs` folders are created by the skill.
4. Check the result. The workspace should hold:

   ```
   AGENTS.md
   framework/README.md
   runs/README.md
   .snowflake/cortex/skills/dp-factory-central/SKILL.md            (and its folders)
   .snowflake/cortex/skills/dbt-snowflake-authoring/SKILL.md
   ```

5. Open the Cortex Code panel and type `/`. **dp-factory-central** and **dbt-snowflake-authoring** should be listed.

---

## 5. Prove the workspace can run it (10 minutes, once)

Four behaviours the skill depends on are not all described in the Snowflake documentation, so check them before the first
real run. In the Cortex Code panel, with the workspace open, set your role to the factory role and the factory
warehouse, then ask:

| # | Ask Cortex Code | Pass when |
|---|---|---|
| 1 | "In the shell, run `python3 .snowflake/cortex/skills/dp-factory-central/scripts/validate_framework.py --help`." | it prints the script's help. If it says the file does not exist, the sandbox does not see the workspace's files: see step 9, "Scripts cannot see the workspace". |
| 2 | "Write a file `runs/_check.txt` containing `ok` with the shell, then tell me if it appears in the workspace file list." | the file appears in the workspace. If not, files written by scripts would be lost at the end of the session: see step 9. |
| 3 | "Ask me a multiple-choice question with two options, using your question tool." | a question with options appears and waits for your answer. The gates depend on it. |
| 4 | "As the factory role, with the SQL tool, run `create table <run schema>.DPF_CHECK (x int)`, then `drop table <run schema>.DPF_CHECK`." (`<run schema>` is the `run` location from the prerequisites) | both statements succeed. All the skill's DDL and DML goes this way, because the sandbox never connects to Snowflake. |

Delete `runs/_check.txt` afterwards. If all four pass, carry on. If one fails, the skill can still run, with the
workaround in step 9, but say so to the team before a real run.

---

## 6. Set up the estate (once)

In the Cortex Code panel, with your role set to the factory role:

```
/dp-factory-central setup
```

The skill discovers the estate: where AIM-V keeps the generated SQL, batch logs and the business-date clock; the consumer
and landing schemas; the consumer roles; any governance objects to reuse; and a hydrated lake if there is one. It asks at
most four short, pre-filled questions and writes `framework/estate.yaml`. In Snowsight it writes `connection: snowsight`
and uses your session.

It then checks every object live. In a workspace this check is written as `runs/framework/sql/live_check.sql` and run
with the SQL tool; each query must return a row. Anything missing is reported with the closest names Snowflake has, or
with the bootstrap lines an admin must run.

---

## 7. Draft the framework (once per estate)

```
/dp-factory-central framework
```

The skill reads what the estate actually runs and drafts the data product framework: the layers (FDP, shared and
domain BDPs, use-case BDPs, facades for testing and the semantic layer, all in one dbt project), naming, history and key
conventions, the products and their domains and owners, and the shared BDPs. It stops at **gate 00** with a one-page
card. Approve, approve with edits, or reject. Gates with parts ask the central lead (FDP and shared BDPs) and the domain
owner separately.

---

## 8. Build a data product

Start with one view to see the whole flow on a small scope, then the full subject area:

```
/dp-factory-central liquidity_slice        # at section 01, tick one view and set the business-day limit to 2
/dp-factory-central liquidity
```

Each product runs sections 01 to 06, each ending at a gate:

| Section | What happens | Gate |
|---|---|---|
| 01 Scope | ranks the consumer views by how often reports read them; you choose | scope |
| 02 Analyse and design | lineage, classification, the legacy rules, quality baseline, DQ rules, the data model, and the gap analysis against the lake if there is one | design |
| 03 Build | extends the estate's one dbt project: FDP for new sources, shared BDPs, the domain's BDP, use-case and facade models, a test per DQ rule; deploys it from the workspace | build |
| 04 Deploy and test | builds for each closed business date, parity against the legacy views, repeat runs | parity |
| 05 Serve and govern | semantic view and agent, monitors where needed; governance by mode: proposals to review (analyse, the default), masking and row access with a proof per role (apply), or none (off) | serve and govern |
| 06 Evidence | one-page evidence summary and the project README's domain table | none |

**What the skill writes.** Everything goes in the workspace: `runs/<product>/` for the run, `runs/central/dbt/` for the
estate's one dbt project. Gate cards are Markdown files in `runs/<product>/gates/` and open in the workspace editor. The run
report `runs/<product>/report.html` is a single file: download it to view it in a browser.

**Approvals.** Your answer at each gate is recorded in Snowflake, in `<FACTORY_DB>.RUN.APPROVALS`, with your user name.
In a workspace the skill writes the approval as `runs/<product>/sql/approve_<gate>.sql` and runs it with the SQL tool. It
inserts the decision only when the gate's evidence is complete, so an approval cannot skip the checks.

**dbt.** The project is the folder `runs/central/dbt` in the workspace. The skill deploys it with `create dbt project ... from
'snow://workspace/<workspace>/versions/live/runs/central/dbt'` the first time and `alter dbt project ... deploy` after
that, then runs it with `execute dbt project`. You can also open the folder with the workspace's dbt tools (compile,
run, the DAG view).

---

## 9. When something goes wrong

| Symptom | What to do |
|---|---|
| `/dp-factory-central` is not in the `/` list | the skill folder must be `.snowflake/cortex/skills/dp-factory-central/SKILL.md` in this workspace; upload it again with **Upload Skill Folder(s)** |
| A script prints `SQL TOOL: run <file>` | expected in Snowsight: the script cannot log in from the sandbox, so it wrote its SQL; Cortex Code runs the file with the SQL tool and carries on |
| `No module named yaml` | the script was run from outside the skill's `scripts/` folder or the `scripts/yaml/` folder was not uploaded: upload `skills/dp-factory-central` again with **Upload Skill Folder(s)**. Do not `pip install`: nothing needs to be installed |
| The SQL tool refuses DDL or DML ("Restricted session scope", read-only) | the chat or the account has a read-only restriction: start a new chat without it, or ask the admin to lift it for the factory role. The skill cannot build or record approvals without DDL and DML through the SQL tool |
| Scripts cannot see the workspace (check 1 or 2 failed) | tell Cortex Code: "the shell cannot see this workspace's files". It then runs the method from the section files with the SQL tool and writes each output file with its file tool. The gate cards stay Markdown; the run report is not built. Report it to your Snowflake team |
| A NOT FOUND in the live check | the object is missing or the factory role cannot see it; pick one of the closest names offered, or have an admin run the matching bootstrap lines |
| Insufficient privileges | switch your Snowsight role to the factory role; the skill's SQL starts with `use role <factory role>` |
| A gate says it cannot be approved | the evidence it needs is missing (for example, parity differences with no explanation); the card lists what is missing |
| Other users cannot see the runs (shared workspace) | `alter workspace <db>.<schema>."dp-factory-central" commit` |

---

## 10. What differs from Cortex Code Desktop

The method, sections, gates and outputs are the same. In Snowsight:

- the session is the connection: there is no `connections.toml` or `snow` CLI, and the SQL tool runs every query as the role you chose;
- dbt projects deploy from the workspace instead of with `snow dbt deploy`;
- scripts that would log in to Snowflake themselves write their SQL for the SQL tool instead;
- the sandbox is cleared at the end of each session, so everything lives in the workspace; nothing is installed and nothing leaves Snowflake;
- `report.html` and the user guide are downloaded to be viewed.

Not yet tried end to end in a customer's Snowsight account: the four checks in step 5 are the ones to watch.
