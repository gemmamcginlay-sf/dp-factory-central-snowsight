"""The customer's target logical data model (LDM): load it, match the legacy columns to it, stub dbt contracts from it and
check the build conforms to it. The estate file names it (`target_model: {source, name, version, owner}`); without it the
skill works as before. Every command WRITES SQL for the agent to run (no login of its own), like hydration_gaps.py.

  ldm.py check       --runspec R   # validate the LDM file; exit 1 on errors
  ldm.py load        --runspec R   # <PKG>/framework/ldm/load_target_ldm.sql: rows into RUN.TARGET_LDM + result ldm_loaded
  ldm.py match       --runspec R [--no-embed]
                                   # <RUN>/analysis/ldm/q_ldm_match.sql (section 02): best 3 LDM attributes per legacy
                                   # column read; results ldm_match, ldm_unsourced, ldm_unmodelled
  ldm.py contract    --runspec R --entity E [--model M]
                                   # <RUN>/design/ldm_contracts/<M>.yml: dbt model stub from the LDM, for the build to merge
  ldm.py conformance --runspec R   # <RUN>/evidence/e16_ldm_conformance.sql (section 04): LDM vs built dbt YAML, result
                                   # ldm_conformance

The LDM file: assets/target_ldm_template.csv (synonyms ';'-separated), the same as YAML (entities: [{name, description,
attributes: [...]}]) or .xlsx (needs openpyxl). A table source (DB.SCHEMA.TABLE with the template's columns) is loaded by
insert ... select; check, contract and conformance need the file.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import csv
import difflib
import json
import pathlib
import re
import sys

import yaml

from common import IDENT, PKG, load, location, pkg_path

FQN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")
SUFFIXES = (".csv", ".xlsx", ".yaml", ".yml")
COLUMNS = ["entity", "entity_description", "attribute", "attribute_description", "data_type", "is_key", "key_type",
           "references_entity", "references_attribute", "nullable", "domain", "owner", "classification", "synonyms"]
TRUE, FALSE = {"true", "t", "yes", "y", "1"}, {"false", "f", "no", "n", "0"}
# logical or Snowflake type -> category; the category is what match and conformance compare
TYPES = [("text", r"(var)?char(acter)?( varying)?|string|text|nvarchar|nchar"),
         ("number", r"number|numeric|decimal|dec|int|integer|bigint|smallint|tinyint|byteint|float[48]?|double( precision)?|real|money|amount"),
         ("date", r"date"),
         ("timestamp", r"datetime|timestamp(_ntz|_ltz|_tz)?|timestamp with(out)? (local )?time zone"),
         ("time", r"time"),
         ("boolean", r"bool(ean)?|flag"),
         ("semi", r"variant|object|array|json"),
         ("binary", r"binary|varbinary")]
TYPE_RE = re.compile(r"^\s*([a-z_ ]+?)\s*(\(\s*\d+\s*(,\s*\d+\s*)?\))?\s*$", re.I)
SF_TYPE = {"string": "varchar", "text": "varchar", "decimal": "number", "numeric": "number", "dec": "number", "money": "number(18,2)",
           "amount": "number(18,2)", "integer": "number(38,0)", "int": "number(38,0)", "bigint": "number(38,0)", "bool": "boolean",
           "flag": "boolean", "datetime": "timestamp_ntz", "timestamp": "timestamp_ntz", "json": "variant"}
EMBED_MODEL = "snowflake-arctic-embed-m-v1.5"
# match score = weighted name, meaning, synonym and type evidence (0..1); a synonym hit scores at least SYNONYM_FLOOR
WEIGHTS = {"name": 0.35, "semantic": 0.40, "synonym": 0.15, "type": 0.10}
SEMANTIC_FLOOR = 0.6     # cosine below this counts as 0: unrelated short texts already score ~0.6 with this model
SYNONYM_FLOOR = 0.90
T_MATCH, T_CONFIRM, T_MARGIN = 0.70, 0.52, 0.05
LEGACY_PREFIX = r"^[A-Z]{1,3}[0-9]{1,3}_"   # report-layout codes: AD11_, MI03_, B01_


def _q(v):
    return "null" if v is None or v == "" else "'" + str(v).replace("'", "''") + "'"


def _b(v):
    return "null" if v is None else "true" if v else "false"


# ---------- the LDM file ----------

def target_model(rs):
    tm = rs.get("target_model")
    if not tm:
        sys.exit("no target_model: in the estate file (target_model: {source, name, version, owner}); the skill runs without it")
    return tm


def is_table_source(src):
    return bool(FQN.match(str(src))) and pathlib.Path(str(src)).suffix.lower() not in SUFFIXES


def _bool(v):
    if v is None or str(v).strip() == "":
        return None
    s = str(v).strip().lower()
    return True if s in TRUE else False if s in FALSE else str(v)   # anything else is kept, and check reports it


def _syn(v):
    if v is None or v == "":
        return []
    items = v if isinstance(v, list) else str(v).split(";")
    return [str(s).strip() for s in items if str(s).strip()]


def _row(d, src, tm):
    r = {c: (None if d.get(c) is None or str(d.get(c)).strip() == "" else str(d.get(c)).strip()) for c in COLUMNS}
    r["is_key"], r["nullable"], r["synonyms"] = _bool(d.get("is_key")), _bool(d.get("nullable")), _syn(d.get("synonyms"))
    if r["key_type"]:
        r["key_type"] = r["key_type"].upper()
    r["owner"] = r["owner"] or tm.get("owner")
    r["source_file"] = src
    if d.get(None):   # csv.DictReader: fields beyond the header
        r["_extra"] = len(d[None])
    return r


def read_ldm(rs):
    """[row dict] from the LDM file named by target_model.source."""
    tm = target_model(rs)
    src = str(tm.get("source") or "")
    if is_table_source(src):
        sys.exit(f"target_model.source {src} is a table: check, contract and conformance read the file; export it as CSV "
                 "(assets/target_ldm_template.csv) or name the file it was loaded from")
    p = pkg_path(src)
    if not p.exists():
        sys.exit(f"no LDM file {p} (target_model.source)")
    ext = p.suffix.lower()
    if ext == ".csv":
        with open(p, newline="", encoding="utf-8-sig") as f:
            rows = [d for d in csv.DictReader(f) if any((v or "").strip() for v in d.values())]
    elif ext in (".yaml", ".yml"):
        doc = yaml.safe_load(p.read_text()) or {}
        rows = []
        for e in doc.get("entities") or []:
            for a in e.get("attributes") or []:
                rows.append({**a, "entity": e.get("name"), "entity_description": e.get("description"),
                             "attribute": a.get("name", a.get("attribute")),
                             "attribute_description": a.get("description", a.get("attribute_description"))})
    elif ext == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            sys.exit(f"{p} is .xlsx and openpyxl is not installed: save the sheet as CSV (assets/target_ldm_template.csv)")
        ws = openpyxl.load_workbook(p, read_only=True, data_only=True).worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it)]
        rows = [dict(zip(head, v)) for v in it if any(x not in (None, "") for x in v)]
    else:
        sys.exit(f"target_model.source {src}: use .csv, .xlsx, .yaml or a table DB.SCHEMA.TABLE")
    return [_row(d, src, tm) for d in rows]


def type_category(t):
    if not t:
        return None
    m = TYPE_RE.match(str(t))
    if not m:
        return None
    base = m.group(1).strip().lower()
    return next((c for c, pat in TYPES if re.fullmatch(pat, base)), None)


def type_scale(t):
    m = re.search(r"\(\s*\d+\s*,\s*(\d+)\s*\)", str(t or ""))
    return int(m.group(1)) if m else None


def sf_type(t):
    """The Snowflake type a contract stub declares for an LDM type."""
    m = TYPE_RE.match(str(t or ""))
    if not m:
        return t
    base, args = m.group(1).strip().lower(), (m.group(2) or "").replace(" ", "")
    if base in ("decimal", "numeric", "dec", "number") and args:
        return f"number{args}"
    if base in ("string", "text", "varchar") and args:
        return f"varchar{args}"
    return SF_TYPE.get(base, base + args)


def validate_ldm(rows):
    e, seen, ents = [], set(), {}
    for i, r in enumerate(rows, 2):
        at = f"row {i} ({r.get('entity')}.{r.get('attribute')})"
        if r.get("_extra"):
            e.append(f"{at}: {r['_extra']} more field(s) than the header: quote values that hold commas, e.g. \"decimal(18,2)\"")
            continue
        if not r["entity"]:
            e.append(f"{at}: attribute with no entity")
            continue
        if not r["attribute"]:
            e.append(f"{at}: no attribute name")
            continue
        for k in ("entity", "attribute"):
            if not IDENT.match(r[k]):
                e.append(f"{at}: {k} {r[k]!r} is not a plain name (letters, digits, _)")
        key = (r["entity"].lower(), r["attribute"].lower())
        if key in seen:
            e.append(f"{at}: duplicate {r['entity']}.{r['attribute']}")
        seen.add(key)
        ents.setdefault(r["entity"].lower(), set()).add(r["attribute"].lower())
        if not r["data_type"]:
            e.append(f"{at}: no data_type")
        elif not type_category(r["data_type"]):
            e.append(f"{at}: data_type {r['data_type']!r} does not parse (e.g. string, varchar(20), decimal(18,2), date, boolean)")
        for k in ("is_key", "nullable"):
            if isinstance(r[k], str):
                e.append(f"{at}: {k} {r[k]!r} is not true/false")
        if r["key_type"] and r["key_type"] not in ("PK", "FK"):
            e.append(f"{at}: key_type {r['key_type']!r} must be PK, FK or empty")
        if r["is_key"] is True and not r["key_type"]:
            e.append(f"{at}: is_key true needs key_type PK or FK")
        if r["key_type"] == "PK" and r["is_key"] is False:
            e.append(f"{at}: key_type PK but is_key false")
    for i, r in enumerate(rows, 2):
        if r.get("key_type") == "FK" and r["entity"] and r["attribute"]:
            at = f"row {i} ({r['entity']}.{r['attribute']})"
            re_, ra = (r["references_entity"] or "").lower(), (r["references_attribute"] or "").lower()
            if not re_ or not ra:
                e.append(f"{at}: FK needs references_entity and references_attribute")
            elif re_ not in ents:
                e.append(f"{at}: FK references entity {r['references_entity']} that the LDM does not define")
            elif ra not in ents[re_]:
                e.append(f"{at}: FK references {r['references_entity']}.{r['references_attribute']} that the LDM does not define")
    for ent in ents:
        if not any(r["key_type"] == "PK" for r in rows if (r["entity"] or "").lower() == ent):
            e.append(f"entity {ent}: no PK attribute (name its key: is_key true, key_type PK)")
    return e


# ---------- shared SQL pieces ----------

def run_id_of(run, default=None):
    sp = pathlib.Path(run) / "run_state.json"
    if sp.exists():
        return json.loads(sp.read_text())["run_id"]
    if default:
        return default
    sys.exit(f"no {sp}: start the run (section 01) first")


def head_sql(rs, run_id, section, sql_file, comment):
    return [f"alter session set statement_timeout_in_seconds = 3600;",
            f"alter session set query_tag = {_q(f'dpf:{run_id}:{section}:{sql_file}')};",
            comment,
            f"use role {rs['target']['factory_role']};", "use secondary roles none;",
            f"use warehouse {rs['target']['factory_warehouse']};",
            f"set RUN_ID = {_q(run_id)};"]


def clear_sql(rs, result_id):
    return f"delete from {location(rs, None, 'run')}.ANALYSIS_RESULTS where run_id = $RUN_ID and result_id = {_q(result_id)};"


def save_sql(rs, result_id, section, purpose, sql_file):
    return (f"insert into {location(rs, None, 'run')}.ANALYSIS_RESULTS (run_id, result_id, section, purpose, sql_file, seq, row_data, query_id)\n"
            f"  select $RUN_ID, {_q(result_id)}, {_q(section)}, {_q(purpose)}, {_q(sql_file)}, row_number() over (order by 1), "
            f"object_construct_keep_null(*), last_query_id(-1) from table(result_scan(last_query_id(-1)));")


def ldm_table(rs):
    return f"{location(rs, None, 'run')}.TARGET_LDM"


def current_ldm_sql(rs, tm):
    """The current version of the model: the model_version of its latest load."""
    return (f"select * from {ldm_table(rs)} where model_name = {_q(tm['name'])}\n"
            f"  qualify model_version = first_value(model_version) over (order by loaded_at desc)")


def type_case(expr):
    whens = " ".join(f"when regexp_like(lower(trim(regexp_replace({expr}, '\\\\(.*\\\\)', ''))), {_q(pat)}) then {_q(c)}"
                     for c, pat in TYPES)
    return f"case {whens} end"


# ---------- load ----------

LDM_DIR = PKG / "framework" / "ldm"


def cmd_load(rs, run):
    tm = target_model(rs)
    src, ver = str(tm["source"]), str(tm.get("version") or "1")
    run_id = run_id_of(run, f"ldm_{tm['name']}")
    fname = "load_target_ldm.sql"
    tbl = ldm_table(rs)
    cols = ("model_name, model_version, entity, entity_description, attribute, attribute_description, data_type, is_key, "
            "key_type, references_entity, references_attribute, nullable, domain, owner, classification, synonyms, source_file, "
            "loaded_query_id")
    sql = head_sql(rs, run_id, "00", fname, f"-- dp-factory: target LDM {tm['name']} version {ver} from {src} into {tbl}.\n"
                   "-- A re-load of the same version replaces its rows; other versions stay as history (current = latest load).")
    sql.append(f"delete from {tbl} where model_name = {_q(tm['name'])} and model_version = {_q(ver)};")
    if is_table_source(src):
        sql.append(f"insert into {tbl} ({cols})\n  select {_q(tm['name'])}, {_q(ver)}, entity, entity_description, attribute, "
                   "attribute_description, data_type, is_key::boolean, upper(nullif(trim(key_type), '')), references_entity, "
                   f"references_attribute, nullable::boolean, domain, coalesce(owner, {_q(tm.get('owner'))}), classification,\n"
                   "    iff(is_array(try_parse_json(synonyms::varchar)), try_parse_json(synonyms::varchar)::array, "
                   f"split(nullif(synonyms::varchar, ''), ';')), {_q(src)}, null\n  from {src};")
        n = "the table's"
    else:
        rows = read_ldm(rs)
        probs = validate_ldm(rows)
        if probs:
            print("\n".join("ERROR " + p for p in probs))
            sys.exit(f"{len(probs)} problem(s) in {src}: fix them (ldm.py check) before the load")
        vals = []
        for r in rows:
            syn = "array_construct(" + ", ".join(_q(s) for s in r["synonyms"]) + ")"
            vals.append(f"  select {_q(tm['name'])}, {_q(ver)}, {_q(r['entity'])}, {_q(r['entity_description'])}, {_q(r['attribute'])}, "
                        f"{_q(r['attribute_description'])}, {_q(r['data_type'])}, {_b(r['is_key'])}, {_q(r['key_type'])}, "
                        f"{_q(r['references_entity'])}, {_q(r['references_attribute'])}, {_b(r['nullable'])}, {_q(r['domain'])}, "
                        f"{_q(r['owner'])}, {_q(r['classification'])}, {syn}, {_q(src)}, null")
        # insert ... select: array_construct is not allowed in a VALUES clause
        sql.append(f"insert into {tbl} ({cols})\n" + "\n  union all\n".join(vals) + ";")
        n = str(len(rows))
    sql.append(f"update {tbl} set loaded_query_id = last_query_id(-1) where model_name = {_q(tm['name'])} "
               f"and model_version = {_q(ver)} and loaded_query_id is null;")
    sql.append(clear_sql(rs, "ldm_loaded"))
    sql.append(f"select model_name, model_version, any_value(source_file) source_file, count(distinct entity) entities, count(*) attributes,\n"
               f"  count_if(key_type = 'PK') pk_attributes, count_if(key_type = 'FK') fk_attributes, max(loaded_at) loaded_at, "
               f"any_value(loaded_query_id) loaded_query_id\n  from {tbl} where model_name = {_q(tm['name'])} and model_version = {_q(ver)} "
               "group by 1, 2;")
    sql.append(save_sql(rs, "ldm_loaded", "00", f"target LDM {tm['name']} {ver} loaded", fname))
    LDM_DIR.mkdir(parents=True, exist_ok=True)
    out = LDM_DIR / fname
    out.write_text("\n".join(sql) + "\n")
    print(f"wrote {out} ({n} attributes of {tm['name']} {ver}): run it with the SQL tool")
    return out


# ---------- match ----------

def legacy_from_mapping(run):
    """{legacy column: (target model, target columns, description)} from design/mapping.yaml. The target a legacy column
    feeds alone comes first (a key built from two legacy columns says little about either)."""
    p = pathlib.Path(run) / "design" / "mapping.yaml"
    if not p.exists():
        return {}
    m = yaml.safe_load(p.read_text()) or {}
    hits = {}
    for model, cols in (m.get("models") or {}).items():
        for c in cols or []:
            lgs = [str(x).upper() for x in c.get("legacy") or [] if IDENT.match(str(x))]
            for lg in lgs:
                hits.setdefault(lg, []).append((len(lgs), model, c.get("column"), c.get("description")))
    out = {}
    for lg, hs in hits.items():
        hs = sorted(hs, key=lambda h: h[0])   # stable: mapping order within the same count
        out[lg] = [hs[0][1], list(dict.fromkeys(h[2] for h in hs if h[2])), hs[0][3]]
    return out


def scoped_views(rs):
    return [str(v).upper() for v in ((rs.get("scope") or {}).get("views") or []) if re.match(r"^[A-Za-z_][\w$]*\.[A-Za-z_][\w$]*$", str(v))]


def cmd_match(rs, run, embed=True):
    tm = target_model(rs)
    run_id = run_id_of(run)
    fname = "q_ldm_match.sql"
    runloc, legdb = location(rs, None, "run"), (rs.get("legacy") or {}).get("database")
    mp = legacy_from_mapping(run)
    views = scoped_views(rs)
    inviews = ", ".join(_q(v) for v in views) or "null"
    if mp:
        map_rows = "values\n    " + ",\n    ".join(
            f"({_q(lg)}, 'mapping.yaml', {_q(mdl)}, {_q(', '.join(cols))}, {_q((cols or [''])[0])}, {_q(d)})"
            for lg, (mdl, cols, d) in mp.items())
    else:
        map_rows = "select null column1, null column2, null column3, null column4, null column5, null column6 where false"
    norm = lambda e: f"lower(regexp_replace({e}, {_q(LEGACY_PREFIX)}, ''))"   # noqa: E731
    readable = lambda e: f"replace({e}, '_', ' ')"   # noqa: E731
    if embed:
        lvec, avec = f"ai_embed({_q(EMBED_MODEL)}, ltext)", f"ai_embed({_q(EMBED_MODEL)}, atext)"
        sem = f"greatest(0, (vector_cosine_similarity(l.lvec, a.avec) - {SEMANTIC_FLOOR}) / (1 - {SEMANTIC_FLOOR}))"
        w = WEIGHTS
    else:
        lvec = avec = "null"
        sem = "0"
        s = WEIGHTS["name"] + WEIGHTS["synonym"] + WEIGHTS["type"]
        w = {"name": WEIGHTS["name"] / s, "semantic": 0, "synonym": WEIGHTS["synonym"] / s, "type": WEIGHTS["type"] / s}
    sql = head_sql(rs, run_id, "02", fname,
                   f"-- dp-factory section 02: legacy columns read -> target LDM {tm['name']} (current version in {ldm_table(rs)}).\n"
                   f"-- Legacy columns, the first source with rows: {runloc}.COLUMN_LINEAGE for this run; else design/mapping.yaml "
                   f"({len(mp)} columns, inlined below{'' if mp else ': none here'}); else the columns of the scoped views "
                   f"({', '.join(views) or 'none'}) in {legdb}.INFORMATION_SCHEMA. Column legacy_source says which was used.\n"
                   f"-- Score = {w['name']:.2f} name (JAROWINKLER_SIMILARITY, report codes like AD11_ stripped, best of legacy and target "
                   f"column name) + {w['semantic']:.2f} meaning ({'AI_EMBED ' + EMBED_MODEL + ' + VECTOR_COSINE_SIMILARITY, rescaled from ' + str(SEMANTIC_FLOOR) if embed else 'off: --no-embed'}) "
                   f"+ {w['synonym']:.2f} synonym hit + {w['type']:.2f} type category; a synonym hit scores at least {SYNONYM_FLOOR}.\n"
                   f"-- Verdict of the top match: MATCH >= {T_MATCH} and {T_MARGIN} ahead of the next, CONFIRM >= {T_CONFIRM}, else NONE.\n"
                   "-- AI_EMBED needs SNOWFLAKE.CORTEX_USER (or CORTEX_EMBED_USER); without it write the file again with --no-embed.")
    sql.append(f"use schema {runloc};   -- LDM_CURRENT and LDM_MATCH are temporary tables of this session")
    sql.append(f"create or replace temporary table LDM_CURRENT as\n{current_ldm_sql(rs, tm)};")
    sql.append(f"""create or replace temporary table LDM_MATCH as
