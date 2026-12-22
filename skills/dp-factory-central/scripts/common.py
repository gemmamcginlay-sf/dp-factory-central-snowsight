"""dp-factory helpers: find and load the run spec and its framework, connect, record decisions. Everything else is native SQL run by the agent."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import datetime as dt
import json
import os
import pathlib
import re
import sys
import warnings

import yaml

warnings.filterwarnings("ignore", category=FutureWarning)

SKILL_DIR = pathlib.Path(__file__).resolve().parents[1]   # the folder holding SKILL.md


def _home():
    """Where the estate file, framework and runs live. DPF_HOME wins. In a Snowsight workspace the skill sits in
    <workspace>/.snowflake/cortex/skills/dp-factory-central, so home is the workspace root; in a package it is <PKG>/skill."""
    if os.environ.get("DPF_HOME"):
        return pathlib.Path(os.environ["DPF_HOME"]).resolve()
    parts = SKILL_DIR.parts
    if ".snowflake" in parts:
        return pathlib.Path(*parts[:parts.index(".snowflake")])
    return SKILL_DIR.parent


PKG = _home()
# A Snowsight workspace: the skill sits under <workspace>/.snowflake/ and the workspace is not the user's home folder.
# Its sandbox does not log in to Snowflake: every query goes through the agent's SQL tool (SKILL.md, "Where it runs").
IN_WORKSPACE = ".snowflake" in SKILL_DIR.parts and PKG != pathlib.Path.home().resolve()
SECTIONS = ["01", "02", "03", "04", "05", "06"]
FRAMEWORK_SECTIONS = ["00"]   # framework mode: draft the estate's data product framework
# Four stages, each closed by one gate on its last gated section; 06 runs after the release gate as the handover page.
STAGES = [("estate", "Estate conventions", ["setup", "00"], "conventions"),
          ("design", "Understand and design", ["01", "02"], "design"),
          ("proof", "Build and prove", ["03", "04"], "proof"),
          ("release", "Release", ["05", "06"], "release")]
GATES = [g for _, _, _, g in STAGES]
GATE_SECTION = {"conventions": "00", "design": "02", "proof": "04", "release": "05"}   # the section that carries the gate
SECTION_GATE = {s: next((g for g, x in GATE_SECTION.items() if x == s), None) for s in ["00"] + SECTIONS}
STAGE_GATE = {st: g for st, _, _, g in STAGES}
# the gate names before the regrouping: old APPROVALS rows, card files and commands still resolve
GATE_ALIASES = {"framework": "conventions", "scope": "design", "design": "design", "build": "proof", "parity": "proof",
                "serve_govern": "release"}
# the old gate whose approval counts as the new one (an old scope or build approval alone does not)
GATE_OLD_APPROVAL = {"conventions": "framework", "design": "design", "proof": "parity", "release": "serve_govern"}
# gate card file names (gates/<file>); reading also accepts the old names
GATE_CARD = {g: f"{GATE_SECTION[g]}_{g}.md" for g in GATES}
GATE_OLD_CARDS = {"conventions": ["00_framework.md"], "design": ["01_scope.md"], "proof": ["03_build.md", "04_parity.md"],
                  "release": ["05_serve_govern.md"]}


def stage_of(section):
    """'02' -> 'design'; 'setup' -> 'estate'."""
    return next((st for st, _, secs, _ in STAGES if section in secs), None)


def gate_of(section):
    """The gate a section ends at: only the last gated section of a stage carries it (00, 02, 04, 05); else None."""
    return SECTION_GATE.get(section)


def canonical_gate(g):
    """A gate id, old gate name or stage id -> the gate id; None when it is none of them."""
    if g in GATES:
        return g
    return GATE_ALIASES.get(g) or STAGE_GATE.get(g)


def gate_names(gate):
    """The gate id and its old names, the id first: what evidence files and APPROVALS rows may be keyed by."""
    return [gate] + [o for o, n in GATE_ALIASES.items() if n == gate and o != gate]
# keys of the estate file that belong to the estate run itself and are not inherited by product run specs
ESTATE_ONLY = {"mode", "run_id_prefix", "product", "run_dir", "principles", "subject_area"}
RUN_RECORDS = (PKG / "runs",)   # runs/<name>/run.yaml, written by the skill at section 01
ESTATES = (PKG / "framework" / "estate.yaml",)   # written by /dp-factory-central setup
# Any other estate file or run record is used only when passed as a path, so a normal run always starts with the setup
# and section 01 questions.
FRAMEWORK_RUNSPECS = ESTATES   # the estate file is the framework run spec
DEFAULT_FRAMEWORK = PKG / "framework" / "data_product_framework.yaml"
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def estate_file():
    hits = [e for e in ESTATES if e.exists()]
    if not hits:
        sys.exit("no estate file: run /dp-factory-central setup (writes framework/estate.yaml)")
    return hits[0]


def record_path(name):
    """Where the run record of product <name> lives: runs/<name>/run.yaml."""
    return PKG / "runs" / name / "run.yaml"


def resolve_runspec(arg):
    """A path (e.g. a demo file); 'framework' (framework/estate.yaml); or a product name (runs/<name>/run.yaml).
    A product with no record yet is started at section 01 (`run_state.py new`)."""
    p = pathlib.Path(arg)
    if p.suffix in (".yaml", ".yml") or p.is_file():
        return p.resolve()
    if arg == "framework":
        return estate_file()
    rp = record_path(arg)
    if not rp.exists():
        sys.exit(f"no run for '{arg}' yet: section 01 starts it (run_state.py new --name {arg} --views <schema.view,...>)")
    return rp


def new_record(name, views, product=None, max_dates=None, framework_product=None, subject_area=None, domain=None):
    """The run record for a new product run: only the product's own choices; everything else comes from the estate file
    and its naming conventions (target.database_pattern, target.project_pattern)."""
    if not NAME.match(name):
        sys.exit(f"product name {name!r}: lower case, digits and _ only (it names runs/<name>)")
    est = yaml.safe_load(open(estate_file())) or {}
    product = product or name.upper()
    t = est.get("target") or {}
    fill = lambda pat: pat.format(PRODUCT=product, product=name)   # noqa: E731
    dom = str(domain or product).upper()
    given = {}
    for k, v in (est.get("locations") or {}).items():   # domain schemas from the estate's {DOMAIN} pattern, if any
        for key in LOCATION_ALIASES.get(k, (k,)):
            if key in LOCATIONS and LOCATIONS[key][0] == "domain" and key not in given:
                given[key] = str(v).replace("{DOMAIN}", dom).replace("{PRODUCT}", dom).upper()
    rec = {"estate": str(estate_file().relative_to(PKG)), "product": product, "run_dir": f"runs/{name}",
           "scope": {"views": list(views), **({"max_business_dates": max_dates} if max_dates else {})},
           "target": {"database": fill(t.get("database_pattern", "{PRODUCT}_DP"))}}
    # the project object is the estate's one project (framework central.project_object), never one per product
    if given:
        rec["locations"] = given
        if est.get("provisioning", "given") == "given":   # the domain's database is the one its BDP schema is in
            rec["target"]["database"] = given.get("bdp", rec["target"]["database"]).split(".")[0]
    if domain:
        rec["domain"] = dom
    if framework_product:
        rec["framework_product"] = framework_product
    if subject_area:
        rec["subject_area"] = subject_area
    return rec


def pkg_path(rel):
    """Package-relative paths in the run spec (framework, run_dir, estate_profile)."""
    p = pathlib.Path(rel)
    return p if p.is_absolute() else PKG / p


def framework_path(rs):
    return pkg_path(rs["framework"]) if rs.get("framework") else DEFAULT_FRAMEWORK


def is_framework_mode(rs):
    """A framework run spec (mode: framework) drafts the framework instead of building a product."""
    return rs.get("mode") == "framework"


def sections_for(rs):
    return FRAMEWORK_SECTIONS if is_framework_mode(rs) else SECTIONS


def merge(base, over):
    """Deep merge for run specs: dicts merge key by key, anything else (lists included) is replaced by `over`."""
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def read_runspec(path):
    """A run spec with its estate inherited: `estate: <path>` names the estate file (setup writes it); the product's own
    keys win. The estate file is also the framework run spec (mode: framework); its run-only keys are not inherited."""
    rs = yaml.safe_load(open(path)) or {}
    if rs.get("estate"):
        est = yaml.safe_load(open(pkg_path(rs["estate"]))) or {}
        rs = merge({k: v for k, v in est.items() if k not in ESTATE_ONLY}, {k: v for k, v in rs.items() if k != "estate"})
        rs["estate"] = yaml.safe_load(open(path))["estate"]
        for k in ("database_pattern", "project_pattern"):
            rs.get("target", {}).pop(k, None)
        rs.setdefault("run_id_prefix", re.sub(r"[^a-z0-9]", "", rs.get("product", "run").lower())[:10])
    gv = rs.setdefault("governance", {})
    if (rs.get("locations") or {}).get("governance"):
        gv["schema"] = str(rs["locations"]["governance"]).upper()   # one place decides: the location
    elif rs.get("factory", {}).get("database"):
        gv.setdefault("schema", f"{rs['factory']['database']}.GOVERNANCE")
    gv.setdefault("use", {})
    gv.setdefault("unmask_roles", [])
    return rs


def gov_object(rs, kind):
    """The governance object a section uses: an existing central one (governance.use.<kind>), else the one the skill
    creates in governance.schema (assets/sql/governance_objects.sql). kind: pii_tag, masking_policy, row_access_policy,
    contact_schema, classification_profile (None = native SYSTEM$CLASSIFY)."""
    gv = rs["governance"]
    if gv["use"].get(kind):
        return gv["use"][kind]
    own = {"pii_tag": "PII_TYPE", "masking_policy": "MP_PII_STRING", "row_access_policy": f"RAP_{rs.get('product', 'PRODUCT')}"}
    return None if kind == "classification_profile" else gv["schema"] if kind == "contact_schema" else f"{gv['schema']}.{own[kind]}"


def approver_role(rs):
    """One role builds, governs and approves: the factory role."""
    return rs["target"]["factory_role"]


def load(runspec, framework=None):
    rs = read_runspec(resolve_runspec(runspec))
    fp = pathlib.Path(framework) if framework else framework_path(rs)
    # in framework mode the framework is the output, so it may not exist yet
    fw = yaml.safe_load(open(fp)) if fp.exists() or not is_framework_mode(rs) else {}
    run_dir = pkg_path(rs["run_dir"])
    for d in ("analysis", "design", "gates", "gates/details", "build", "semantic", "governance"):
        (run_dir / d).mkdir(parents=True, exist_ok=True)
    return rs, fw, run_dir


def approvals_table(rs):
    """<run location>.APPROVALS (default <factory.database>.RUN.APPROVALS)."""
    return f"{location(rs, None, 'run')}.APPROVALS"


# Every schema the skill builds in or writes to. Each resolves to <database>.<schema>: the estate file's or run record's
# `locations:` entry when set (schemas the organisation provides), else the default under the database named in the
# estate file, framework or run record. `privileges` are what the factory role needs on that schema when it does not
# own it (provisioning: given). dp-factory-central builds ONE dbt project per estate: area central is set once per
# estate (the project object, FDP, test audit); area domain is set once per domain (BDP, use case, facade, semantic),
# so each domain's schemas can still be granted to that domain. Shared BDPs are the domain SHARED.
LOCATIONS = {
    "run":        ("factory", "RUN", "gate approvals and the evidence tables behind every card and report",
                   ["USAGE", "CREATE TABLE"]),
    "governance": ("factory", "GOVERNANCE", "the domain's tags, masking and row access policies and entitlement table "
                   "(governance.mode apply only, and not when governance.use names central ones)",
                   ["USAGE", "CREATE TAG", "CREATE MASKING POLICY", "CREATE ROW ACCESS POLICY", "CREATE TABLE"]),
    "dbt":        ("central", "DBT", "the estate's one dbt project object", ["USAGE", "CREATE DBT PROJECT"]),
    "fdp":        ("central", "FDP", "foundational models: one per source, fixes the delivery; shared by every domain",
                   ["USAGE", "CREATE TABLE", "CREATE VIEW"]),
    "audit":      ("central", "DBT_TEST__AUDIT", "failing test rows of the project", ["USAGE", "CREATE TABLE"]),
    "bdp":        ("domain", "BDP", "business data products reports read (domain SHARED: the BDPs every domain "
                   "reads), with row access", ["USAGE", "CREATE TABLE", "CREATE VIEW"]),
    "uc":         ("domain", "UC", "use-case models (optional)", ["USAGE", "CREATE VIEW"]),
    "facade":     ("domain", "FACADE_STAGE", "legacy-shape views for parity tests only", ["USAGE", "CREATE VIEW"]),
    "semantic":   ("domain", "SEMANTIC", "the semantic view and Cortex Agent",
                   ["USAGE", "CREATE SEMANTIC VIEW", "CREATE AGENT"]),
}
# dp-factory names, still read: the two dbt schemas and the two audit schemas are one each here
LOCATION_ALIASES = {"central_dbt": ("dbt",), "domain_dbt": ("dbt",), "central_audit": ("audit",),
                    "domain_audit": ("audit",), "product_audit": ("audit",)}
# dp-factory layers this skill does not have
REMOVED_LOCATIONS = {"edp": "dp-factory-central has no EDP layer: sources are combined in shared BDPs",
                     "contract": "dp-factory-central has no contract views: BDPs read FDP with ref() in one project"}
SHARED_DOMAIN = "SHARED"
AREAS = ("factory", "central", "domain")
OPTIONAL_PRIVILEGES = {"run": ["CREATE TASK"]}   # only for the optional parallel run (section 04)


def provisioning(rs):
    """given (default): an administrator provides the role, warehouses, databases, schemas and grants before the skill
    runs (prereqs.py writes the request); the skill creates none of them. skill: kept for estates whose factory role
    owns its databases (assets/bootstrap/factory.sql, also run by an administrator); dbt may then create missing schemas."""
    return rs.get("provisioning") or "given"


GOVERNANCE_MODES = {
    "apply": "classify, then create (or reuse) and bind tags, masking and row access, set contacts, prove what each "
             "consumer role sees",
    "analyse": "classify read-only and propose the audience column, entitlements and policy bodies as files to review; "
               "nothing is created, tagged or bound",
    "off": "no classification, tags or policies: every column is treated as sensitive, so no row values are ever shown"}


def governance_mode(rs):
    """governance.mode: apply | analyse (default) | off. Only apply creates or binds anything."""
    return ((rs.get("governance") or {}).get("mode") or "analyse").lower()


def domain_name(rs):
    """The domain a run builds for: the run record's `domain`, else its product. Names the domain's schemas ({DOMAIN})."""
    return str(rs.get("domain") or rs.get("product") or "DOMAIN").upper()


def given_location(rs, key):
    """The explicit locations entry for a key, read through the dp-factory names (central_dbt, domain_audit, ...)."""
    locs = rs.get("locations") or {}
    if locs.get(key):
        return locs[key]
    return next((locs[old] for old, new in LOCATION_ALIASES.items() if key in new and locs.get(old)), None)


STORAGE_FORMATS = ("native", "iceberg")


def storage(rs, area):
    """How the area's physical tables are built (estate file `storage:`): {format, external_volume, iceberg_version}.
    `storage: {format: iceberg, external_volume: X}` applies to both areas; `storage: {central: {...}, domain: {...}}`
    sets them apart (central: the FDP models; domain: the BDP models, shared ones included). native (default): standard Snowflake tables. iceberg: Snowflake-managed Iceberg (Snowflake is the
    catalog) on the named external volume. Views are views either way."""
    st = rs.get("storage") or {}
    s = st.get(area) if isinstance(st.get(area), dict) else st
    fmt = str((s or {}).get("format") or "native").lower()
    return {"format": fmt, "external_volume": (s or {}).get("external_volume"),
            "iceberg_version": int((s or {}).get("iceberg_version") or 2)}


def external_volumes(rs):
    """The external volumes the run writes to (Iceberg areas only)."""
    return sorted({storage(rs, a)["external_volume"] for a in ("central", "domain")
                   if storage(rs, a)["format"] == "iceberg" and storage(rs, a)["external_volume"]})


def area_database(rs, fw, area):
    if area == "factory":
        return (rs.get("factory") or {}).get("database")
    if area == "central":
        return (rs.get("target") or {}).get("central_database") or ((fw or {}).get("central") or {}).get("database")
    return (rs.get("target") or {}).get("database")


def location(rs, fw, key, domain=None):
    """<DATABASE>.<SCHEMA> for a location key (LOCATIONS). An explicit `locations.<key>` wins; `{DOMAIN}` in it (or the
    older `{PRODUCT}`) is the domain name (SHARED for shared BDPs). Otherwise the default schema in the area's
    database (shared BDPs: the central database); the dbt schema defaults to <factory db>.DBT; governance falls back to
    governance.schema."""
    key = LOCATION_ALIASES.get(key, (key,))[-1] if key in LOCATION_ALIASES else key
    if key in REMOVED_LOCATIONS:
        sys.exit(f"location {key!r}: {REMOVED_LOCATIONS[key]}")
    if key not in LOCATIONS:
        sys.exit(f"unknown location {key!r}: one of {sorted(LOCATIONS)}")
    area, default, _, _ = LOCATIONS[key]
    v = given_location(rs, key)
    if key == "bdp" and (domain or "").upper() == SHARED_DOMAIN and (rs.get("locations") or {}).get("bdp_shared"):
        return str(rs["locations"]["bdp_shared"]).upper()   # the shared BDP schema, named on its own
    if v:
        d = (domain or domain_name(rs)).upper()
        return str(v).replace("{DOMAIN}", d).replace("{PRODUCT}", d).upper()
    if key == "governance" and (rs.get("governance") or {}).get("schema"):
        return str(rs["governance"]["schema"]).upper()
    if key == "bdp" and (domain or "").upper() == SHARED_DOMAIN:   # shared BDPs default to the central database
        area = "central"
    db = area_database(rs, fw, "factory" if key == "dbt" else area)
    if not db:
        return f"<{area} database>.{default}"
    return f"{db}.{default}".upper()


def locations(rs, fw, areas=AREAS):
    """[(key, area, 'DB.SCHEMA', holds, privileges)] for the areas asked, in catalogue order."""
    return [(k, a, location(rs, fw, k), holds, privs)
            for k, (a, _, holds, privs) in LOCATIONS.items() if a in areas]


class NoConnection(Exception):
    """No way for a script to log in (e.g. a Snowsight workspace): the script writes its SQL for the agent's SQL tool."""


