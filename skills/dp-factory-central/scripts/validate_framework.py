"""Validate a run spec, its framework, its estate profile and (when written) the run's dq_rules.yaml. Exits 1 with a list of problems.

  validate_framework.py <runspec>           # structure only; <runspec> is a path or a product name
  validate_framework.py <runspec> --live    # also: every object the run spec and its estate profile name exists
                                            # with its columns, and the factory role holds the privileges the skill uses
  validate_framework.py <framework.yaml> <runspec> [--live]   # explicit framework file (overrides runspec.framework)
  validate_framework.py framework [--live]  # framework mode: the estate file (framework/estate.yaml); the
                                            # framework file is checked too once it has been drafted

Run spec comments are not evidence: --live is the check that the run spec matches the estate. A NOT FOUND comes with the
closest names Snowflake has, so the setup interview can offer them.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import difflib
import fnmatch
import json
import re
import sys

import yaml

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import GOVERNANCE_MODES, IDENT, LOCATION_ALIASES, LOCATIONS, REMOVED_LOCATIONS, SHARED_DOMAIN, STORAGE_FORMATS, NoConnection, external_volumes, storage, governance_mode, connect, location, locations, provisioning, inline, sql_for_tool, framework_path, is_framework_mode, pkg_path, read_runspec, resolve_runspec  # noqa: E402

REQUIRED_LAYERS = {"FDP", "BDP", "SEMANTIC"}
OPTIONAL_LAYERS = {"UC", "FACADE"}
# dp-factory layers this skill does not have: one dbt project, FDP -> BDP -> UC
REMOVED_LAYERS = {"EDP": "combine sources in a shared BDP (models/bdp/shared/)",
                  "CDP": "combine sources in a shared BDP (models/bdp/shared/)",
                  "PUBLISHED": "BDP models are what consumers read; there are no contract views"}
SHARED_LAYERS = {"BDP"}                    # shared models are shared BDPs (domain SHARED), read with ref()
CENTRAL_KEYS = ("name", "owner", "database", "project_object", "run_dir")
RUNSPEC_KEYS = {"run_id_prefix", "product", "run_dir", "connection", "legacy", "factory", "target", "governance"}
FRAMEWORK_RUNSPEC_KEYS = {"mode", "run_id_prefix", "product", "run_dir", "framework", "connection", "legacy", "factory", "target"}
RETIRED_KEYS = {"approvals": "one role approves every gate (target.factory_role): remove approvals:",
                "gate_policy": "remove gate_policy: the factory role records every decision after the user answers"}
LEGACY_KEYS = {"database", "consumer_schemas", "landing_schemas", "consumer_warehouse"}
TARGET_KEYS = {"database", "warehouse", "factory_role", "factory_warehouse"}   # the project object is the framework's
FRAMEWORK_TARGET_KEYS = {"factory_role", "factory_warehouse"}
GOV_KEYS = {"consumer_roles"}   # governance.schema only with governance.mode apply
# central objects a customer may already have; without them the skill creates its own (assets/sql/governance_objects.sql)
GOV_USE_KEYS = {"classification_profile", "pii_tag", "masking_policy", "row_access_policy", "contact_schema"}
# keys that moved under governance.use when the skill started creating governance objects itself
GOV_MOVED = GOV_USE_KEYS | {"privileged_role"}
LAKE_KEYS = {"database", "schemas", "loaded_by", "match_threshold", "low_cardinality", "sample"}   # estate file lake: (section 02 part D)
HARNESS_KEYS = {"simulated_clock", "off_limits", "exclude_databases_like", "advance_note"}
SCOPE_KEYS = {"views", "max_business_dates", "note"}
PROFILE_ROLES = ("original_sql", "statement_log", "job_log", "business_date_clock", "calendar", "deployment_log", "load_history")
GENERATED_SQL_SOURCES = ("stored", "query_history")
PRINCIPLE_AREAS = {"layers", "history", "keys", "naming", "products", "shared_models", "quality", "governance"}
DQ_CHECKS = {"not_null", "unique", "unique_combination", "accepted_values", "relationship", "relationship_asof", "row_count",
             "freshness_business_date", "expect_empty", "scd2_single_current", "scd2_no_overlap", "custom_sql"}
DQ_KEYS = {"id", "from", "object", "check", "evidence", "today", "severity", "build_test"}
# keys dq_rules.py needs to write each check as a dbt test; missing ones used to surface only at section 03
DQ_CHECK_ARGS = {"unique_combination": ("columns",), "accepted_values": ("columns", "values"),
                 "relationship": ("columns", "to", "field"),
                 "relationship_asof": ("columns", "date_column", "to", "parent_columns"),
                 "scd2_single_current": ("columns",), "scd2_no_overlap": ("columns",),
                 "freshness_business_date": ("columns",), "not_null": ("columns",), "unique": ("columns",)}
# gate 02 agrees the tests; a DMF is chosen at gate 05 from the built table's measured value (dmf.measured), and only
# for what a build-time test cannot give
DMF_REASONS = {"consumer_signal", "alert", "circuit_breaker", "non_dbt_writer"}
# privileges the one role uses (sections 02-05); each is granted by skill/assets/bootstrap/factory.sql
ROLE_PRIVILEGES = {"APPLY ROW ACCESS POLICY": "bind the row access policy (section 05)",
                   "APPLY MASKING POLICY": "bind tag-based masking (section 05)",
                   "APPLY TAG": "set governance tags on the terminal tables (section 03)",
                   "EXECUTE DATA METRIC FUNCTION": "attach DMFs with expectations (section 05)"}
# Snowflake's own records of the estate (recipes 9-15): no discovery, but the factory role must be able to read them
ACCOUNT_USAGE_VIEWS = ("QUERY_HISTORY", "ACCESS_HISTORY", "OBJECT_DEPENDENCIES")
PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_]*>")   # template values such as <LEGACY_DATABASE>; lower-case <app> in formats is allowed
BOOTSTRAP = "the prerequisites: prereqs.py sql, for your administrator"
PREREQ = "fix the name under governance.use, or remove it so the skill creates its own"


def load_profile(rs):
    """The estate profile: the estate file's `profile:` block (setup writes it), or the file legacy.estate_profile names
    (package-relative). None before discovery."""
    if isinstance(rs.get("profile"), dict):
        return rs["profile"]
    p = rs.get("legacy", {}).get("estate_profile")
    return yaml.safe_load(open(pkg_path(p))) if p and not PLACEHOLDER.search(p) else None


def validate_dq_rules(rules, model_names=None):
    """<RUN>/analysis/dq_rules.yaml: every rule is traceable, says what it measures on the legacy estate today, has a
    severity, and becomes a dbt test. A DMF (monitor: dmf) is added at gate 05 with the value measured on the built table."""
    e = []
    items = (rules or {}).get("rules") if isinstance(rules, dict) else rules
    if not items:
        return ["dq_rules: no rules"]
    ids = [r.get("id") for r in items]
    for d in sorted({i for i in ids if ids.count(i) > 1 and i}):
        e.append(f"dq_rules: id {d} is used more than once")
    for r in items:
        rid = r.get("id", "?")
        for k in sorted(DQ_KEYS - set(r)):
            e.append(f"dq_rules[{rid}] missing {k}")
        if r.get("id") and not re.fullmatch(r"DQ-\d{2,3}", r["id"]):
            e.append(f"dq_rules[{rid}] id must be DQ-<nn>")
        if r.get("check") and r["check"] not in DQ_CHECKS:
            e.append(f"dq_rules[{rid}] check {r['check']!r} is not one of {sorted(DQ_CHECKS)}")
        if r.get("severity") not in (None, "error", "warn"):
            e.append(f"dq_rules[{rid}] severity must be error or warn")
        if "evidence" in r and not str(r.get("evidence") or "").strip():
            e.append(f"dq_rules[{rid}] evidence is empty: cite the section 02 query result the rule rests on")
        if "today" in r and not str(r.get("today") or "").strip():
            e.append(f"dq_rules[{rid}] today is empty: what the rule measures on the legacy estate now, e.g. '0 duplicates on 14,070 rows'")
        mon = r.get("monitor")
        for k in DQ_CHECK_ARGS.get(r.get("check"), ()):
            if not r.get(k):
                e.append(f"dq_rules[{rid}] check {r['check']} needs {k} (dq_rules.py builds the dbt test from it)")
        if mon not in (None, "dmf", "none"):
            e.append(f"dq_rules[{rid}] monitor must be dmf or none")
        if mon == "dmf" and not (r.get("dmf") or {}).get("function"):
            e.append(f"dq_rules[{rid}] monitor dmf needs dmf.function (and dmf.expectation)")
        if mon == "dmf" and not (r.get("dmf") or {}).get("expectation"):
            e.append(f"dq_rules[{rid}] monitor dmf needs dmf.expectation, e.g. 'value = 0'")
        if mon == "dmf" and (r.get("dmf") or {}).get("why") not in DMF_REASONS:
            e.append(f"dq_rules[{rid}] monitor dmf needs dmf.why, one of {sorted(DMF_REASONS)}: a dbt test already checks the build")
        if mon == "dmf" and not str((r.get("dmf") or {}).get("measured") or "").strip():
            e.append(f"dq_rules[{rid}] monitor dmf needs dmf.measured: the DMF's value on the built table (section 05); DMFs are chosen at gate 05, not before the build")
        if mon == "dmf" and str(r.get("layer", "")).upper() == "LANDING":
            e.append(f"dq_rules[{rid}] a DMF on a landing table would change the legacy estate: monitor none")
        if r.get("build_test") is False and mon != "dmf":
            e.append(f"dq_rules[{rid}] neither a dbt test nor a DMF: set build_test: true")
        if r.get("severity") == "warn" and not r.get("reason"):
            e.append(f"dq_rules[{rid}] severity warn needs a reason: why the rule is tolerated rather than blocking")
        if r.get("severity") == "warn" and r.get("threshold") in (0, None) and re.match(r"\s*[1-9]", str(r.get("today", ""))):
            e.append(f"dq_rules[{rid}] warns at threshold 0 but today is {r['today']!r}: it would warn on every build; set the expected level as the threshold")
        if r.get("check") == "custom_sql" and not r.get("sql"):
            e.append(f"dq_rules[{rid}] check custom_sql needs sql")
        if model_names is not None and r.get("object") and r["object"] not in model_names:
            e.append(f"dq_rules[{rid}] object {r['object']} is not a model or source in the dbt project")
    return e


def placeholders(obj, path=""):
    if isinstance(obj, dict):
        return [x for k, v in obj.items() for x in placeholders(v, f"{path}.{k}" if path else k)]
    if isinstance(obj, list):
        return [x for i, v in enumerate(obj) for x in placeholders(v, f"{path}[{i}]")]
    return [f"{path} = {obj}" for _ in [0] if isinstance(obj, str) and PLACEHOLDER.search(obj)]


def excluded_patterns(rs, prof):
    th = rs.get("test_harness") or {}
    return [*(prof or {}).get("exclude_databases_like", []), *th.get("exclude_databases_like", []),
            *(th.get("off_limits") or {}).get("databases", [])]


def validate_estate_model(fw):
    """products, shared_models and bus_matrix (optional; drafted in framework mode)."""
    e = []
    products = {p.get("name") for p in fw.get("products") or []}
    for p in fw.get("products") or []:
        for k in ("name", "domain", "status"):
            if not p.get(k):
                e.append(f"framework.products[{p.get('name')}] missing {k}")
        if not (p.get("owner") or p.get("owner_role")):
            e.append(f"framework.products[{p.get('name')}] missing owner")
    models = {}
    central = fw.get("central") or {}
    for m in fw.get("shared_models") or []:
        n = m.get("name")
        models[n] = m
        for k in ("name", "layer", "owner", "grain", "keys", "status"):
            if not m.get(k):
                e.append(f"framework.shared_models[{n}] missing {k}")
        if m.get("layer") and m["layer"] not in SHARED_LAYERS:
            e.append(f"framework.shared_models[{n}] is in layer {m['layer']}: a shared model is a shared BDP "
                     "(models/bdp/shared/), read by every domain with ref(); an entity one domain uses stays in that "
                     "domain's BDP" + (f"; {REMOVED_LAYERS[m['layer']]}" if m["layer"] in REMOVED_LAYERS else ""))
        if m.get("owner") and central.get("name") and m["owner"] != central["name"]:
            e.append(f"framework.shared_models[{n}] owner {m['owner']}: shared BDPs are owned by the central team "
                     f"({central['name']}); a domain owns its own BDP models")
        if m.get("contract"):
            e.append(f"framework.shared_models[{n}]: remove contract: shared BDPs are read with ref() in the one project")
        for rd in set(m.get("readers") or []) - products:
            e.append(f"framework.shared_models[{n}] reader {rd} is not one of framework.products")
        if m.get("status") and m["status"] not in ("planned", "built"):
            e.append(f"framework.shared_models[{n}] status must be planned or built")
    for proc in (fw.get("bus_matrix") or {}).get("processes") or []:
        if proc.get("product") and proc["product"] not in products:
            e.append(f"framework.bus_matrix process {proc.get('name')}: product {proc['product']} is not in framework.products")
        for d in proc.get("dimensions") or []:
            if d not in models:
                e.append(f"framework.bus_matrix process {proc.get('name')}: dimension {d} is not a framework.shared_models entry")
    return e


def framework_product(rs):
    """The framework product a run builds: runspec.framework_product (e.g. a scoped slice of a product), else runspec.product."""
    return rs.get("framework_product") or rs.get("product")


def shared_for(fw, product):
    """(owned, consumed): shared BDPs are all owned by the central team, so owned is always empty; consumed are the
    shared BDPs this product reads with ref() (bus matrix dimensions, or readers lists that name the product)."""
    models = fw.get("shared_models") or []
    used = {d for p in (fw.get("bus_matrix") or {}).get("processes") or [] if p.get("product") == product for d in p.get("dimensions") or []}
    consumed = [m for m in models if m.get("name") in used or product in (m.get("readers") or [])]
    return [], consumed


def central_location(fw, rs):
    """(database, shared BDP schema, project object) of the estate's one project: the run record's target.central_*
    overrides (a sandbox or slice), else the framework's central block."""
    c, tg = fw.get("central") or {}, (rs or {}).get("target") or {}
    db, sch = location(rs or {}, fw, "bdp", domain=SHARED_DOMAIN).split(".", 1)
    return (db if not db.startswith("<") else None, sch, project_object(fw, rs))