with lin as (
  select legacy_column, 'COLUMN_LINEAGE' legacy_source, any_value(target_table) target_table,
         listagg(distinct target_column, ', ') target_column, any_value(target_column) first_target,
         any_value(coalesce(rule_now_in_words, today_in_words)) descr, any_value(read_by) read_by
  from {runloc}.COLUMN_LINEAGE where run_id = $RUN_ID and legacy_column is not null group by 1),
map as (
  select column1 legacy_column, column2 legacy_source, column3 target_table, column4 target_column, column5 first_target,
         column6 descr, 'design/mapping.yaml (all mapped columns are read)' read_by
  from ({map_rows})),
sch as (
  select column_name legacy_column, 'information_schema' legacy_source, any_value(table_schema || '.' || table_name) target_table,
         null target_column, null first_target, any_value(comment) descr, null read_by
  from {legdb}.information_schema.columns where table_schema || '.' || table_name in ({inviews}) group by 1),
legacy as (
  select * from lin
  union all select * from map where not exists (select 1 from lin)
  union all select * from sch where not exists (select 1 from lin) and not exists (select 1 from map)),
ltype as (
  select column_name, any_value(data_type) data_type from {legdb}.information_schema.columns
  where table_schema || '.' || table_name in ({inviews}) group by 1),