SPCS_TOKEN = pathlib.Path("/snowflake/session/token")


def connect(rs, role=None, warehouse=None):
    """A session as the factory role: the named Snowflake CLI connection (connections.toml), else a Snowflake-issued
    session token when the process runs inside Snowflake, else NoConnection. DPF_SQL_TOOL=1 forces NoConnection."""
    if os.environ.get("DPF_SQL_TOOL"):
        raise NoConnection("DPF_SQL_TOOL is set")
    if IN_WORKSPACE and not os.environ.get("DPF_ALLOW_LOGIN"):
        raise NoConnection("a workspace sandbox: queries run through the SQL tool")
    try:
        import snowflake.connector
    except ImportError as x:
        raise NoConnection("snowflake-connector-python is not installed") from x
    name = os.environ.get("DPF_CONNECTION", rs.get("connection"))
    toml = pathlib.Path(os.environ.get("SNOWFLAKE_HOME", pathlib.Path.home() / ".snowflake")) / "connections.toml"
    try:
        if name and toml.exists():
            conn = snowflake.connector.connect(connection_name=name)
        elif SPCS_TOKEN.exists() and os.environ.get("SNOWFLAKE_ACCOUNT"):
            conn = snowflake.connector.connect(host=os.environ.get("SNOWFLAKE_HOST"), account=os.environ["SNOWFLAKE_ACCOUNT"],
                                               authenticator="oauth", token=SPCS_TOKEN.read_text().strip())
        else:
            raise NoConnection("no connections.toml and no Snowflake session token")
    except NoConnection:
        raise
    except Exception as x:
        if not toml.exists():
            raise NoConnection(" ".join(str(x).split())[:160]) from x
        raise
    cur = conn.cursor()
    cur.execute(f"use role {role or rs['target']['factory_role']}")
    cur.execute("use secondary roles none")   # policies use IS_ROLE_IN_SESSION: one role per session
    cur.execute(f"use warehouse {warehouse or rs['target']['factory_warehouse']}")
    return conn


