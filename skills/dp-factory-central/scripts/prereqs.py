"""Everything an administrator provides before the skill runs. The skill creates no role, warehouse, database or schema
and grants nothing: the factory role, who holds it, the compute, the schemas the skill builds in (its locations), and
every privilege are prerequisites. This writes the request and the matching SQL, from the estate file (and a run
record, for a domain's schemas), or as a template with placeholders before any names are known.

  prereqs.py show --runspec R [--domain NAME]         # the locations: key, area, <db>.<schema>, privileges
  prereqs.py md   --runspec R [--domain NAME]         # <RUN>/setup/prerequisites.md: the checklist for the administrator
  prereqs.py sql  --runspec R [--domain NAME] [--create]
                                                       # <RUN>/setup/prerequisites.sql: the grants; --create adds the
                                                       # create role / warehouse / database / schema lines
  prereqs.py template --out DIR                        # both, with <PLACEHOLDERS>, before setup has any names
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import pathlib

from common import AREAS, LOCATIONS, SHARED_DOMAIN, location, OPTIONAL_PRIVILEGES, external_volumes, governance_mode, storage, is_framework_mode, load, locations

AREA_TITLE = {"factory": "Factory (once per estate)", "central": "The one dbt project: FDP and shared BDPs (once per estate)",
              "domain": "Each domain: BDP, use case, facade, semantic (once per domain)"}
SNOWFLAKE_ROLES = [("SNOWFLAKE.GOVERNANCE_VIEWER", "access history, policies and tags: lineage and usage evidence"),
                   ("SNOWFLAKE.USAGE_VIEWER", "query history and cost: the batch logic and report query patterns"),
                   ("SNOWFLAKE.OBJECT_VIEWER", "object dependencies"),
                   ("SNOWFLAKE.CLASSIFICATION_ADMIN", "native classification of sensitive columns (SYSTEM$CLASSIFY)")]
ACCOUNT_GRANTS = [("APPLY ROW ACCESS POLICY", "bind the product's row access policy (section 05)",
                   "grant apply on row access policy <central policy> to role <FACTORY_ROLE>"),
                  ("APPLY MASKING POLICY", "bind masking to sensitive columns (section 05)",
                   "grant apply on masking policy <central policy> to role <FACTORY_ROLE>"),
                  ("APPLY TAG", "tag sensitive columns (sections 03, 05)", "grant apply on tag <central tag> to role <FACTORY_ROLE>"),
                  ("EXECUTE DATA METRIC FUNCTION", "data metric functions, only for DQ rules that state a reason (optional)",
                   "without it: dbt tests only"),
                  ("EXECUTE TASK", "the optional parallel run as a task chain (section 04)", "without it: each date is run by hand")]

TEMPLATE = {   # the estate file's shape with placeholders: what `template` writes before setup knows any names
    # governance mode analyse (the default): no policies, tags or APPLY grants; prereqs.py md with apply lists those
    "product": "<DOMAIN>", "domain": "<DOMAIN>", "mode": "framework",
    "legacy": {"database": "<AIMV_ESTATE_DATABASE>", "consumer_schemas": ["<CONSUMER_SCHEMA>"], "landing_schemas": ["<LANDING_SCHEMA>"],
               "consumer_warehouse": "<CONSUMER_WAREHOUSE>"},
    "target": {"factory_role": "<FACTORY_ROLE>", "factory_warehouse": "<FACTORY_WAREHOUSE>", "warehouse": "<BUILD_WAREHOUSE>"},
    "governance": {"consumer_roles": ["<CONSUMER_ROLE>"], "use": {}, "mode": "analyse"},
    "storage": {"format": "iceberg", "external_volume": "<EXTERNAL_VOLUME>", "iceberg_version": 2},
    "locations": {"run": "<DB>.<RUN_SCHEMA>", "governance": "<DB>.<GOVERNANCE_SCHEMA>",
                  "dbt": "<DB>.<DBT_SCHEMA>", "fdp": "<DB>.<FDP_SCHEMA>", "audit": "<DB>.<TEST_AUDIT_SCHEMA>",
                  "bdp": "<DB>.<DOMAIN>_BDP", "uc": "<DB>.<DOMAIN>_UC",
                  "facade": "<DB>.<DOMAIN>_FACADE", "semantic": "<DB>.<DOMAIN>_SEMANTIC"},
}


def needed(rs, key):
    """A location the run uses: the governance schema only when governance is applied with the product's own policies."""
    if key != "governance":
        return True
    use = (rs.get("governance") or {}).get("use") or {}
    return governance_mode(rs) == "apply" and not all(use.get(k) for k in ("masking_policy", "row_access_policy", "pii_tag"))