l0 as (
  select g.*, t.data_type legacy_type, {norm('g.legacy_column')} lname, lower(coalesce(g.first_target, '')) tname,
         {readable(norm('g.legacy_column'))} || ': ' || coalesce(g.descr, '') || coalesce(' (' || {readable('lower(g.first_target)')} || ')', '') ltext
  from legacy g left join ltype t on t.column_name = g.legacy_column),
l as (select l0.*, {lvec} lvec from l0),
a0 as (
  select entity, attribute, data_type, lower(attribute) aname,
         transform(coalesce(synonyms, []), s varchar -> lower(s)) syn,
         {readable('entity')} || ' ' || {readable('attribute')} || ': ' || coalesce(attribute_description, '') atext
  from LDM_CURRENT),
a as (select a0.*, {avec} avec from a0),
p as (
  select l.legacy_source, l.legacy_column, l.read_by, l.target_table, l.target_column, l.legacy_type, l.ltext legacy_text,
         a.entity, a.attribute, a.data_type ldm_type,
         round(greatest(jarowinkler_similarity(l.lname, a.aname), iff(l.tname = '', 0, jarowinkler_similarity(l.tname, a.aname))) / 100, 3) name_score,
         round({sem}, 3) semantic_score,
         array_contains(l.lname::variant, a.syn) or array_contains(l.tname::variant, a.syn)
           or array_contains(lower(l.legacy_column)::variant, a.syn) synonym_hit,
         iff(l.legacy_type is null or a.data_type is null, 0.5,
             iff(({type_case('l.legacy_type')}) = ({type_case('a.data_type')}), 1, 0)) type_score
  from l cross join a),