def project_object(fw, rs):
    """The estate's one dbt project object: target.central_project_object (a sandbox), else framework.central.project_object."""
    return ((rs or {}).get("target") or {}).get("central_project_object") or ((fw or {}).get("central") or {}).get("project_object")


def central_run_dir(fw, rs):
    """Folder of the central project: target.central_run_dir (a sandbox), else framework.central.run_dir."""
    return ((rs or {}).get("target") or {}).get("central_run_dir") or (fw.get("central") or {}).get("run_dir")


def advisories(fw, rs):
    """Warnings that do not fail the run."""
    w = []
    if is_framework_mode(rs) or not fw.get("products"):
        return w
    prod = framework_product(rs)
    if prod not in {p.get("name") for p in fw["products"]}:
        w.append(f"product {prod} is not listed in framework.products: step 3 should propose adding it")
    elif prod != rs.get("product"):
        w.append(f"this run builds framework product {prod} (framework_product)")
    _, consumed = shared_for(fw, prod)
    cdb, csch, _ = central_location(fw, rs)
    for m in consumed:
        w.append(f"this product reads shared BDP {m['name']} ({m['status']})"
                 + (f": ref('{m['name']}'), built in {cdb}.{csch}" if m["status"] == "built" and cdb
                    else ": not built yet: add it to models/bdp/shared/ in this run (project part of gate 02)"))
    return w