def scoped(rs, fw, product):
    if product:
        rs = {**rs, "domain": product.upper()}
    areas = ("factory", "central") if is_framework_mode(rs) and not product and rs.get("product") != "<DOMAIN>" \
        else AREAS
    if rs.get("product") == "<DOMAIN>":   # template: placeholders as written, not upper-cased or resolved
        tpl = [(k, a, rs["locations"][k], h, p) for k, (a, _, h, p) in LOCATIONS.items() if needed(rs, k)]
        shared = [("bdp", "central", rs["locations"]["bdp"].replace("<DOMAIN>", SHARED_DOMAIN),
                   "shared BDPs every domain reads", LOCATIONS["bdp"][3])]
        return rs, tpl + shared
    out = [x for x in locations(rs, fw, areas) if needed(rs, x[0])]
    if "domain" in areas or "central" in areas:   # the shared BDPs: the bdp location of domain SHARED
        sh = location(rs, fw, "bdp", domain=SHARED_DOMAIN)
        if sh not in {fq for _, _, fq, _, _ in out}:
            out.append(("bdp", "central", sh, "shared BDPs every domain reads", LOCATIONS["bdp"][3]))
    return rs, out


def show(rs, fw, product):
    rs, locs = scoped(rs, fw, product)
    print(f"factory role: {rs['target']['factory_role']}")
    for key, area, fq, holds, privs in locs:
        print(f"{area:8} {key:14} {fq:40} {', '.join(privs)}")


def warehouses(rs):
    t = rs["target"]
    return list(dict.fromkeys(w for w in (t.get("factory_warehouse"), t.get("warehouse")) if w))


def sql(rs, fw, product, create):
    rs, locs = scoped(rs, fw, product)
    role, lg = rs["target"]["factory_role"], rs["legacy"]
    c = "" if create else "-- "
    out = [f"-- dp-factory prerequisites for role {role}. An administrator runs this before the skill: the skill itself",
           "-- creates no role, warehouse, database or schema and grants nothing. Run as SECURITYADMIN, with SYSADMIN (or the",
           "-- owning roles) for the create lines. Every statement is idempotent. Nothing here changes the legacy estate.",
           ("-- The create lines are for an administrator who also creates the objects; drop any that already exist."
            if create else "-- Lines starting with '-- create' are for an administrator who also creates the objects (prereqs.py sql --create)."),
           "", "-- 1. The factory role and who holds it",
           f"{c}create role if not exists {role};", f"grant role {role} to role SYSADMIN;",
           f"grant role {role} to user <EACH_TEAM_MEMBER>;   -- one line per person who runs the skill", "",
           "-- 2. Compute"]
    for w in warehouses(rs):
        out += [f"{c}create warehouse if not exists {w} warehouse_size = xsmall auto_suspend = 60 auto_resume = true initially_suspended = true;",
                f"grant usage on warehouse {w} to role {role};"]
    vols = external_volumes(rs)
    if vols:
        out += ["", "-- 2b. Iceberg storage: the organisation's external volume(s), set up by its cloud and Snowflake administrators",
                "-- (ALLOW_WRITES = TRUE; the storage trust policy lets Snowflake's principal assume the role it names)"]
        out += [f"grant usage on external volume {v} to role {role};" for v in vols]
        out += [f"-- check: select system$verify_external_volume('{v}');   -- \"success\": true" for v in vols]
    out += ["", "-- 3. Cortex Code (skip if SNOWFLAKE.CORTEX_USER is granted to PUBLIC)",
            f"grant database role SNOWFLAKE.CORTEX_USER to role {role};", ""]
    dbs = list(dict.fromkeys(fq.split(".")[0] for _, _, fq, _, _ in locs))
    out.append("-- 4. Databases that hold the skill's schemas")
    for d in dbs:
        out += [f"{c}create database if not exists {d};", f"grant usage on database {d} to role {role};"]
    out.append("")
    n = 5
    for area in AREAS:
        block = [(k, fq, p) for k, a, fq, _, p in locs if a == area]
        if not block:
            continue
        out.append(f"-- {n}. Schemas: {AREA_TITLE[area]}")
        n += 1
        for k, fq, p in block:
            out.append(f"{c}create schema if not exists {fq};")
            out.append(f"grant {', '.join(x.lower() for x in p)} on schema {fq} to role {role};   -- {k}: {LOCATIONS[k][2][:70]}")
            if OPTIONAL_PRIVILEGES.get(k):
                out.append(f"-- optional: grant {', '.join(x.lower() for x in OPTIONAL_PRIVILEGES[k])} on schema {fq} to role {role};")
        out.append("")
    out += [f"-- {n}. Read the AIM-V estate (read-only)", f"grant usage on database {lg['database']} to role {role};"]
    for sch in lg.get("consumer_schemas", []) + lg.get("landing_schemas", []):
        fq = f"{lg['database']}.{sch}"
        out += [f"grant usage on schema {fq} to role {role};",
                f"grant select on all tables in schema {fq} to role {role};", f"grant select on all views in schema {fq} to role {role};",
                f"grant select on future tables in schema {fq} to role {role};", f"grant select on future views in schema {fq} to role {role};"]
    n += 1
    out += ["", f"-- {n}. Snowflake's records of the estate, and classification"]
    gm = governance_mode(rs)
    out += [f"grant database role {r} to role {role};   -- {why}" for r, why in SNOWFLAKE_ROLES
            if not (r == "SNOWFLAKE.CLASSIFICATION_ADMIN" and gm == "off")]
    n += 1
    if gm == "apply":
        out += ["", f"-- {n}. Governance (section 05, governance.mode apply): the account-level grant, or the narrower one after it"]
        out += [f"grant {g.lower()} on account to role {role};   -- {why}; narrower: {alt.replace('<FACTORY_ROLE>', role)}"
                for g, why, alt in ACCOUNT_GRANTS]
        n += 1
        out += ["", f"-- {n}. The access proof (section 05) runs as each consumer role: the person running it holds them"]
        for cr in (rs.get("governance") or {}).get("consumer_roles") or ["<CONSUMER_ROLE>"]:
            out.append(f"grant role {cr} to user <USER_RUNNING_SECTION_05>;")
    else:
        out += ["", f"-- {n}. Governance mode {gm}: the skill creates, tags and binds nothing, so no governance grants are needed.",
                "-- Optional, data quality monitors only: grant execute data metric function on account to role " + role + ";",
                "-- Optional, the parallel run only:      grant execute task on account to role " + role + ";"]
    lk = rs.get("lake") or {}
    if lk.get("database"):
        n += 1
        out += ["", f"-- {n}. The hydrated lake, for the gap analysis (read-only)", f"grant usage on database {lk['database']} to role {role};",
                f"grant usage on all schemas in database {lk['database']} to role {role};",
                f"grant select on all tables in database {lk['database']} to role {role};"]
    return "\n".join(out) + "\n"