s as (
  select p.*, round(greatest({w['name']:.4f} * name_score + {w['semantic']:.4f} * semantic_score + {w['synonym']:.4f} * iff(synonym_hit, 1, 0)
                              + {w['type']:.4f} * type_score, iff(synonym_hit, {SYNONYM_FLOOR}, 0)), 3) score
  from p),
r as (
  select s.*, row_number() over (partition by legacy_column order by score desc, name_score desc, attribute) rank,
         lead(score) over (partition by legacy_column order by score desc, name_score desc, attribute) next_score
  from s)
select legacy_source, legacy_column, read_by, target_table, target_column, legacy_type, rank, entity, attribute, ldm_type,
       score, name_score, semantic_score, synonym_hit, type_score,
       iff(rank > 1, 'ALTERNATIVE',
           case when score >= {T_MATCH} and score - coalesce(next_score, 0) >= {T_MARGIN} then 'MATCH'
                when score >= {T_CONFIRM} then 'CONFIRM' else 'NONE' end) verdict,
       legacy_text
from r where rank <= 3;""")
    sql.append(clear_sql(rs, "ldm_match"))
    sql.append("select * exclude legacy_text from LDM_MATCH order by legacy_column, rank;")
    sql.append(save_sql(rs, "ldm_match", "02", f"legacy columns read matched to target LDM {tm['name']} (top 3)", fname))
    sql.append(clear_sql(rs, "ldm_unsourced"))
    sql.append("""select c.entity, c.attribute, c.data_type, c.key_type, c.nullable, c.attribute_description,
       'no legacy column read matches it (top match MATCH or CONFIRM)' gap