def sql_for_tool(run, name, statements, why, role=None, warehouse=None, rs=None):
    """With no connection: write <RUN>/sql/<name>.sql for the agent to run with its SQL tool, and say so."""
    d = pathlib.Path(run) / "sql"
    d.mkdir(parents=True, exist_ok=True)
    head = [f"-- dp-factory: {why}", "-- Written because this script cannot log in here: run it with the SQL tool, statement by statement."]
    if rs:
        head += [f"use role {role or rs['target']['factory_role']};", "use secondary roles none;",
                 f"use warehouse {warehouse or rs['target']['factory_warehouse']};"]
    p = d / f"{name}.sql"
    p.write_text("\n".join(head + [s.rstrip().rstrip(";") + ";" for s in statements]) + "\n")
    print(f"SQL TOOL: run {p} with the SQL tool ({why})")
    return p


def _lit(v):
    return "'" + str(v).replace("'", "''") + "'"


def clear_result_sql(rs, run_id, result_id):
    """The statement BEFORE an analysis query: removes this run's earlier rows of the result, so a re-run keeps only the
    latest and the save after the query still reads it with last_query_id(-1)."""
    return f"delete from {location(rs, None, 'run')}.ANALYSIS_RESULTS where run_id = {_lit(run_id)} and result_id = {_lit(result_id)}"