def load_principles(rs):
    """The business's modelling principles named by the run spec (principles:), or None."""
    p = rs.get("principles")
    return yaml.safe_load(open(pkg_path(p))) if p and not PLACEHOLDER.search(p) else None


def validate_principles(pr):
    e = [f"unfilled template value in principles: {p}" for p in placeholders(pr)]
    items = pr.get("principles") or []
    if not items:
        e.append("principles file lists no principles")
    ids = [x.get("id") for x in items]
    for d in {i for i in ids if ids.count(i) > 1}:
        e.append(f"principles: id {d} is used more than once")
    for x in items:
        for k in ("id", "statement", "applies_to", "strength"):
            if not x.get(k):
                e.append(f"principles[{x.get('id')}] missing {k}")
        if x.get("strength") and x["strength"] not in ("must", "should"):
            e.append(f"principles[{x.get('id')}] strength must be must or should")
        bad = set(x.get("applies_to") or []) - PRINCIPLE_AREAS
        if bad:
            e.append(f"principles[{x.get('id')}] applies_to has unknown area(s) {sorted(bad)} (allowed: {sorted(PRINCIPLE_AREAS)})")
    return e


def validate_lake(rs, prof=None):
    """The optional lake: block: a hydrated lake the gap analysis compares with the landing layer (read-only)."""
    lk = rs.get("lake")
    if lk is None:
        return []
    e = []
    if not isinstance(lk, dict) or not lk.get("database"):
        return ["runspec.lake needs database (or remove lake: to skip the gap analysis)"]
    for k in set(lk) - LAKE_KEYS:
        e.append(f"runspec.lake has unknown key {k} (allowed: {sorted(LAKE_KEYS)})")
    if not IDENT.match(str(lk["database"])):
        e.append(f"runspec.lake.database {lk['database']!r} is not a plain identifier")
    if str(lk["database"]).upper() == str((rs.get("legacy") or {}).get("database", "")).upper():
        e.append("runspec.lake.database is the legacy database: the lake is the hydrated copy to compare with, not the estate")
    if any(fnmatch.fnmatch(str(lk["database"]).upper(), x.replace("%", "*").upper()) for x in excluded_patterns(rs, prof or {})):
        e.append(f"runspec.lake.database {lk['database']} is in an excluded or off-limits database")
    t = lk.get("match_threshold", 0.8)
    if not isinstance(t, (int, float)) or not 0 < t <= 1:
        e.append("runspec.lake.match_threshold must be a number in (0, 1]")
    lc = lk.get("low_cardinality", 20)
    if not isinstance(lc, int) or lc < 0:
        e.append("runspec.lake.low_cardinality must be a whole number >= 0")
    sch = lk.get("schemas")
    if sch is not None and not (isinstance(sch, list) and all(IDENT.match(str(x)) for x in sch)):
        e.append("runspec.lake.schemas must be a list of schema names (the schemas that hold the hydrated feeds)")
    sm = lk.get("sample") or {}
    if not isinstance(sm, dict) or set(sm) - {"months_back", "key_percent", "min_keys"}:
        e.append("runspec.lake.sample takes months_back, key_percent and min_keys only")
    elif not (isinstance(sm.get("min_keys", 2000), int) and sm.get("min_keys", 2000) >= 0):
        e.append("runspec.lake.sample.min_keys must be a whole number >= 0")
    elif not (isinstance(sm.get("months_back", 6), int) and 1 <= sm.get("months_back", 6) <= 120):
        e.append("runspec.lake.sample.months_back must be a whole number of months, 1 to 120")
    elif not (isinstance(sm.get("key_percent", 5), (int, float)) and 0 < sm.get("key_percent", 5) <= 100):
        e.append("runspec.lake.sample.key_percent must be a number in (0, 100]")
    return e


LOC_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_{][A-Za-z0-9_${}]*$")