from LDM_CURRENT c
where lower(c.entity) in (select lower(entity) from LDM_MATCH where rank = 1 and verdict in ('MATCH', 'CONFIRM'))
  and (lower(c.entity), lower(c.attribute)) not in
      (select lower(entity), lower(attribute) from LDM_MATCH where rank = 1 and verdict in ('MATCH', 'CONFIRM'))
order by c.entity, c.attribute;""")
    sql.append(save_sql(rs, "ldm_unsourced", "02", f"LDM attributes of the product's entities with no matched source", fname))
    sql.append(clear_sql(rs, "ldm_unmodelled"))
    sql.append("""select legacy_column, legacy_source, read_by, target_table, target_column, legacy_type,
       entity best_entity, attribute best_attribute, score best_score
from LDM_MATCH where rank = 1 and verdict = 'NONE' order by legacy_column;""")
    sql.append(save_sql(rs, "ldm_unmodelled", "02", f"legacy columns read with no target LDM attribute", fname))
    sql.append("select verdict, count(*) legacy_columns from LDM_MATCH where rank = 1 group by 1 order by 1;")
    d = pathlib.Path(run) / "analysis" / "ldm"
    d.mkdir(parents=True, exist_ok=True)
    out = d / fname
    out.write_text("\n".join(sql) + "\n")
    print(f"wrote {out} (legacy columns: COLUMN_LINEAGE if it has rows for {run_id}, else {len(mp)} from mapping.yaml, "
          f"else {len(views)} scoped views): run it with the SQL tool")
    return out


# ---------- built dbt YAML ----------

def built_models(rs, fw, run):
    """{model name: {project, path, columns: {name: col dict}, meta}} from <RUN>/dbt/models/** and the central project."""
    dirs = [("domain", pathlib.Path(run) / "dbt" / "models")]
    crd = ((fw or {}).get("central") or {}).get("run_dir")
    if crd and pkg_path(crd).resolve() != pathlib.Path(run).resolve():
        dirs.append(("central", pkg_path(crd) / "dbt" / "models"))
    out = {}
    for proj, d in dirs:
        for f in sorted(d.rglob("*.yml")) + sorted(d.rglob("*.yaml")) if d.exists() else []:
            doc = yaml.safe_load(f.read_text()) or {}
            for m in doc.get("models") or []:
                if not isinstance(m, dict) or not m.get("name") or m["name"] in out:
                    continue
                cols = {str(c["name"]).lower(): c for c in m.get("columns") or [] if isinstance(c, dict) and c.get("name")}
                meta = ((m.get("config") or {}).get("meta") or m.get("meta") or {})
                out[m["name"]] = {"project": proj, "path": str(f), "columns": cols, "meta": meta}
    return out


ENTITY_PATTERNS = ["{e}", "dim_{e}", "fct_{e}", "ref_{e}", "fct_{e}_daily", "edp_{e}"]


def entity_models(run):
    p = pathlib.Path(run) / "design" / "ldm_entities.yaml"
    return {str(k).lower(): v for k, v in ((yaml.safe_load(p.read_text()) or {}) if p.exists() else {}).items()}


def model_for(entity, built, run):
    """The model implementing an entity: design/ldm_entities.yaml (written by contract), else meta.ldm_entity, else by name."""
    e = entity.lower()
    m = entity_models(run).get(e)
    if m:
        return m
    for name, b in built.items():
        if str(b["meta"].get("ldm_entity") or "").lower() == e:
            return name
    for proj in ("domain", "central"):
        for pat in ENTITY_PATTERNS:
            n = pat.format(e=e)
            if n in built and built[n]["project"] == proj:
                return n
    return None


def ref_to(model, built, here="domain"):
    b = built.get(model)
    if b and b["project"] == "central" and here == "domain":
        return f"source('central', '{model}')"
    return f"ref('{model}')"


# ---------- contract ----------

def cmd_contract(rs, fw, run, entity, model=None):
    tm = target_model(rs)
    rows = read_ldm(rs)
    probs = validate_ldm(rows)
    if probs:
        print("\n".join("ERROR " + p for p in probs))
        sys.exit("fix the LDM (ldm.py check) before stubbing a contract")
    ers = [r for r in rows if r["entity"].lower() == entity.lower()]
    if not ers:
        sys.exit(f"entity {entity} is not in the LDM ({', '.join(sorted({r['entity'] for r in rows}))})")
    built = built_models(rs, fw, run)
    model = model or model_for(entity, built, run) or entity.lower()
    if not IDENT.match(model):
        sys.exit(f"--model {model!r} is not a plain name")
    pk = [r["attribute"] for r in ers if r["key_type"] == "PK"]
    cols = []
    for r in ers:
        c = {"name": r["attribute"], "data_type": sf_type(r["data_type"]),
             "description": r["attribute_description"] or f"{r['entity']}.{r['attribute']} (no description in the LDM)"}
        meta = {k: v for k, v in (("ldm_attribute", f"{r['entity']}.{r['attribute']}"), ("classification", r["classification"]),
                                  ("domain", r["domain"]), ("synonyms", r["synonyms"] or None)) if v}
        c["meta"] = meta
        tests = []
        if r["nullable"] is False or r["key_type"] == "PK":
            tests.append("not_null")
        if r["key_type"] == "FK":
            tgt = model_for(r["references_entity"], built, run)
            if tgt:
                tests.append({"relationships": {"to": ref_to(tgt, built), "field": r["references_attribute"],
                                                "config": {"severity": "error"}}})
            else:
                meta["fk_unresolved"] = (f"{r['references_entity']}.{r['references_attribute']}: no model implements "
                                         f"{r['references_entity']} yet; add the relationships test when it is built")
        if tests:
            c["data_tests"] = tests
        cols.append(c)
    doc = {"version": 2, "models": [{
        "name": model,
        "description": (ers[0]["entity_description"] or f"{entity} (target LDM)") + f" Target LDM {tm['name']} {tm.get('version') or '1'}, entity {ers[0]['entity']}.",
        "config": {"meta": {"ldm_model": tm["name"], "ldm_version": str(tm.get("version") or "1"), "ldm_entity": ers[0]["entity"],
                            "primary_key": pk, **({"owner": ers[0]["owner"]} if ers[0]["owner"] else {})}},
        **({"data_tests": [{"dpf_unique_combination": {"columns": pk}}]} if pk else {}),
        "columns": cols}]}
    d = pathlib.Path(run) / "design" / "ldm_contracts"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{model}.yml"
    text = (f"# dp-factory: dbt model stub for LDM entity {ers[0]['entity']} ({tm['name']} {tm.get('version') or '1'}), "
            "written by ldm.py contract. The build merges it into the model's YAML.\n" + yaml.safe_dump(doc, sort_keys=False, width=140))
    out.write_text(text)
    em = pathlib.Path(run) / "design" / "ldm_entities.yaml"
    cur = (yaml.safe_load(em.read_text()) or {}) if em.exists() else {}
    cur[ers[0]["entity"]] = model
    em.write_text("# LDM entity -> the dbt model implementing it (ldm.py contract; edit to correct)\n" + yaml.safe_dump(cur, sort_keys=True))
    print(text)
    print(f"wrote {out} ({len(cols)} columns, PK {pk}) and {em}")
    return out


# ---------- conformance ----------

def _norm(n):
    return re.sub(r"_(sk|id|identifier|key|code|token)$", "", n.lower())


def similar_name(col, attr):
    """Built column and LDM attribute name the same thing: the column holds the attribute as whole _-separated words
    (sort_code / sort_code_token, closed_date / account_closed_date), the attribute is the column plus a key suffix
    (source_system_code / source_system), or the names are close once key suffixes go."""
    c, a = col.lower(), attr.lower()
    if f"_{a}_" in f"_{c}_" or _norm(a) == c or _norm(c) == a:
        return True
    return difflib.SequenceMatcher(None, _norm(c), _norm(a)).ratio() >= 0.85


def conformance_rows(rows, built, run):
    out, used = [], {}
    for ent in dict.fromkeys(r["entity"] for r in rows):
        model = model_for(ent, built, run)
        cols = (built.get(model) or {}).get("columns") or {}
        used.setdefault(model, set())
        for r in (x for x in rows if x["entity"] == ent):
            at = r["attribute"].lower()
            base = {"entity": ent, "attribute": r["attribute"], "ldm_type": r["data_type"], "model": model}
            if not model:
                out.append({**base, "column": None, "built_type": None, "status": "MISSING", "note": f"no built model implements {ent}"})
                continue
            col, how = (cols.get(at), "same name") if at in cols else (None, None)
            if col is None:
                syn = {s.lower() for s in r["synonyms"]}
                hit = [c for n, c in cols.items() if n in syn and n not in used[model]]
                if not hit:
                    hit = [c for n, c in cols.items() if n not in used[model] and n not in {x["attribute"].lower() for x in rows if x["entity"] == ent}
                           and similar_name(n, at)]
                    hit.sort(key=lambda c: len(str(c["name"])))   # the closest: fewest extra words
                if hit:
                    col, how = hit[0], "synonym" if str(hit[0]["name"]).lower() in syn else "similar name"
            if col is None:
                out.append({**base, "column": None, "built_type": None, "status": "MISSING", "note": f"no column of {model} for it"})
                continue
            cn = str(col["name"]).lower()
            used[model].add(cn)
            bt = col.get("data_type")
            c1, c2 = type_category(r["data_type"]), type_category(bt)
            if how != "same name":
                st, note = "NAME_DIFF", f"built as {col['name']} ({how})"
            elif bt and (c1 != c2 or (c1 == "number" and type_scale(r["data_type"]) is not None and type_scale(bt) is not None
                                      and type_scale(r["data_type"]) != type_scale(bt))):
                st, note = "TYPE_DIFF", f"LDM {r['data_type']} ({c1}), built {bt} ({c2})"
            elif not str(col.get("description") or "").strip():
                st, note = "DESC_MISSING", "the built column has no description"
            else:
                st, note = "CONFORMS", ("no data_type in the YAML" if not bt else "")
            out.append({**base, "column": col["name"], "built_type": bt, "status": st, "note": note})
    for model, names in used.items():
        if not model:
            continue
        for n, c in built[model]["columns"].items():
            if n not in names:
                out.append({"entity": next((r["entity"] for r in rows if model_for(r["entity"], built, run) == model), None),
                            "attribute": None, "ldm_type": None, "model": model, "column": c["name"],
                            "built_type": c.get("data_type"), "status": "EXTRA", "note": "built column with no LDM attribute"})
    return out


def cmd_conformance(rs, fw, run):
    tm = target_model(rs)
    rows = read_ldm(rs)
    run_id = run_id_of(run)
    built = built_models(rs, fw, run)
    if not built:
        sys.exit(f"no built dbt YAML under {pathlib.Path(run) / 'dbt' / 'models'}: run conformance after the build (section 03)")
    res = conformance_rows(rows, built, run)
    fname = "e16_ldm_conformance.sql"
    sql = head_sql(rs, run_id, "04", fname,
                   f"-- dp-factory section 04: target LDM {tm['name']} {tm.get('version') or '1'} ({tm['source']}, {len(rows)} attributes) "
                   f"vs the built dbt YAML ({len(built)} models: {pathlib.Path(run) / 'dbt' / 'models'} and the central project).\n"
                   "-- One row per LDM attribute and per built column of an implementing model: CONFORMS, MISSING, EXTRA, TYPE_DIFF, "
                   "NAME_DIFF, DESC_MISSING.\n-- Entity -> model: design/ldm_entities.yaml, else meta.ldm_entity, else by name "
                   f"({', '.join(p.format(e='<entity>') for p in ENTITY_PATTERNS)}).")
    sql.append(clear_sql(rs, "ldm_conformance"))
    vals = ",\n  ".join(f"({_q(x['entity'])}, {_q(x['attribute'])}, {_q(x['ldm_type'])}, {_q(x['model'])}, {_q(x['column'])}, "
                        f"{_q(x['built_type'])}, {_q(x['status'])}, {_q(x['note'])})" for x in res)
    sql.append("select column1::varchar entity, column2::varchar attribute, column3::varchar ldm_type, column4::varchar model, "
               "column5::varchar column_name,\n       column6::varchar built_type, column7::varchar status, column8::varchar note\n"
               f"from values\n  {vals};")
    sql.append(save_sql(rs, "ldm_conformance", "04", f"built models vs target LDM {tm['name']}", fname))
    sql.append(f"select row_data:STATUS::varchar status, count(*) n from {location(rs, None, 'run')}.ANALYSIS_RESULTS\n"
               f"where run_id = $RUN_ID and result_id = 'ldm_conformance' group by 1 order by 1;")
    d = pathlib.Path(run) / "evidence"
    d.mkdir(parents=True, exist_ok=True)
    out = d / fname
    out.write_text("\n".join(sql) + "\n")
    counts = {}
    for x in res:
        counts[x["status"]] = counts.get(x["status"], 0) + 1
    print(f"wrote {out}: {', '.join(f'{k} {v}' for k, v in sorted(counts.items()))}; run it with the SQL tool")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "load", "match", "contract", "conformance"])
    ap.add_argument("--runspec", required=True)
    ap.add_argument("--entity", help="contract: the LDM entity")
    ap.add_argument("--model", help="contract: the dbt model name (default: the built model implementing the entity, else the entity)")
    ap.add_argument("--no-embed", action="store_true", help="match: no Cortex embeddings (name, synonym and type evidence only)")
    a = ap.parse_args()
    rs, fw, run = load(a.runspec)
    if a.cmd == "check":
        tm = target_model(rs)
        if is_table_source(tm.get("source")):
            print(f"target_model.source {tm['source']} is a table: its rows are checked after the load (TARGET_LDM)")
            return
        rows = read_ldm(rs)
        probs = validate_ldm(rows)
        print("\n".join("ERROR " + p for p in probs) or
              f"LDM {tm['name']} valid: {len({r['entity'] for r in rows})} entities, {len(rows)} attributes, "
              f"{sum(r['key_type'] == 'PK' for r in rows)} PK, {sum(r['key_type'] == 'FK' for r in rows)} FK")
        sys.exit(1 if probs else 0)
    if a.cmd == "load":
        return cmd_load(rs, run)
    if a.cmd == "match":
        return cmd_match(rs, run, embed=not a.no_embed)
    if a.cmd == "contract":
        if not a.entity:
            sys.exit("contract needs --entity")
        return cmd_contract(rs, fw, run, a.entity, a.model)
    return cmd_conformance(rs, fw, run)


if __name__ == "__main__":
    main()