def md(rs, fw, product):
    rs, locs = scoped(rs, fw, product)
    role, lg = rs["target"]["factory_role"], rs["legacy"]
    o = [f"# dp-factory prerequisites: {rs.get('product') or 'the estate'}", "",
         "An administrator puts all of this in place **before the skill runs**. The skill creates no role, warehouse, "
         "database or schema and grants nothing; setup asks for the names below and checks each one live.", "",
         "The matching SQL is `prerequisites.sql` (`prereqs.py sql`; `--create` adds the create lines for an administrator "
         "who also creates the objects).", "",
         "## Checklist", "", "| # | Provide | Detail | Check |", "|---|---|---|---|",
         f"| 1 | The factory role `{role}` | reads the estate, builds, governs and records gate decisions: one role for all of it | `show roles like '{role}'` |",
         "| 2 | The role for each team member | `grant role` to every person who runs the skill | `show grants to user <user>` |",
         f"| 3 | Warehouses {', '.join(f'`{w}`' for w in warehouses(rs))} | `USAGE` for the role (an extra-small one is enough) | `show warehouses` |",
         "| 4 | Cortex Code | `SNOWFLAKE.CORTEX_USER` or `CORTEX_AGENT_USER` for the role | the Cortex Code panel opens |",
         f"| 5 | Databases {', '.join(f'`{d}`' for d in dict.fromkeys(fq.split('.')[0] for _, _, fq, _, _ in locs))} | `USAGE` for the role | `show databases` |",
         "| 6 | The schemas below, with their privileges | one schema per location | setup's live check |",
         f"| 7 | Read on the AIM-V estate `{lg['database']}` | `USAGE` on the database and its consumer and landing schemas; `SELECT` on all and future tables and views | setup's live check |",
         "| 8 | Snowflake's records | database roles " + ", ".join(f"`{r}`" for r, _ in SNOWFLAKE_ROLES
                                                         if not (r.endswith("CLASSIFICATION_ADMIN") and governance_mode(rs) == "off"))
         + " | setup's live check |",
         ("| 9 | Governance grants | `APPLY` on row access and masking policies and tags (account-wide or on central ones) | setup's live check |"
          if governance_mode(rs) == "apply" else
          f"| 9 | Governance grants | none: governance mode is **{governance_mode(rs)}**, so nothing is created, tagged or bound | |"),
         ("| 10 | Consumer roles, for the access proof | each consumer role granted to whoever runs section 05 | `show grants to user <user>` |"
          if governance_mode(rs) == "apply" else "| 10 | Consumer roles | none needed: no access proof without bound policies | |"),
         (f"| 11a | Iceberg storage: external volume {', '.join(f'`{v}`' for v in external_volumes(rs))} | `USAGE` for the role; "
          "the volume allows writes and verifies (`select system$verify_external_volume('<volume>')` returns success) | setup's live check |"
          if external_volumes(rs) else "| 11a | Iceberg storage | none: tables are standard Snowflake tables (`storage.format: native`) | |"),
         "| 11 | A Snowsight workspace | one the team can upload files to, and chats without a read-only restriction | step 5 of the setup guide |"]
    if (rs.get("lake") or {}).get("database"):
        o.append(f"| 12 | Read on the hydrated lake `{rs['lake']['database']}` | `USAGE`, `SELECT` (only for the gap analysis) | setup's live check |")
    o.append("")
    for area in AREAS:
        rows = [(k, fq, h, p) for k, a, fq, h, p in locs if a == area]
        if not rows:
            continue
        o += [f"## Schemas: {AREA_TITLE[area]}", "", "| Location | Schema | Holds | Privileges the role needs |", "|---|---|---|---|"]
        o += [f"| `{k}` | `{fq}` | {h} | {', '.join(p)}"
              + (f" (optional: {', '.join(OPTIONAL_PRIVILEGES[k])})" if OPTIONAL_PRIVILEGES.get(k) else "") + " |"
              for k, fq, h, p in rows]
        o.append("")
    gm = governance_mode(rs)
    o += [f"## Governance: mode {gm}", "", {"apply": "The skill classifies, creates or reuses tags and policies, binds them "
          "and proves what each consumer role sees. It needs:", "analyse": "The skill classifies read-only and writes the "
          "proposed audience column, entitlements and policy bodies to `governance/proposed/` for review. It creates, tags and "
          "binds nothing, so it needs only `SNOWFLAKE.CLASSIFICATION_ADMIN` (above) and none of these:", "off": "Governance is "
          "left out: no classification, tags or policies, and every column is treated as sensitive. None of these is needed:"}[gm], ""]
    o += ["| Grant on account | Used for | Narrower option |", "|---|---|---|"]
    o += [f"| `{g}` | {why} | {alt.replace('<FACTORY_ROLE>', role)} |" for g, why, alt in ACCOUNT_GRANTS
          if gm == "apply" or g in ("EXECUTE DATA METRIC FUNCTION", "EXECUTE TASK")]
    o += ["", "Central policies and tags can be reused instead of the product's own: give their names at setup "
          "(`governance.use`); the `governance` schema is then not needed.",
          "", "## Points to agree", "",
          "- **Schema ownership.** Ownership counts as every privilege. If the role does not own a schema and it is managed "
          "access, it cannot grant consumers `SELECT`: section 05 writes those grants for the owner to run.",
          "- **Names.** The organisation's convention wins; the skill needs one schema per location, two never shared "
          "(except `uc` and `facade`). Domain schemas follow a pattern, e.g. `DATA_DB.{DOMAIN}_BDP`, one set per domain.",
          "- **Nothing else is installed.** No packages, CLI or network access: in Snowsight every query runs through Cortex "
          "Code's SQL tool as the factory role."]
    return "\n".join(o) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["show", "md", "sql", "template"])
    ap.add_argument("--runspec")
    ap.add_argument("--domain", "--product", dest="product", help="domain name, to resolve the domain's locations from the estate file's {DOMAIN} patterns")
    ap.add_argument("--create", action="store_true", help="sql: include the create lines (an administrator creates the objects)")
    ap.add_argument("--out", help="template: folder to write PREREQUISITES.md and prerequisites_template.sql to")
    a = ap.parse_args()
    if a.cmd == "template":
        d = pathlib.Path(a.out or ".")
        d.mkdir(parents=True, exist_ok=True)
        (d / "PREREQUISITES.md").write_text(md(TEMPLATE, {}, None))
        (d / "prerequisites_template.sql").write_text(sql(TEMPLATE, {}, None, True))
        print(f"wrote {d / 'PREREQUISITES.md'} and {d / 'prerequisites_template.sql'}")
        return
    if not a.runspec:
        ap.error("--runspec is needed (or use template)")
    rs, fw, run = load(a.runspec)
    if a.cmd == "show":
        return show(rs, fw, a.product)
    d = run / "setup"
    d.mkdir(exist_ok=True)
    f = d / ("prerequisites.sql" if a.cmd == "sql" else "prerequisites.md")
    f.write_text(sql(rs, fw, a.product, a.create) if a.cmd == "sql" else md(rs, fw, a.product))
    print(f"wrote {f}")


if __name__ == "__main__":
    main()