def validate_locations(rs):
    """provisioning: skill | given, and locations: <key>: <DATABASE>.<SCHEMA> ({DOMAIN} allowed in domain keys)."""
    e = []
    mode = rs.get("provisioning", "given")
    if mode not in ("skill", "given"):
        e.append("runspec.provisioning must be skill (the factory role creates its schemas) or given (the organisation does)")
    locs = rs.get("locations") or {}
    if not isinstance(locs, dict):
        return e + ["runspec.locations must map a location key to <database>.<schema>"]
    for k, v in locs.items():
        if k in REMOVED_LOCATIONS:
            e.append(f"runspec.locations.{k}: {REMOVED_LOCATIONS[k]}; remove it")
        elif k not in LOCATIONS and k not in LOCATION_ALIASES and k != "bdp_shared":
            e.append(f"runspec.locations has unknown key {k} (allowed: {', '.join(LOCATIONS)})")
        elif not LOC_RE.match(str(v)):
            e.append(f"runspec.locations.{k} {v!r} must be <database>.<schema>")
        elif ("{DOMAIN}" in str(v) or "{PRODUCT}" in str(v)) and k in LOCATIONS and LOCATIONS[k][0] != "domain":
            e.append(f"runspec.locations.{k}: {{DOMAIN}} is only for domain locations ({', '.join(x for x, l in LOCATIONS.items() if l[0] == 'domain')})")
    seen = {}
    for k, v in locs.items():
        if (k in LOCATIONS or k in LOCATION_ALIASES) and str(v).upper() in seen and {k, seen[str(v).upper()]} != {"uc", "facade"}:
            e.append(f"runspec.locations: {k} and {seen[str(v).upper()]} are both {v}: give each its own schema")
        seen.setdefault(str(v).upper(), k)
    if mode == "given" and not (rs.get("factory") or {}).get("database"):
        for k in ("run", "dbt"):
            if not (locs.get(k) or (k == "dbt" and (locs.get("central_dbt") or locs.get("domain_dbt")))):
                e.append(f"runspec.locations.{k} is needed: with provisioning given and no factory.database there is no default")
    return e


def validate_storage(rs):
    """storage: native | iceberg per area; iceberg needs a named external volume (Snowflake-managed storage cannot be
    built through dbt Projects on Snowflake: dbt sends a BASE_LOCATION it rejects, seen on dbt 1.9.4 and 1.12.3)."""
    e = []
    for area in ("central", "domain"):
        s = storage(rs, area)
        if s["format"] not in STORAGE_FORMATS:
            e.append(f"runspec.storage ({area}): format must be one of {', '.join(STORAGE_FORMATS)}")
        if s["format"] == "iceberg":
            v = str(s["external_volume"] or "")
            if not v:
                e.append(f"runspec.storage ({area}): format iceberg needs external_volume (the organisation's volume)")
            elif v.upper() == "SNOWFLAKE_MANAGED":
                e.append(f"runspec.storage ({area}): external_volume SNOWFLAKE_MANAGED cannot be built by dbt Projects on "
                         "Snowflake (dbt sends a BASE_LOCATION it rejects): name the organisation's external volume")
            elif not IDENT.match(v):
                e.append(f"runspec.storage ({area}): external_volume {v!r} is not a plain identifier")
            if s["iceberg_version"] not in (2, 3):
                e.append(f"runspec.storage ({area}): iceberg_version must be 2 or 3")
    return e


TARGET_MODEL_KEYS = {"source", "name", "version", "owner"}
TABLE_FQN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")


def validate_target_model(rs):
    """The optional target_model: block: the customer's target logical data model (scripts/ldm.py). source is a
    .csv / .xlsx / .yaml file in the package or a table DB.SCHEMA.TABLE."""
    tm = rs.get("target_model")
    if tm is None:
        return []
    if not isinstance(tm, dict):
        return ["runspec.target_model must be {source, name, version, owner} (or remove it to run without a target model)"]
    e = [f"runspec.target_model has unknown key {k} (allowed: {sorted(TARGET_MODEL_KEYS)})" for k in sorted(set(tm) - TARGET_MODEL_KEYS)]
    src, name = str(tm.get("source") or ""), str(tm.get("name") or "")
    if not name.strip():
        e.append("runspec.target_model needs name (the model's name, e.g. the customer's LDM title)")
    if not src:
        e.append("runspec.target_model needs source (a .csv, .xlsx or .yaml file in the package, or a table DB.SCHEMA.TABLE)")
    elif _os.path.splitext(src)[1].lower() in (".csv", ".xlsx", ".yaml", ".yml"):
        if not pkg_path(src).exists():
            e.append(f"runspec.target_model.source {src} does not exist (paths are relative to the package)")
    elif not TABLE_FQN.match(src):
        e.append(f"runspec.target_model.source {src!r} must be a .csv, .xlsx or .yaml file or a table DB.SCHEMA.TABLE")
    for k in ("version", "owner"):
        if k in tm and (tm[k] is None or isinstance(tm[k], (dict, list)) or not str(tm[k]).strip()):
            e.append(f"runspec.target_model.{k} must be text")
    return e


ICEBERG_BAD_TYPES = [   # contract data types an Iceberg table cannot hold (references/snowflake_gotchas.md, Iceberg)
    (re.compile(r"^(varchar|string|text|char)\s*\(\s*(?!134217728\s*\))\d+\s*\)$", re.I),
     "strings take no length on Iceberg: use varchar"),
    (re.compile(r"^timestamp(_ntz|_ltz|_tz)?\s*\(\s*[0-5]\s*\)$", re.I), "Iceberg timestamps are precision 6 (or 9 on v3)"),
    (re.compile(r"^timestamp_tz", re.I), "Iceberg has no TIMESTAMP_TZ: use timestamp_ntz(6) or timestamp_ltz(6)"),
    (re.compile(r"^(binary|varbinary)\s*\(\s*(?!67108864\s*\))\d+\s*\)$", re.I), "binary takes no length on Iceberg"),
]


def iceberg_type_problems(data_type, version=2):
    t = str(data_type or "").strip()
    out = [why for pat, why in ICEBERG_BAD_TYPES if pat.search(t)]
    if version == 2 and re.search(r"^timestamp\w*\s*\(\s*[789]\s*\)$", t, re.I):
        out.append("nanosecond timestamps need iceberg_version 3: use precision 6")
    return out