def save_result_sql(rs, run_id, result_id, section, purpose, sql_file, back=1):
    """The statement after an analysis query: every row of its result into RUN.ANALYSIS_RESULTS, with the query id
    (references/evidence.md "Saving a result"). back: how many statements ago the query ran. Put clear_result_sql before
    the query (not here: a delete between the query and this insert would move last_query_id)."""
    runloc = location(rs, None, "run")
    q = _lit
    return (f"insert into {runloc}.ANALYSIS_RESULTS (run_id, result_id, section, purpose, sql_file, seq, row_data, query_id) "
            f"select {q(run_id)}, {q(result_id)}, {q(section)}, {q(purpose)}, {q(sql_file)}, row_number() over (order by 1), "
            f"object_construct_keep_null(*), last_query_id(-{back}) from table(result_scan(last_query_id(-{back})))")


def save_error_sql(rs, run_id, result_id, section, purpose, sql_file, error):
    """A query that failed is saved as one row {ERROR: message} with no query id, so the report shows the failure."""
    q, runloc, msg = _lit, location(rs, None, "run"), " ".join(str(error).split())[:500]
    return (f"insert into {runloc}.ANALYSIS_RESULTS (run_id, result_id, section, purpose, sql_file, seq, row_data, query_id) "
            f"select {q(run_id)}, {q(result_id)}, {q(section)}, {q(purpose)}, {q(sql_file)}, 1, "
            f"object_construct('ERROR', {q(msg)}), null")


def inline(sql, params):
    """Bind %s parameters as quoted literals, for SQL written to a file instead of executed."""
    parts, params = sql.split("%s"), list(params or ())   # positional: a value holding %s is never substituted again
    out = [parts[0]]
    for i, part in enumerate(parts[1:]):
        if i < len(params):
            v = params[i]
            out.append("null" if v is None else str(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'")
        else:
            out.append("%s")
        out.append(part)
    return "".join(out)


def now():
    """UTC, with its offset: every page shows times in one zone (fmt_at)."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def fmt_at(s, date_only=False):
    """'2026-12-09T22:28:29+00:00' -> '2026-12-09 22:28 UTC'. Older naive values are machine-local time."""
    try:
        t = dt.datetime.fromisoformat(str(s))
    except ValueError:
        return str(s)[:16].replace("T", " ")
    t = (t if t.tzinfo else t.astimezone()).astimezone(dt.timezone.utc)
    return t.strftime("%Y-%m-%d") if date_only else t.strftime("%Y-%m-%d %H:%M UTC")


def write_json(path, obj):
    pathlib.Path(path).write_text(json.dumps(obj, indent=2, default=str))