def validate_framework_runspec(fw, rs, prof=None, pr=None):
    e = [f"unfilled template value: {p}" for p in placeholders(rs) + placeholders(fw)]
    if pr:
        e += validate_principles(pr)
    e += validate_lake(rs, prof)
    e += validate_locations(rs)
    e += validate_storage(rs)
    e += validate_target_model(rs)
    for k in FRAMEWORK_RUNSPEC_KEYS - set(rs):
        e.append(f"framework run spec missing {k}")
    for k in LEGACY_KEYS - set(rs.get("legacy", {})):
        e.append(f"framework run spec legacy missing {k}")
    for k in FRAMEWORK_TARGET_KEYS - set(rs.get("target", {})):
        e.append(f"framework run spec target missing {k}")
    if not (rs.get("factory") or {}).get("database"):
        e.append("framework run spec factory missing database")
    for k, why in RETIRED_KEYS.items():
        if k in rs:
            e.append(f"framework run spec: {why}")
    if prof and prof.get("database") != rs.get("legacy", {}).get("database"):
        e.append(f"estate profile database {prof.get('database')} is not legacy.database {rs.get('legacy', {}).get('database')}")
    if fw:   # once drafted, the framework itself must be valid
        e += validate_framework_file(fw)
    return e


def validate_framework_file(fw):
    e = []
    names = {l.get("name") for l in fw.get("layers", [])}
    for old, how in REMOVED_LAYERS.items():
        if old in names:
            e.append(f"framework.layers: remove {old}: dp-factory-central has FDP, BDP and UC in one project; {how}")
    if REQUIRED_LAYERS - names:
        e.append(f"framework.layers missing {sorted(REQUIRED_LAYERS - names)}")
    for n in sorted(names - REQUIRED_LAYERS - OPTIONAL_LAYERS - set(REMOVED_LAYERS) - {None}):
        e.append(f"framework.layers: unknown layer {n} (layers: {sorted(REQUIRED_LAYERS | OPTIONAL_LAYERS)})")
    c = fw.get("central")
    if not isinstance(c, dict):
        e.append("framework missing central: the estate's one dbt project (FDP, BDP, UC); see assets/framework_template.yaml")
    else:
        for k in CENTRAL_KEYS:
            if not c.get(k):
                e.append(f"framework.central missing {k}")
    for l in fw.get("layers", []):
        for k in ("name", "purpose", "materialisation", "allowed"):
            if k not in l:
                e.append(f"framework.layers[{l.get('name')}] missing {k}")
    for k in ("naming", "history", "quality", "governance"):
        if k not in fw:
            e.append(f"framework missing {k}")
    if (fw.get("central") or {}).get("contract_schema"):
        e.append("framework.central: remove contract_schema: there are no contract views")
    ct = fw.get("contracts") or {}
    for k in ("candidate_suffix", "previous_suffix", "versions"):
        if k in ct:
            e.append(f"framework.contracts: remove {k}: BDP changes are released in the one project "
                     "(references/projects_and_change_control.md)")
    return e + validate_estate_model(fw)


def validate(fw, rs, prof=None):
    e = [f"unfilled template value: {p}" for p in placeholders(rs) + placeholders(fw)]
    if prof:
        e += [f"unfilled template value in estate profile: {p}" for p in placeholders(prof)]
        if prof.get("database") != rs.get("legacy", {}).get("database"):
            e.append(f"estate profile database {prof.get('database')} is not legacy.database {rs.get('legacy', {}).get('database')}")
        if not (prof.get("roles", {}).get("business_date_clock") or {}).get("object"):
            e.append("estate profile has no business_date_clock: the business date can only come from the estate's clock")
        pats = excluded_patterns(rs, prof)
        gss = prof.get("generated_sql_source")
        if gss is not None and gss not in GENERATED_SQL_SOURCES:
            e.append(f"estate profile generated_sql_source must be one of {list(GENERATED_SQL_SOURCES)}, not {gss!r}")
        for r in PROFILE_ROLES:
            obj = (prof.get("roles", {}).get(r) or {}).get("object")
            if obj and any(fnmatch.fnmatch(obj.split(".")[0].upper(), p.replace("%", "*").upper()) for p in pats):
                e.append(f"estate profile {r} {obj} is in an excluded or off-limits database")
            # load history may be Snowflake's own view (SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY / LOAD_HISTORY)
            if obj and obj.split(".")[0] != prof.get("database") and not (r == "load_history" and obj.upper().startswith("SNOWFLAKE.")):
                e.append(f"estate profile {r} {obj} is outside the estate database {prof.get('database')}")
    e += validate_framework_file(fw)
    e += validate_lake(rs, prof)
    e += validate_locations(rs)
    e += validate_storage(rs)
    e += validate_target_model(rs)
    for k in RUNSPEC_KEYS - set(rs):
        e.append(f"runspec missing {k}")
    for sect, keys in (("legacy", LEGACY_KEYS), ("target", TARGET_KEYS), ("governance", GOV_KEYS)):
        for k in keys - set(rs.get(sect, {})):
            e.append(f"runspec.{sect} missing {k}")
    if not (rs.get("factory") or {}).get("database") and not (rs.get("provisioning") == "given" and
                                                              all((rs.get("locations") or {}).get(k) for k in ("run",)) and any((rs.get("locations") or {}).get(k) for k in ("dbt", "central_dbt"))):
        e.append("runspec.factory missing database (or, with provisioning given, set locations.run and locations.dbt)")
    for k, why in RETIRED_KEYS.items():
        if k in rs:
            e.append(f"runspec: {why}")
    gv = rs.get("governance") or {}
    if str(gv.get("mode", "analyse")).lower() not in GOVERNANCE_MODES:
        e.append(f"runspec.governance.mode must be one of {', '.join(GOVERNANCE_MODES)} (apply creates and binds policies; "
                 "analyse proposes them; off leaves governance out)")
    if governance_mode(rs) == "apply" and not gv.get("schema"):
        e.append("runspec.governance.schema is needed with governance.mode apply (or set locations.governance)")
    for k in sorted(GOV_MOVED & set(gv)):
        e.append(f"runspec: move governance.{k} under governance.use (an existing central object), or remove it: "
                 "the skill creates its own" if k != "privileged_role" else
                 "runspec: replace governance.privileged_role with governance.unmask_roles (a list)")
    for k in set(gv.get("use") or {}) - GOV_USE_KEYS:
        e.append(f"runspec.governance.use has unknown key {k} (allowed: {sorted(GOV_USE_KEYS)})")
    if (rs.get("governance") or {}).get("binder_role"):
        e.append("runspec: remove governance.binder_role: the factory role binds policies (it holds the APPLY privileges)")
    if "test_harness" in rs:
        for k in set(rs["test_harness"] or {}) - HARNESS_KEYS:
            e.append(f"runspec.test_harness has unknown key {k} (allowed: {sorted(HARNESS_KEYS)})")
    sc = rs.get("scope")
    if sc is not None:
        for k in set(sc or {}) - SCOPE_KEYS:
            e.append(f"runspec.scope has unknown key {k} (allowed: {sorted(SCOPE_KEYS)})")
        views = (sc or {}).get("views") or []
        if not views:
            e.append("runspec.scope.views must list at least one <consumer schema>.<view>")
        for v in views:
            if v.count(".") != 1 or v.split(".")[0] not in rs.get("legacy", {}).get("consumer_schemas", []):
                e.append(f"runspec.scope.views: {v} must be <schema>.<view> with the schema in legacy.consumer_schemas")
        mbd = (sc or {}).get("max_business_dates")
        if mbd is not None and (not isinstance(mbd, int) or mbd < 1):
            e.append("runspec.scope.max_business_dates must be a whole number >= 1")
    return e


LIVE_RECORDER = [None]


class Recorder:
    """Stands in for a connection when the script cannot log in: every check query is recorded, answered as found,
    and written to a file for the agent's SQL tool, where each one must return at least one row."""
    def __init__(self):
        self.sql = []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.sql.append(inline(sql, params))
        return self

    def fetchall(self):
        return [("1",) * 12]

    def fetchone(self):
        n = self.sql[-1].lower().split(" from ")[0].count(",") + 1 if self.sql else 1   # one value per selected column
        return ("(SQL tool)",) * n


def live(rs, prof=None, fw=None):
    """Every object the run spec and estate profile name must exist, and the connection must land on the factory role."""
    import os
    try:
        conn = connect(rs)
    except NoConnection:
        conn = Recorder()
    except Exception as x:
        name = os.environ.get("DPF_CONNECTION", rs["connection"])
        msg = " ".join(str(x).split())
        hint = ("network policy blocks this machine's IP: ask the account admin to allow it, or run from an allowed network"
                if "390422" in msg or "not allowed to access" in msg else
                f"check the Snowflake CLI connection '{name}' (snow sql -c {name} -q \"select 1\")")
        print(f"ERROR cannot connect with '{name}': {msg[:160]}\n      -> {hint}")
        sys.exit(2)
    LIVE_RECORDER[0] = conn
    cur = conn.cursor()
    e, ok = [], []

    def suggest(sql, name):
        """Closest names Snowflake has for a NOT FOUND (column 2 of SHOW output is the name)."""
        try:
            names = [r[1] for r in cur.execute(sql).fetchall()]
        except Exception:
            return ""
        close = difflib.get_close_matches(name.upper(), [n.upper() for n in names], n=3, cutoff=0.6)
        return f"\n      -> closest: {', '.join(close)}" if close else ""

    def exists(kind, name, sql, hint="", near=None):
        try:
            found = cur.execute(sql).fetchall()
        except Exception as x:
            e.append(f"{kind} {name}: check failed ({' '.join(str(x).split())[:90]})" + (f"\n      -> {hint}" if hint else ""))
            return
        if found:
            ok.append(f"{kind} {name}")
            return
        e.append(f"{kind} {name}: NOT FOUND in Snowflake" + (f"\n      -> {hint}" if hint else "")
                 + (suggest(near, name.split(".")[-1]) if near else ""))

    def role_privileges(role):
        """Privileges on ACCOUNT held by the role directly or through roles granted to it (SHOW GRANTS lists direct grants only)."""
        seen, todo, privs = set(), [role], set()
        while todo and len(seen) < 25:
            r = todo.pop()
            if r in seen:
                continue
            seen.add(r)
            try:
                rows = cur.execute(f"show grants to role {r}").fetchall()
            except Exception:
                continue
            for g in rows:   # created_on, privilege, granted_on, name, ...
                if g[2] == "ACCOUNT":
                    privs.add(g[1])
                if g[1] == "USAGE" and g[2] == "ROLE":
                    todo.append(g[3])
        return privs

    def role_tree(role):
        """The role and every role granted to it: privileges held through any of them count."""
        seen, todo = set(), [role]
        while todo and len(seen) < 25:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            try:
                todo += [g[3] for g in cur.execute(f"show grants to role {x}").fetchall() if g[1] == "USAGE" and g[2] == "ROLE"]
            except Exception:
                pass
        return {x.upper() for x in seen}

    def given_location(key, fq, needs, tree):
        """A schema the organisation provides: it exists, and the factory role holds what the skill does in it."""
        d, sch = fq.split(".", 1)
        if d.startswith("<"):
            e.append(f"location {key}: no database to put it in\n      -> set locations.{key} to <database>.<schema> (prereqs.py)")
            return
        exists(f"location {key}", fq, f"show schemas like '{sch}' in database {d}",
               f"ask the platform team to create it (prereqs.py writes the request), or set locations.{key}",
               near=f"show schemas in database {d}")
        try:
            rows = cur.execute(f"show grants on schema {fq}").fetchall()
        except Exception:
            return   # not visible: the NOT FOUND above says so
        held = {str(g[1]).upper() for g in rows if str(g[5]).upper() in tree}
        if "OWNERSHIP" in held:
            return
        missing = [x for x in needs if x not in held]
        if missing:
            e.append(f"location {key} {fq}: factory role lacks {', '.join(missing)}\n      -> "
                     + "; ".join(f"grant {x.lower()} on schema {fq} to role {tg['factory_role']}" for x in missing))
        else:
            ok.append(f"location {key} {fq}")

    lg, tg, fc = rs["legacy"], rs["target"], rs.get("factory") or {}
    gv = rs.get("governance") or {}
    fmode = is_framework_mode(rs)
    given = provisioning(rs) == "given"
    acct, role, wh = cur.execute("select current_account(), current_role(), current_warehouse()").fetchone()
    if role != tg["factory_role"]:
        e.append(f"connection '{rs['connection']}' lands on role {role}, not the factory role {tg['factory_role']}"
                 f"\n      -> set the connection's default role, or grant {tg['factory_role']} ({BOOTSTRAP})")
    if given:   # schemas the organisation created: check each one the skill will use, and the role's privileges on it
        tree = role_tree(tg["factory_role"])
        areas = ("factory",) if fmode else ("factory", "central", "domain")
        central_policies = all((gv.get("use") or {}).get(k) for k in ("masking_policy", "row_access_policy", "pii_tag"))
        for key, area, fq, _, needs in locations(rs, fw or {}, areas):
            if (fmode and key not in ("run",)) or (key == "governance" and (central_policies or governance_mode(rs) != "apply")):
                continue
            given_location(key, fq, needs, tree)
    else:
        for s in (("RUN",) if fmode else ("RUN", "DBT")):
            exists("factory schema", f"{fc['database']}.{s}", f"show schemas like '{s}' in database {fc['database']}",
                   f"run {BOOTSTRAP} once as an admin")
    po = project_object(fw or {}, rs)
    if not fmode and po and po.count(".") == 2:
        pd, ps, _ = po.split(".")
        exists("dbt project schema", f"{pd}.{ps}", f"show schemas like '{ps}' in database {pd}", f"ask for it: {BOOTSTRAP}")
    elif not fmode:
        e.append("framework.central.project_object is not set: <database>.<schema>.<name> of the estate's one dbt project")
    # Snowflake's records of the estate: the evidence recipes 9-15 depend on
    for v in ACCOUNT_USAGE_VIEWS:
        exists("account usage", f"SNOWFLAKE.ACCOUNT_USAGE.{v}", f"select 1 from snowflake.account_usage.{v.lower()} limit 1",
               f"grant the factory role IMPORTED PRIVILEGES on database SNOWFLAKE (or the GOVERNANCE_VIEWER and USAGE_VIEWER database roles)")
    db = lg["database"]
    for s in lg["consumer_schemas"] + lg["landing_schemas"]:
        exists("schema", f"{db}.{s}", f"show schemas like '{s}' in database {db}",
               "the legacy estate must be readable by the factory role (grant usage / select)", near=f"show schemas in database {db}")
    for v in (rs.get("scope") or {}).get("views", []):
        s, n = v.split(".")
        exists("scoped view", f"{db}.{v}", f"show views like '{n}' in schema {db}.{s}", "fix runspec.scope.views",
               near=f"show views in schema {db}.{s}")
    batch_whs = []
    if prof:
        for r in PROFILE_ROLES:
            spec = prof.get("roles", {}).get(r)
            if not spec or not spec.get("object"):
                continue
            d, s, t = spec["object"].split(".")
            want = {c for c in spec.get("columns", {}).values() if c}
            try:
                have = {x[0] for x in cur.execute(f"select column_name from {d}.information_schema.columns "
                                                  "where table_schema = %s and table_name = %s", (s, t)).fetchall()}
                cur.execute(f"select count(*) from {d}.{s}.{t}").fetchone()   # readable by the factory role
            except Exception as x:
                e.append(f"estate {r} {spec['object']}: not readable ({' '.join(str(x).split())[:90]})")
                continue
            if not have:
                e.append(f"estate {r} {spec['object']}: NOT FOUND in Snowflake")
            elif want - have:
                e.append(f"estate {r} {spec['object']}: missing columns {sorted(want - have)}")
            else:
                ok.append(f"estate {r} {spec['object']} ({len(want)} columns)")
        bi = prof.get("batch_identity", {})
        for u in bi.get("service_users", []):
            exists("service user", u, f"show users like '{u}'")
        if bi.get("session_schema"):
            d, s = bi["session_schema"].split(".")
            exists("schema", bi["session_schema"], f"show schemas like '{s}' in database {d}")
        batch_whs = bi.get("warehouses", [])
    for w in [lg["consumer_warehouse"], *batch_whs, *([] if fmode else [tg["warehouse"]]), tg["factory_warehouse"]]:
        exists("warehouse", w, f"show warehouses like '{w}'", near="show warehouses")
    if fmode:
        return e, ok, (acct, role, wh)
    _, consumed = shared_for(fw or {}, framework_product(rs))
    cdb, csch, _ = central_location(fw or {}, rs)
    if cdb and not given:
        exists("central database", cdb, f"show databases like '{cdb}'",
               f"create it for the central project ({BOOTSTRAP}), or set target.central_database for a sandbox run")
    for m in consumed:
        if m.get("status") == "built" and cdb and csch:
            exists("shared BDP", f"{cdb}.{csch}.{m['name']}", f"show objects like '{m['name']}' in schema {cdb}.{csch}",
                   "the project builds it in models/bdp/shared/; or set its status to planned")
    for vol in external_volumes(rs):   # Iceberg storage: the volume exists, the role may use it, Snowflake can write to it
        exists("external volume", vol, f"show external volumes like '{vol}'",
               f"ask the administrator for USAGE on external volume {vol} (prereqs.py sql)")
        if f"external volume {vol}" not in ok:
            continue   # not visible to the role: the USAGE error above says what to ask for
        try:
            res = json.loads(cur.execute(f"select system$verify_external_volume('{vol}')").fetchone()[0])
            if res.get("success") is True:
                ok.append(f"external volume {vol} verified")
            else:
                why = " ".join(str(res.get("writeResult") or res.get("readResult") or "").split())[:120]
                e.append(f"external volume {vol}: Snowflake cannot write to it (system$verify_external_volume: {why})\n"
                         "      -> the administrator fixes the storage trust policy (the role or principal it names)")
        except Exception as x:
            e.append(f"external volume {vol}: not verifiable ({' '.join(str(x).split())[:90]})")
    lk = rs.get("lake") or {}
    if lk.get("database"):
        exists("lake database", lk["database"], f"show databases like '{lk['database']}'",
               "the factory role needs USAGE and SELECT on the lake (read-only), or remove lake: to skip the gap analysis")
        try:
            n = cur.execute(f"select count(*) from {lk['database']}.information_schema.tables "
                            "where table_schema <> 'INFORMATION_SCHEMA'").fetchone()[0]
            (ok.append(f"lake {lk['database']}: {n} tables readable") if n else
             e.append(f"lake {lk['database']}: no tables visible to the factory role\n      -> grant it USAGE on the schemas and SELECT on the tables"))
        except Exception as x:
            e.append(f"lake {lk['database']}: not readable ({' '.join(str(x).split())[:90]})")
    exists("database", tg["database"], f"show databases like '{tg['database']}'", f"run {BOOTSTRAP} once as an admin")
    for r in gv["consumer_roles"] + list(gv.get("unmask_roles") or []):
        exists("role", r, f"show roles like '{r}'", "fix governance.consumer_roles / unmask_roles", near="show roles")
    if governance_mode(rs) != "apply":   # analyse or off: nothing is created or bound, so no schema, policies or APPLY
        privs = role_privileges(tg["factory_role"])
        if "EXECUTE DATA METRIC FUNCTION" not in privs:
            ok.append("NOTE no EXECUTE DATA METRIC FUNCTION: quality stays dbt tests only (section 05 monitors skipped)")
        return e, ok, (acct, role, wh)
    gd, gs = gv["schema"].split(".")
    exists("governance schema", gv["schema"], f"show schemas like '{gs}' in database {gd}",
           f"run {BOOTSTRAP} once as an admin (it creates <factory db>.GOVERNANCE)")
    use = gv.get("use") or {}
    for k in ("masking_policy", "row_access_policy"):
        if use.get(k):
            d, s, n = use[k].split(".")
            # the factory role sees a central policy once it holds APPLY on it
            exists(k, use[k], f"show {'masking' if k == 'masking_policy' else 'row access'} policies like '{n}' in schema {d}.{s}",
                   f"{PREREQ}; or grant the factory role apply on it ({BOOTSTRAP})")
    privs = role_privileges(tg["factory_role"])
    for p, why in ROLE_PRIVILEGES.items():
        (ok if p in privs else e).append(f"privilege {p} on account ({why})" + ("" if p in privs else
                                         f": not held by {tg['factory_role']}\n      -> grant it ({BOOTSTRAP}, step 5)"))
    return e, ok, (acct, role, wh)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) == 2:
        fw_file, rs_file = args[0], resolve_runspec(args[1])
    elif len(args) == 1:
        rs_file = resolve_runspec(args[0])
        fw_file = None
    else:
        sys.exit(__doc__)
    try:
        rs = read_runspec(rs_file)
    except yaml.YAMLError as x:
        sys.exit(f"ERROR run spec {rs_file} is not valid YAML: {' '.join(str(x).split())[:200]}\n"
                 "      -> quote values that contain ': ' (e.g. subject_area: \"...\")")
    except FileNotFoundError as x:
        sys.exit(f"ERROR {x.filename} not found\n      -> the run spec's estate: names the estate file; write it with /dp-factory-central setup")
    fw_path = fw_file or framework_path(rs)
    fmode = is_framework_mode(rs)
    try:
        fw = yaml.safe_load(open(fw_path)) or {}
    except FileNotFoundError:
        if not fmode:
            sys.exit(f"ERROR framework file {fw_path} not found\n      -> draft it with /dp-factory-central framework, copy "
                     "skill/assets/framework_template.yaml there, or set runspec.framework to your framework file")
        fw = {}
    print(f"{'estate file' if fmode else 'run record'} {rs_file}")
    if fmode:
        print(f"FRAMEWORK MODE: drafts {fw_path}" + (" (exists: it will be checked and revised)" if fw else " (not drafted yet)"))
    if rs.get("test_harness"):
        print("TEST HARNESS RUN: the estate file marks the estate as a test replica (simulated clock, off-limits ground truth)")
    if rs.get("scope"):
        sc = rs["scope"]
        print(f"SCOPED RUN: {', '.join(sc.get('views', []))}" + (f"; at most {sc['max_business_dates']} business date(s)" if sc.get("max_business_dates") else ""))
    try:
        prof = load_profile(rs)
    except FileNotFoundError:
        sys.exit(f"ERROR estate profile {rs['legacy']['estate_profile']} not found\n      -> run /dp-factory-central setup to discover it "
                 "(sub-skills/aimv-estate DISCOVER), or fix the path")
    if not prof:
        print("no estate profile yet: /dp-factory-central setup discovers it (sub-skills/aimv-estate DISCOVER)")
    pr = None
    if fmode:
        try:
            pr = load_principles(rs)
        except FileNotFoundError:
            sys.exit(f"ERROR principles file {rs['principles']} not found\n      -> copy skill/assets/modelling_principles_template.yaml there, "
                     "or remove principles: to draft from the evidence and the template defaults only")
        print(f"principles: {len(pr.get('principles') or [])} from {rs['principles']}" if pr else
              "NOTE no principles file: the draft follows the evidence and the template defaults; add principles: to steer it")
    probs = validate_framework_runspec(fw, rs, prof, pr) if fmode else validate(fw, rs, prof)
    dq = pkg_path(rs["run_dir"]) / "analysis" / "dq_rules.yaml"
    if not fmode:   # Iceberg storage: every contract data_type must be one Iceberg can hold (the estate's one project)
        cdir = central_run_dir(fw or {}, rs)
        root = pkg_path(cdir) / "dbt" if cdir else None
        for y in sorted(root.glob("models/**/*.yml")) if root and root.exists() else []:
            st = storage(rs, "central" if "fdp" in y.relative_to(root).parts else "domain")   # FDP: central; BDP: domain
            if st["format"] != "iceberg":
                continue
            for m in (yaml.safe_load(y.read_text()) or {}).get("models") or []:
                for c in m.get("columns") or []:
                    for why in iceberg_type_problems(c.get("data_type"), st["iceberg_version"]):
                        probs.append(f"{y.relative_to(root)}: {m.get('name')}.{c.get('name')} data_type "
                                     f"{c.get('data_type')!r}: {why}")
    hyd = pkg_path(rs["run_dir"]) / "analysis" / "hydration"
    if not fmode and (hyd / "demand.yaml").exists():
        from hydration_gaps import validate_demand, validate_gaps, validate_map
        rd = lambda n: (yaml.safe_load(open(hyd / n)) or {}) if (hyd / n).exists() else {}   # noqa: E731
        dmd = rd("demand.yaml")
        hp = validate_demand(dmd) + validate_map(rd("column_map.yaml")) + validate_gaps(rd("gaps.yaml"), {x.get("id") for x in dmd.get("sources") or []})
        print(f"hydration: {len(dmd.get('sources') or [])} sources, {len(rd('gaps.yaml').get('gaps') or [])} gaps in {hyd}")
        probs += hp
    if not fmode and dq.exists():
        rules = yaml.safe_load(open(dq))
        print(f"dq_rules: {len((rules or {}).get('rules') or [])} rules in {dq}")
        probs += validate_dq_rules(rules)
    if "--live" in sys.argv and not probs:
        lp, ok, (acct, role, wh) = live(rs, prof, fw)
        recorded = isinstance(LIVE_RECORDER[0], Recorder)
        if recorded:
            f = sql_for_tool(pkg_path(rs["run_dir"]), "live_check", LIVE_RECORDER[0].sql,
                             "the live check: every query must return at least one row; one that returns none or fails "
                             "is a NOT FOUND or a missing privilege (fix it as the script's hint says)", rs=rs)
            print(f"live check not run here: {len(LIVE_RECORDER[0].sql)} queries written to {f}")
            lp, ok = [], []
        if recorded:
            print(f"no login from here: the SQL tool runs the live check as {rs['target']['factory_role']} "
                  f"on {rs['target']['factory_warehouse']}")
        else:
            print(f"skill connection '{rs['connection']}': account {acct}, role {role}, warehouse {wh} (this is not necessarily the chat session's connection)")
            print(f"{len(ok)} objects and privileges found in Snowflake")
        probs += lp
    for w in advisories(fw, rs):
        print("NOTE", w)
    for p in probs:
        print("ERROR", p)
    print(("estate file valid" if fmode else "framework and run record valid") if not probs else f"{len(probs)} problem(s)")
    sys.exit(1 if probs else 0)
