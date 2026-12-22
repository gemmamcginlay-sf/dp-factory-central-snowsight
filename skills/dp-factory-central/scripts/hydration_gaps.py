"""The hydrated data gap analysis (section 02, part D): can the lake named in the estate file (`lake:`) feed this product?
Writes the SQL the agent runs and shows, and turns the confirmed gaps into the register and readiness statuses.
Every query file ends by saving its result rows into <factory>.RUN.LAKE_RESULTS (run id, source, kind, query id), so the
evidence is in Snowflake, never in local result files. Needs no login of its own: the column metadata is read by the
query itself, in Snowflake.

  hydration_gaps.py match    --runspec R   # <RUN>/analysis/hydration/q_match_<source>.sql: lake candidates per demanded column,
                                           # matched by value fingerprints (MinHash), from analysis/hydration/demand.yaml
  hydration_gaps.py compare  --runspec R [--scope sample|full]
                                           # q_rows_, q_history_, q_values_, q_explain_<source>.sql from the confirmed
                                           # column_map.yaml (and q_hyp_<source>.sql from hypotheses.yaml). Default
                                           # sample: three business dates and a key slice (lake.sample); full: all history
  hydration_gaps.py register --runspec R   # register.md and change_requests.md from gaps.yaml, with each source's and
                                           # the product's status; exit 1 if gaps.yaml is not valid
  hydration_gaps.py evidence --runspec R   # <RUN>/evidence/e14_lake_readiness.sql: LAKE_SOURCES computed from LAKE_RESULTS,
                                           # and LAKE_GAPS from gaps.yaml
  hydration_gaps.py check    --runspec R   # validate demand.yaml, column_map.yaml and gaps.yaml only
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import re
import sys

import json

import yaml

from common import IDENT, NAME, load, location

GAP_TYPES = {   # type -> effect it usually has; the agent states the effect of each gap
    "missing_column", "missing_rows", "missing_history", "grain_mismatch", "transformed_values",
    "renamed_column", "written_by_sas", "late_arrival", "unexplained_difference"}
EFFECTS = {"blocking", "rule", "none"}   # blocking: the lake cannot feed it; rule: it can, once the rule is applied in FDP
FIX_OWNERS = {"hydration", "central", "domain"}
STATUS = {"blocking": "BLOCKED", "rule": "READY WITH RULES", "none": "READY"}
RANK = ["READY", "READY WITH RULES", "BLOCKED"]
FQN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")
STATEMENT = re.compile(r";|\b(insert|update|delete|merge|create|drop|alter|grant|call)\b", re.I)   # in a fragment: a statement


def _q(v):
    return "null" if v is None or v == "" else "'" + str(v).replace("'", "''") + "'"


def as_list(v):
    return v if isinstance(v, list) else ([] if v in (None, "") else [v])


def hdir(run):
    d = run / "analysis" / "hydration"
    d.mkdir(parents=True, exist_ok=True)
    return d


def read(run, name, required=True):
    p = hdir(run) / name
    if not p.exists():
        if required:
            sys.exit(f"no {p}: section 02 part D writes it (references/hydration_gap_analysis.md)")
        return {}
    return yaml.safe_load(p.read_text()) or {}


def run_id_of(run):
    sp = run / "run_state.json"
    if not sp.exists():
        sys.exit(f"no {sp}: start the run (section 01) before the gap analysis")
    return json.loads(sp.read_text())["run_id"]


def session_sql(rs, run_id, sql_file):
    """The first statements of every generated file: a statement timeout (lake.timeout_seconds) and a query tag."""
    n = int((rs.get("lake") or {}).get("timeout_seconds") or 3600)
    return (f"alter session set statement_timeout_in_seconds = {n};\n"
            f"alter session set query_tag = {_q(f'dpf:{run_id}:02D:{sql_file}')};\n")


def head_sql(rs, run, comment, sql_file):
    run_id = run_id_of(run)
    return (f"{session_sql(rs, run_id, sql_file)}{comment}\nuse role {rs['target']['factory_role']};\nuse secondary roles none;\n"
            f"use warehouse {rs['target']['factory_warehouse']};\nset RUN_ID = {_q(run_id)};\n")


def save_sql(rs, sid, kind, sql_file, scope="full", kind_sql=None):
    """The statement after each analysis query: its result rows into RUN.LAKE_RESULTS, with the query id.
    The previous rows of this run, source and kind are deleted first (in clear_sql), so the latest is kept.
    kind_sql: an expression over the result row (r) that gives the kind, instead of the literal kind."""
    runloc = location(rs, None, "run")
    return (f"insert into {runloc}.LAKE_RESULTS (run_id, source, kind, scope, seq, row_data, sql_file, query_id)\n"
            f"  select $RUN_ID, {_q(sid)}, {kind_sql or _q(kind)}, {_q(scope)}, row_number() over (order by 1), r, "
            f"{_q(sql_file)}, last_query_id(-1)\n  from (select object_construct_keep_null(*) r from table(result_scan(last_query_id(-1))));\n")


def clear_sql(rs, sid, kinds, scope=None):
    runloc = location(rs, None, "run")
    ks = ", ".join(_q(k) for k in kinds)
    sc = f" and scope = {_q(scope)}" if scope else ""
    return f"delete from {runloc}.LAKE_RESULTS where run_id = $RUN_ID and source = {_q(sid)} and kind in ({ks}){sc};\n"


SAMPLE_DEFAULT = {"months_back": 6, "key_percent": 5, "min_keys": 2000}


def sample_of(rs):
    return {**SAMPLE_DEFAULT, **((rs.get("lake") or {}).get("sample") or {})}


def sample_head(rs, prof, p=None):
    """The three sampled business dates, as session variables: the latest closed date, the month-end before it, and the
    month-end lake.sample.months_back before that, each moved to the nearest date the landing table has on or before it
    (a monthly or weekly feed still samples three real dates). Chosen in Snowflake from the estate's clock."""
    sm = sample_of(rs)
    c = clock(rs, prof)
    targets = {"D_LATEST": c, "D_MONTH_END": f"last_day(add_months({c}, -1))",
               "D_BACK": f"last_day(add_months({c}, -{int(sm['months_back'])}))"}
    d = (p or {}).get("date") or {}
    keys = ""
    if p:   # a small table is compared on every key: a 5% slice of 12 currencies is none
        keys = (f"set K_ALL = (select count(distinct {key_expr(p['keys'], 'landing')}) < {int(sm['min_keys'])} "
                f"from {p['landing']} where {p.get('landing_where', 'true')});\n")
    if not (d.get("landing") and d.get("lake")):
        return keys + "".join(f"set {k} = {v};\n" for k, v in targets.items())
    return keys + "".join(f"set {k} = (select max(({d['landing']})::date) from {p['landing']} where ({d['landing']})::date <= {v});\n"
                          for k, v in targets.items())


def sample_filter(rs, key, date):
    """The same records on both sides: a key slice by hash of the normalised key (identical text, identical hash),
    and, for daily tables, the three sampled dates."""
    pct = float(sample_of(rs)["key_percent"])
    f = f"($K_ALL or mod(abs(hash({key})), 10000) < {int(round(pct * 100))})"
    if date:
        f += f" and ({date})::date in ($D_LATEST, $D_MONTH_END, $D_BACK)"
    return f


def lit(sql):
    """SQL text embedded in a scripting string literal."""
    return sql.replace("'", "''")


def lake_of(rs):
    lk = rs.get("lake") or {}
    if not lk.get("database"):
        sys.exit("the estate file names no lake (lake.database): the gap analysis is skipped; setup adds it when a lake exists")
    if not IDENT.match(lk["database"]):
        sys.exit(f"lake.database {lk['database']!r} is not a plain identifier")
    return lk


def validate_demand(d):
    e = []
    for s in d.get("sources") or []:
        sid = s.get("id", "?")
        for k in ("id", "landing", "columns", "needed_by"):
            if not s.get(k):
                e.append(f"demand[{sid}] missing {k}")
        if s.get("id") and not NAME.match(str(s["id"])):
            e.append(f"demand[{sid}] id must be lower case letters, digits and _ (it names files and SQL literals)")
        for c in s.get("columns") or []:
            if not IDENT.match(str(c)):
                e.append(f"demand[{sid}] column {c!r} is not a plain identifier")
        if s.get("landing") and not FQN.match(s["landing"]):
            e.append(f"demand[{sid}] landing {s['landing']!r} must be database.schema.table")
        for t in s.get("lake_candidates") or []:
            if not FQN.match(t):
                e.append(f"demand[{sid}] lake candidate {t!r} must be database.schema.table")
    if not d.get("sources"):
        e.append("demand: no sources (the landing tables the product's marts and views read)")
    return e


def validate_map(m):
    e = []
    for p in m.get("pairs") or []:
        pid = p.get("source", "?")
        if p.get("source") and not NAME.match(str(p["source"])):
            e.append(f"column_map[{pid}] source must be lower case letters, digits and _ (the demand.yaml id)")
        if not p.get("lake"):
            continue   # no lake counterpart: a missing_rows gap for the whole source
        for k in ("landing", "lake", "keys", "columns"):
            if not p.get(k):
                e.append(f"column_map[{pid}] missing {k}")
        for k in ("landing", "lake"):
            if p.get(k) and not FQN.match(str(p[k])):
                e.append(f"column_map[{pid}] {k} {p[k]!r} must be database.schema.table")
        # the free SQL fragments are expressions and filters only
        frags = [("landing_where", p.get("landing_where")), ("lake_where", p.get("lake_where")),
                 ("landing_latest_by", p.get("landing_latest_by"))]
        frags += [(f"{k}.{side}", (p.get(k) or {}).get(side)) for k in ("date", "version_date", "measure") for side in ("landing", "lake")]
        frags += [(f"keys.{side}", x.get(side)) for x in p.get("keys") or [] for side in ("landing", "lake")]
        frags += [(f"columns.{c.get('landing')}.{k}", c.get(k)) for c in p.get("columns") or [] for k in ("landing", "lake_expr")]
        for k, v in frags:
            if v is not None and STATEMENT.search(str(v)):
                e.append(f"column_map[{pid}] {k} is an expression or filter only: no statements")
        for c in p.get("columns") or []:
            if "landing" not in c or "lake" not in c:
                e.append(f"column_map[{pid}] each column needs landing and lake (lake: null when there is none)")
            if c.get("lake") and not IDENT.match(str(c["lake"])):
                e.append(f"column_map[{pid}].{c.get('landing')} lake {c['lake']!r} is not a plain identifier (use lake_expr)")
            if c.get("lake") and c.get("similarity") is None and not c.get("confirmed_by"):
                e.append(f"column_map[{pid}].{c.get('landing')} needs similarity (q_match) or confirmed_by (who confirmed it)")
    return e


def validate_gaps(g, demand_ids=()):
    e, seen = [], set()
    for x in g.get("gaps") or []:
        gid = x.get("id", "?")
        if gid in seen:
            e.append(f"gaps: id {gid} is used more than once")
        seen.add(gid)
        if not re.match(r"^HG-\d{2,}$", str(gid)):
            e.append(f"gaps[{gid}] id must be HG-<nn>")
        for k in ("type", "source", "landing", "evidence", "needed_by", "effect", "results"):
            if x.get(k) in (None, "", []):
                e.append(f"gaps[{gid}] missing {k}" + (": the saved results behind it, as <kind> of its source "
                                                       "(match, rows, rows_filter, history, values, explain_lookup, hypothesis, ...)" if k == "results" else ""))
        kinds = {"match_missing", "match", "rows", "rows_filter", "rows_impact", "history", "versions", "values",
                 "explain_lookup", "explain_formula", "explain_condition", "hypothesis"}
        bad = [r for r in (x.get("results") or []) if r not in kinds]
        if bad:
            e.append(f"gaps[{gid}] results {bad} are not kinds of saved result ({sorted(kinds)})")
        if x.get("type") and x["type"] not in GAP_TYPES:
            e.append(f"gaps[{gid}] type {x['type']!r} is not one of {sorted(GAP_TYPES)}")
        if x.get("effect") and x["effect"] not in EFFECTS:
            e.append(f"gaps[{gid}] effect must be one of {sorted(EFFECTS)}")
        if x.get("effect") == "rule" and not x.get("rule"):
            e.append(f"gaps[{gid}] effect rule needs rule: what FDP applies, with its coverage (e.g. 'x100: 1,180 of 1,180 rows')")
        if x.get("effect") == "blocking" and not x.get("fix"):
            e.append(f"gaps[{gid}] effect blocking needs fix: the change request (what the hydration must add or change)")
        if x.get("fix_owner") and x["fix_owner"] not in FIX_OWNERS:
            e.append(f"gaps[{gid}] fix_owner must be one of {sorted(FIX_OWNERS)}")
        if x.get("type") == "unexplained_difference" and x.get("effect") == "none":
            e.append(f"gaps[{gid}] an unexplained difference cannot have effect none: investigate it with the feed owner")
        if demand_ids and x.get("source") and x["source"] not in demand_ids:
            e.append(f"gaps[{gid}] source {x['source']!r} is not a source in demand.yaml")
    return e


AS_TEXT_SQL = ("case when data_type in ('DATE', 'TIMESTAMP_NTZ', 'TIMESTAMP_LTZ', 'TIMESTAMP_TZ') "
               "then 'to_char(\"' || column_name || '\"::date, ''YYYYMMDD'')' "
               "when data_type = 'BOOLEAN' then 'iff(\"' || column_name || '\", ''Y'', ''N'')' "
               "when data_type in ('NUMBER', 'FLOAT') then 'to_varchar(\"' || column_name || '\"::double)' "
               "else 'upper(trim(\"' || column_name || '\"::varchar))' end")   # as_text, built in SQL


def as_text(col, typ):
    """Each column as normalised text, so a renamed or retyped column still matches: dates as YYYYMMDD (the usual extract
    form), numbers without trailing zeros, booleans as Y/N."""
    q = f'"{col}"'
    if typ in ("DATE", "TIMESTAMP_NTZ", "TIMESTAMP_LTZ", "TIMESTAMP_TZ"):
        return f"to_char({q}::date, 'YYYYMMDD')"
    if typ == "BOOLEAN":
        return f"iff({q}, 'Y', 'N')"
    if typ in ("NUMBER", "FLOAT"):
        return f"to_varchar({q}::double)"
    return f"upper(trim({q}::varchar))"


TYPE_CLASS_SQL = ("case when data_type in ('NUMBER', 'FLOAT') then 'number' "
                  "when data_type in ('DATE', 'TIMESTAMP_NTZ', 'TIMESTAMP_LTZ', 'TIMESTAMP_TZ') then 'date' "
                  "when data_type = 'BOOLEAN' then 'boolean' when data_type = 'TEXT' then 'text' else data_type end")


def fingerprint_block(fqn, side, i, sm, only=None, like=None):
    """Scripting statements that read one table's columns from INFORMATION_SCHEMA and build its fingerprint CTE.
    like: the landing table and its demanded columns; a lake column is fingerprinted only when its type class is text,
    or the landing side has a text column, or a demanded column of the same class. Every column's distinct values
    are hashed when it has fewer than lake.sample.min_keys of them; otherwise only the values whose hash falls in the
    lake.sample.key_percent slice (the same values on both sides, so the similarity estimate is kept)."""
    db, sc, tb = fqn.upper().split(".")
    where = f"table_schema = {_q(sc)} and table_name = {_q(tb)} and left(column_name, 1) <> '_'"
    if only:
        where += " and column_name in (" + ", ".join(_q(c.upper()) for c in sorted(only)) + ")"
    if like:
        ldb, lsc, ltb = like[0].upper().split(".")
        mine, theirs = TYPE_CLASS_SQL.replace("data_type", "c.data_type"), TYPE_CLASS_SQL.replace("data_type", "lc.data_type")
        where += (f" and ({mine} = 'text' or exists (select 1 from {ldb}.information_schema.columns lc "
                  f"where lc.table_schema = {_q(lsc)} and lc.table_name = {_q(ltb)} and lc.column_name in ("
                  + ", ".join(_q(c.upper()) for c in sorted(like[1])) + f") and ({theirs} = 'text' or {theirs} = {mine})))")
    pct, mk = int(round(float(sm["key_percent"]) * 100)), int(sm["min_keys"])
    err = lit(f"no columns of {fqn} visible to the factory role")
    return (f"  select listagg({AS_TEXT_SQL} || ' as \"' || column_name || '\"', ', ') within group (order by ordinal_position),\n"
            f"         listagg('\"' || column_name || '\"', ', ') within group (order by ordinal_position)\n"
            f"    into :sel{i}, :unp{i}\n    from {db}.information_schema.columns c where {where};\n"
            f"  if (coalesce(sel{i}, '') = '') then\n    res := (select '{err}' as error);\n    return table(res);\n  end if;\n"
            f"  q := q || '{side}v as (select col, v, count(*) c, count(*) over (partition by col) nd "
            f"from (select ' || sel{i} || ' from {fqn}) unpivot include nulls (v for col in (' || unp{i} || ')) group by col, v), "
            f"{side} as (select ''{side}'' side, ''{fqn}'' tbl, col, "
            f"minhash(64, iff(nd < {mk} or mod(abs(hash(v)), 10000) < {pct}, v, null)) mh, any_value(nd) nd, sum(c) n "
            f"from {side}v group by col), ';\n")


def cmd_match(rs, run):
    d = read(run, "demand.yaml")
    probs = validate_demand(d)
    if probs:
        sys.exit("demand.yaml is not valid:\n  " + "\n  ".join(probs))
    lk = lake_of(rs)
    thr = lk.get("match_threshold", 0.8)
    low = lk.get("low_cardinality", 20)
    for s in d["sources"]:
        cands = s.get("lake_candidates") or []
        if not cands:
            print(f"{s['id']}: no lake candidates: a missing_rows gap for the whole source, no match query")
            continue
        sid = s["id"]
        name = f"q_match_{sid}.sql"
        db, sc, tb = s["landing"].upper().split(".")
        demanded = sorted({c.upper() for c in s["columns"]})
        dlist = ", ".join(_q(c) for c in demanded)
        n_cand = len(cands)
        sm = sample_of(rs)
        decl = " ".join(f"sel{i} varchar; unp{i} varchar;" for i in range(n_cand + 1))
        blocks = fingerprint_block(s["landing"], "td", 0, sm, only=demanded)
        blocks += "".join(fingerprint_block(t, f"lk{i}", i + 1, sm, like=(s["landing"], demanded)) for i, t in enumerate(cands))
        lake_union = " union all ".join(f"select * from lk{i}" for i in range(n_cand))
        tail = (f"lk as ({lake_union}), "
                "pairs as (select td.col landing_col, lk.tbl lake_table, lk.col lake_col, td.nd td_distinct, lk.nd lake_distinct, td.mh m "
                "from td cross join lk union all select td.col, lk.tbl, lk.col, td.nd, lk.nd, lk.mh from td cross join lk), "
                "scored as (select landing_col, lake_table, lake_col, any_value(td_distinct) td_distinct, any_value(lake_distinct) lake_distinct, "
                "round(approximate_similarity(m), 2) similarity from pairs group by 1, 2, 3) "
                "select landing_col, lake_table, lake_col, similarity, td_distinct, lake_distinct, "
                f"case when td_distinct <= {low} then ''BY KEY'' when similarity >= {thr} then ''MATCH'' "
                f"when similarity >= {thr} / 2 then ''CONFIRM'' else ''NONE'' end verdict from scored "
                "qualify row_number() over (partition by landing_col order by similarity desc, abs(td_distinct - lake_distinct)) <= 3 "
                "order by landing_col, similarity desc")
        sql = head_sql(rs, run, f"""-- {sid}: which lake column is which landing column, matched by value fingerprints (MinHash, 64 hashes).
-- Aggregates only: distinct counts and similarity, never values. Threshold {thr} (lake.match_threshold); columns with
-- <= {low} distinct values (lake.low_cardinality) are BY KEY: pair them by name and type, and decide with q_values.
-- Column names and types are read from INFORMATION_SCHEMA in Snowflake. Each result is saved to RUN.LAKE_RESULTS.
-- Lake columns of a type no demanded column can hold are left out (text holds any type). A column with fewer than
-- {int(sm['min_keys'])} distinct values (lake.sample.min_keys) is fingerprinted on all of them; a larger one on the values whose hash
-- falls in the {sm['key_percent']}% slice (lake.sample.key_percent), the same values on both sides. Distinct counts are always
-- over the whole table. A table with no visible columns is saved as kind match_error.""", name)
        sql += clear_sql(rs, sid, ["match_missing", "match", "match_error"])
        sql += f"""
-- 1. the demanded columns the landing table has (expect missing_columns empty)
select {len(demanded)} columns_demanded, count(c.column_name) columns_found,
       listagg(iff(c.column_name is null, d.value::string, null), ', ') missing_columns
from table(flatten(input => array_construct({dlist}))) d
left join {db}.information_schema.columns c
  on c.table_schema = {_q(sc)} and c.table_name = {_q(tb)} and c.column_name = d.value::string;
{save_sql(rs, sid, "match_missing", name)}
-- 2. the best three lake columns per demanded column
execute immediate $$
declare
  {decl} q varchar default 'with '; res resultset;
begin
{blocks}  q := q || '{tail}';
  res := (execute immediate :q);
  return table(res);
end;
$$;
{save_sql(rs, sid, "match", name, kind_sql="iff(r:ERROR is not null, 'match_error', 'match')")}"""
        out = hdir(run) / name
        out.write_text(sql)
        print(f"wrote {out}")


def norm(expr):
    return f"upper(trim(({expr})::varchar))"


def key_expr(keys, side):
    return " || '|' || ".join(norm(k[side]) for k in keys)


def clock(rs, prof):
    c = (prof.get("roles") or {}).get("business_date_clock") or {}
    if not c.get("object"):
        sys.exit("estate profile has no business_date_clock")
    cols = c.get("columns") or {}
    return (f"(select max({cols.get('business_date', 'BUSINESS_DATE')}) from {c['object']} "
            f"where {cols.get('status', 'STATUS')} = {_q(c.get('closed_value', 'CLOSED'))})")


def cmd_compare(rs, run, prof, scope="sample"):
    m = read(run, "column_map.yaml")
    probs = validate_map(m)
    if probs:
        sys.exit("column_map.yaml is not valid:\n  " + "\n  ".join(probs))
    hyp = read(run, "hypotheses.yaml", False)
    hprobs = validate_hypotheses(hyp, {p["source"] for p in m.get("pairs") or []}) if hyp else []
    if hprobs:
        sys.exit("hypotheses.yaml is not valid:\n  " + "\n  ".join(hprobs))
    demand = {x["id"]: x for x in (read(run, "demand.yaml", False).get("sources") or [])}
    latest = clock(rs, prof)
    runloc = location(rs, None, "run")
    for p in m.get("pairs") or []:
        sid = p["source"]
        if not p.get("lake"):
            print(f"{sid}: no lake table: record a missing_rows gap; no comparison")
            continue
        tk, lk = key_expr(p["keys"], "landing"), key_expr(p["keys"], "lake")
        dt = p.get("date") or {}
        tdd, lkd = dt.get("landing"), dt.get("lake")
        daily = bool(tdd and lkd)
        tw0, lw0 = p.get("landing_where", "true"), p.get("lake_where", "true")
        if scope == "sample":   # rows, values and the explanations run on the sample; history on the whole table
            tw = f"({tw0}) and {sample_filter(rs, tk, tdd if daily else None)}"
            lw = f"({lw0}) and {sample_filter(rs, lk, lkd if daily else None)}"
        else:
            tw, lw = tw0, lw0

        def head(kind):
            h = head_sql(rs, run, f"-- {sid}: saved to RUN.LAKE_RESULTS after each query, scope {scope} "
                                  "(references/hydration_gap_analysis.md)", f"q_{kind}_{sid}.sql")
            return h + (sample_head(rs, prof, p) if scope == "sample" else "")
        dem = demand.get(sid) or {}
        # rows: the landing rows and the lake keys are read once into temporary tables (this session only), and the
        # rows, rows_filter and rows_impact queries all read them
        tt, tl = f"{runloc}.DPF_T_{sid.upper()}", f"{runloc}.DPF_L_{sid.upper()}"
        dsel_t, dsel_l = (f"({tdd})::date d, ", f"({lkd})::date d, ") if daily else ("", "")
        cols = _cond_columns(p, dem)
        ms = p.get("measure") or {}
        csel = "".join(f", {norm(c)} as \"{c.upper()}\"" for c in cols)
        msel = f", try_to_double(({ms['landing']})::varchar) m" if ms.get("landing") else ", null::double m"
        temp = (f"-- the landing rows (keys, demanded columns, measure) and the lake keys on the compared {'dates and ' if daily else ''}slice\n"
                f"create or replace temporary table {tt} as select {dsel_t}{tk} k{csel}{msel} from {p['landing']} where {tw};\n"
                f"create or replace temporary table {tl} as select distinct {dsel_l}{lk} k from {p['lake']} where {lw};\n")
        if daily:
            rows = f"""{head('rows')}{clear_sql(rs, sid, ["rows", "rows_filter", "rows_impact"], scope)}{temp}
-- {sid}: rows only in the landing layer, only in the lake, or in both, per business date (every date)
with t as (select distinct d, k from {tt})
select coalesce(t.d, l.d) business_date, count_if(l.k is null) landing_only, count_if(t.k is null) lake_only,
       count_if(t.k is not null and l.k is not null) in_both
from t full join {tl} l on t.d = l.d and t.k = l.k
group by 1 order by 1 desc;
{save_sql(rs, sid, "rows", f"q_rows_{sid}.sql", scope)}"""
        else:
            rows = f"""{head('rows')}{clear_sql(rs, sid, ["rows", "rows_filter", "rows_impact"], scope)}{temp}
-- {sid}: keys only in the landing layer, only in the lake, or in both (the lake side has no business date)
with t as (select distinct k from {tt})
select count_if(l.k is null) landing_only, count_if(t.k is null) lake_only, count_if(t.k is not null and l.k is not null) in_both
from t full join {tl} l on t.k = l.k;
{save_sql(rs, sid, "rows", f"q_rows_{sid}.sql", scope)}"""
        # history: date range, number of dates and versions per key on each side, against the latest closed date
        def hist(side, tbl, k, d, w):
            dsel = (f"min(({d})::date)::varchar first_date, max(({d})::date)::varchar last_date, count(distinct ({d})::date) dates"
                    if d else "null first_date, null last_date, 0 dates")
            return (f"select '{side}' side, {dsel}, count(*) row_count, count(distinct {k}) keys, "
                    f"round(count(*) / nullif(count(distinct {k}), 0), 2) rows_per_key from {tbl} where {w}")
        vt = p.get("version_date") or {}
        ver = ""
        if vt.get("landing") and vt.get("lake"):
            ver = f"""
-- versions per key (history kept, or current state only)
select 'landing' side, max(v) max_versions_per_key, count_if(v > 1) keys_with_history from (select {tk} k, count(distinct ({vt['landing']})) v from {p['landing']} where {tw0} group by 1)
union all
select 'lake', max(v), count_if(v > 1) from (select {lk} k, count(distinct ({vt['lake']})) v from {p['lake']} where {lw0} group by 1);
{save_sql(rs, sid, "versions", f"q_history_{sid}.sql")}"""
        history = (f"{head('history')}-- {sid}: how far back each side goes, how many dates and versions it holds, and the latest closed business date\n"
                   f"{clear_sql(rs, sid, ['history', 'versions'])}{hist('landing', p['landing'], tk, tdd, tw0)}\nunion all\n"
                   f"{hist('lake', p['lake'], lk, lkd, lw0)}\n"
                   f"union all\nselect 'latest closed business date', {latest}::varchar, null, null, null, null, null;\n"
                   f"{save_sql(rs, sid, 'history', f'q_history_{sid}.sql')}{ver}")
        # values: every mapped column on the matched keys (and dates), classified; codes listed only for unclassified columns
        mapped = [c for c in p["columns"] if c.get("lake")]
        if mapped:
            on = "t.k = l.k" + (" and t.d = l.d" if daily else "")
            tsel = ", ".join(f"({c['landing']})::varchar c{i}" for i, c in enumerate(mapped))
            lsel = ", ".join(f"({c['lake_expr'] if c.get('lake_expr') else chr(34) + c['lake'] + chr(34)})::varchar c{i}" for i, c in enumerate(mapped))
            unions = "\n  union all ".join(
                f"select {_q(c['landing'])} landing_col, {_q(c['lake'])} lake_col, {str(bool(c.get('classified'))).lower()} classified, "
                f"tc{i} tv, lc{i} lv from j" for i, c in enumerate(mapped))
            jsel = ", ".join(f"t.c{i} tc{i}, l.c{i} lc{i}" for i in range(len(mapped)))
            part = f"({tdd})::date, {tk}" if daily else tk   # the latest version per key, and per date when daily
            latest_q = (f"\n  qualify row_number() over (partition by {part} order by {p['landing_latest_by']}) = 1"
                      if p.get("landing_latest_by") else "")
            values = f"""{head('values')}-- {sid}: each mapped column on matched keys: equal, equal once trimmed and upper-cased, a constant numeric ratio,
-- a consistent code mapping, or different. Counts only; the code mapping is listed only for unclassified columns with <= 20 codes.
{clear_sql(rs, sid, ["values"], scope)}with t as (select {dsel_t}{tk} k, {tsel} from {p['landing']} where {tw}{latest_q}),
l as (select {dsel_l}{lk} k, {lsel} from {p['lake']} where {lw}),
j as (select {jsel} from t join l on {on}),
v as (
  {unions}),
r as (select v.*, try_to_double(lv) / nullif(try_to_double(tv), 0) ratio from v),
r2 as (select r.*, median(ratio) over (partition by landing_col) med from r),
s as (select landing_col, lake_col, any_value(classified) classified, count(*) n,
        count_if(equal_null(tv, lv)) equal,
        count_if(equal_null(upper(trim(tv)), upper(trim(lv)))) equal_normalised,
        any_value(med) median_ratio,
        count_if(abs(ratio - med) <= 1e-6 * abs(med) or (tv is null and lv is null) or (try_to_double(tv) = 0 and try_to_double(lv) = 0)) at_median_ratio,
        count(distinct upper(trim(tv))) landing_codes,
        count(distinct upper(trim(lv))) lake_codes,
        count(distinct coalesce(upper(trim(tv)), '~null') || '>' || coalesce(upper(trim(lv)), '~null')) code_pairs,
        count(distinct coalesce(upper(trim(tv)), '~null')) landing_values, count(distinct coalesce(upper(trim(lv)), '~null')) lake_values,
        count_if(tv is not null and lv is null) lake_null_only, count_if(tv is null and lv is not null) landing_null_only
      from r2 group by 1, 2),
m as (select landing_col, listagg(distinct coalesce(upper(trim(tv)), 'null') || '>' || coalesce(upper(trim(lv)), 'null'), ', ') code_map
      from v group by 1)
select s.*, iff(not s.classified and s.landing_codes <= 20, m.code_map, null) code_map,
       case when s.equal = s.n then 'EQUAL' when s.equal_normalised = s.n then 'EQUAL NORMALISED'
            when s.at_median_ratio = s.n and s.median_ratio not in (0, 1) then 'RATIO ' || round(s.median_ratio, 6)
            when s.landing_values = s.code_pairs and s.lake_values = s.landing_values and s.landing_codes <= 50 then 'MAPPED'
            when s.landing_values = s.code_pairs and s.lake_values < s.landing_values and s.landing_codes <= 50 then 'COLLAPSED'   -- codes merged: information lost
            else 'DIFFERENT' end verdict
from s join m using (landing_col) order by verdict desc, landing_col;
{save_sql(rs, sid, "values", f"q_values_{sid}.sql", scope)}"""
        else:
            values = f"-- {sid}: no mapped columns\n"
        rows += rows_profile_sql(rs, p, cols, tt, tl, daily, scope)
        rows += f"drop table if exists {tt};\ndrop table if exists {tl};\n"
        explain = explain_sql(rs, run, p, dem, tk, lk, tdd, lkd, tw, lw, scope, head("explain"))
        hyps = [h for h in (hyp.get("hypotheses") or []) if h["source"] == sid]
        files = [("rows", rows), ("history", history), ("values", values), ("explain", explain)]
        if hyps:
            files.append(("hyp", hypotheses_sql(rs, p, hyps, tk, lk, tdd, lkd, tw, lw, scope, head("hyp"))))
        for kind, sql in files:
            out = hdir(run) / f"q_{kind}_{sid}.sql"
            out.write_text(sql)
            print(f"wrote {out}")


HYP_FROM = {"abinitio", "reference", "agent"}


def validate_hypotheses(h, sources=()):
    """hypotheses.yaml: each transform to test, written as SQL over the lake row (alias l) and optional joins.
    from: abinitio (an Ab Initio transform, DML or lookup), reference (a reference table), agent (read from the results)."""
    e, seen = [], set()
    for x in h.get("hypotheses") or []:
        hid = x.get("id", "?")
        if not re.match(r"^H-\d+$", str(hid)):
            e.append(f"hypotheses[{hid}] id must be H-<nn>")
        if hid in seen:
            e.append(f"hypotheses[{hid}] id is used twice")
        seen.add(hid)
        for k in ("source", "column", "expr", "from"):
            if not x.get(k):
                e.append(f"hypotheses[{hid}] missing {k}")
        if x.get("from") and x["from"] not in HYP_FROM:
            e.append(f"hypotheses[{hid}] from must be one of {sorted(HYP_FROM)}")
        if x.get("from") == "abinitio" and not x.get("ref"):
            e.append(f"hypotheses[{hid}] from abinitio needs ref: the graph and component (or transform file) it comes from")
        if sources and x.get("source") and x["source"] not in sources:
            e.append(f"hypotheses[{hid}] source {x['source']!r} is not a pair in column_map.yaml")
        if STATEMENT.search(str(x.get("expr", "")) + " " + str(x.get("join", ""))):
            e.append(f"hypotheses[{hid}] expr and join are an expression and a join only: no statements")
    return e


def _cond_columns(p, dem):
    """The landing columns a condition or filter can be on: the demanded ones, without the keys and date."""
    keys = {str(k["landing"]).upper() for k in p.get("keys") or []}
    dexpr = re.sub(r"'[^']*'", "", str((p.get("date") or {}).get("landing") or ""))   # the column names in the date expression
    date = {w.upper() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_$]*", dexpr)}
    return [c for c in (dem.get("columns") or [c["landing"] for c in p.get("columns") or []])
            if c.upper() not in keys and c.upper() not in date]


def rows_profile_sql(rs, p, cols, tt, tl, daily, scope):
    """D3b: which landing values the lake is missing (a filter in the load or the hydration), and with a measure,
    how much the missing rows are worth. Reads the temporary tables of q_rows: tt (landing rows: d, k, the
    demanded columns normalised, m) and tl (lake keys: d, k)."""
    sid = p["source"]
    if not cols:
        return ""
    on = "t.k = l.k" + (" and t.d = l.d" if daily else "")
    ms = p.get("measure") or {}
    unp = ", ".join(f'"{c.upper()}"' for c in cols)
    low = (rs.get("lake") or {}).get("low_cardinality", 20)
    return f"""
-- D3b. Which landing values the lake does not have: for each demanded column, the values whose rows are (almost)
-- all missing from the lake, so the filter can be named. Columns with more than {max(low, 50)} values are left out. Counts only.
with f as (select t.*, l.k is null landing_only from {tt} t left join {tl} l on {on}),
u as (select landing_only, m, col, v from f unpivot include nulls (v for col in ({unp}))),
g as (select col, v, count_if(landing_only) landing_only_rows, count_if(not landing_only) in_both_rows,
             sum(iff(landing_only, abs(m), 0)) landing_only_amount from u group by col, v),
c as (select col, count(*) n_values, sum(landing_only_rows) col_landing_only from g group by col)
select g.col landing_col, iff(c.n_values <= {low}, g.v, null) value, c.n_values, g.landing_only_rows, g.in_both_rows,
       round(g.landing_only_rows / nullif(g.landing_only_rows + g.in_both_rows, 0), 4) share_missing,
       round(g.landing_only_rows / nullif(c.col_landing_only, 0), 4) share_of_all_missing, round(g.landing_only_amount, 2) landing_only_amount
from g join c using (col)
where c.n_values <= {max(low, 50)} and g.landing_only_rows >= 3 and g.landing_only_rows / nullif(g.landing_only_rows + g.in_both_rows, 0) >= 0.95
order by share_of_all_missing desc, landing_col limit 60;
{save_sql(rs, sid, "rows_filter", f"q_rows_{sid}.sql", scope)}
-- Impact: rows (and, with a measure, the amount) the lake is missing
select count(*) landing_rows, count_if(l.k is null) landing_only_rows, round(sum(abs(t.m)), 2) landing_amount,
       round(sum(iff(l.k is null, abs(t.m), 0)), 2) landing_only_amount,
       {_q(ms.get('landing'))} measure
from {tt} t left join {tl} l on {on};
{save_sql(rs, sid, "rows_impact", f"q_rows_{sid}.sql", scope)}"""


def explain_sql(rs, run, p, dem, tk, lk, tdd, lkd, tw, lw, scope, head):
    """D5b. For every landing column the lake does not match (no lake column, or explain: true after D5): which lake
    column determines it (a lookup or code mapping, with or without the reference table), which simple formula over
    two lake columns gives it, and, for mapped columns, under which condition the values agree. Built in Snowflake from
    INFORMATION_SCHEMA, on the sample."""
    sid = p["source"]
    daily = bool(tdd and lkd)
    targets = [c for c in p.get("columns") or [] if not c.get("lake") or c.get("explain")]
    name = f"q_explain_{sid}.sql"
    out = head + clear_sql(rs, sid, ["explain_lookup", "explain_formula", "explain_condition"], scope)
    if not targets:
        return out + f"-- {sid}: every column matches; nothing to explain (mark a column explain: true after D5 to test it)\n"
    db, sc, tb = p["lake"].upper().split(".")
    dsel_t, dsel_l = (f"({tdd})::date d, ", f"({lkd})::date d, ") if daily else ("", "")
    on = "tu.k = lu.k" + (" and tu.d = lu.d" if daily else "")
    tsel = ", ".join(f"{norm(c['landing'])} as \"{c['landing'].upper()}\"" for c in targets)
    tunp = ", ".join(f'"{c["landing"].upper()}"' for c in targets)
    info = f"from {db}.information_schema.columns where table_schema = {_q(sc)} and table_name = {_q(tb)} and left(column_name, 1) <> '_'"
    t_cte = f"t as (select {dsel_t}{tk} k, {tsel} from {p['landing']} where {tw}), tu as (select {'d, ' if daily else ''}k, target, c from t unpivot include nulls (c for target in ({tunp}))), "
    lookup = (t_cte +
              f"lu as (select {'d, ' if daily else ''}k, col, x from (select {dsel_l}{lk} k, ' || sel || ' from {p['lake']} where {lw}) unpivot include nulls (x for col in (' || unp || '))), "
              f"j as (select tu.target, lu.col, lu.x, tu.c, tu.k from tu join lu on {on}), "
              "nk as (select target, count(distinct k) keys from j group by target), "
              "g as (select target, col, x, c, count(*) n from j group by all), "
              "gx as (select target, col, x, sum(n) nr, max(n) top from g group by all), "
              "s as (select target, col, count(*) x_values, sum(nr) n, sum(top) / sum(nr) purity from gx group by all) "
              "select target landing_col, col lake_col, x_values, keys, n, round(purity, 4) purity, "
              "case when purity = 1 then 'DETERMINED' when purity >= 0.99 then 'NEARLY DETERMINED' else 'NOT DETERMINED' end verdict "
              "from s join nk using (target) where x_values < keys * 0.5 and x_values > 1 and purity >= 0.99 "
              "qualify row_number() over (partition by target order by purity desc, x_values) <= 3 order by landing_col, purity desc")
    formula = (t_cte +
               f"lf as (select {dsel_l}{lk} k, ' || fsel || ' from {p['lake']} where {lw}), "
               f"lu as (select {'d, ' if daily else ''}k, formula, ev from lf unpivot include nulls (ev for formula in (' || funp || '))), "
               f"j as (select tu.target, lu.formula, try_to_double(tu.c) tv, lu.ev from tu join lu on {on} where try_to_double(tu.c) is not null) "
               "select target landing_col, formula, count(*) n, count_if(round(tv, 2) = round(ev, 2)) matched, "
               "round(count_if(round(tv, 2) = round(ev, 2)) / count(*), 4) coverage, "
               "iff(count_if(round(tv, 2) = round(ev, 2)) = count(*), 'FORMULA', 'PARTIAL') verdict from j group by 1, 2 "
               "having count_if(round(tv, 2) = round(ev, 2)) / count(*) >= 0.5 "
               "qualify row_number() over (partition by target order by coverage desc, formula) <= 3 order by landing_col, coverage desc")
    lookup = lookup.replace("' || sel || '", "{SEL}").replace("' || unp || '", "{UNP}")
    formula = formula.replace("' || fsel || '", "{FSEL}").replace("' || funp || '", "{FUNP}")
    num = "data_type in ('NUMBER', 'FLOAT')"
    out += f"""
-- 1. Lookups and code mappings: the lake column that determines each landing column (one landing value per lake value).
--    DETERMINED with few lake values is a lookup or mapping, whether or not the reference table was given.
execute immediate $$
declare sel varchar; unp varchar; q varchar; res resultset;
begin
  select listagg({AS_TEXT_SQL} || ' as "' || column_name || '"', ', ') within group (order by ordinal_position),
         listagg('"' || column_name || '"', ', ') within group (order by ordinal_position)
    into :sel, :unp {info};
  q := '{lit("with " + lookup)}';
  q := replace(replace(q, '{{SEL}}', :sel), '{{UNP}}', :unp);
  res := (execute immediate :q);
  return table(res);
end;
$$;
{save_sql(rs, sid, "explain_lookup", name, scope)}
-- 2. Derived numbers: a + b, a - b, b - a, a * b, a / b over the first 15 numeric lake columns, and -a, abs(a).
execute immediate $$
declare fsel varchar; funp varchar; q varchar; res resultset;
begin
  with c as (select column_name, ordinal_position o {info} and {num} qualify row_number() over (order by ordinal_position) <= 15),
  e as (select '-' || a.column_name nm, '-("' || a.column_name || '")::double' ex from c a
        union all select 'abs ' || a.column_name, 'abs(("' || a.column_name || '")::double)' from c a
        union all select a.column_name || ' ' || op.v || ' ' || b.column_name,
                         iff(op.v = '/', '("' || a.column_name || '")::double / nullif(("' || b.column_name || '")::double, 0)',
                             '("' || a.column_name || '")::double ' || op.v || ' ("' || b.column_name || '")::double')
                  from (select column1 v from values ('+'), ('-'), ('*'), ('/')) op
                  join c a on true join c b on a.o <> b.o and (op.v in ('-', '/') or a.o < b.o))   -- + and * once per pair
  select listagg(ex || ' as "' || nm || '"', ', '), listagg('"' || nm || '"', ', ') into :fsel, :funp from e;
  if (coalesce(fsel, '') = '') then
    res := (select 'no numeric lake columns' as note);
    return table(res);
  end if;
  q := '{lit("with " + formula)}';
  q := replace(replace(q, '{{FSEL}}', :fsel), '{{FUNP}}', :funp);
  res := (execute immediate :q);
  return table(res);
end;
$$;
{save_sql(rs, sid, "explain_formula", name, scope)}"""
    mapped = [c for c in targets if c.get("lake")]
    conds = [c for c in _cond_columns(p, dem) if c.upper() not in {m["landing"].upper() for m in mapped}]
    classified = {c["landing"].upper() for c in p.get("columns") or [] if c.get("classified")}
    low = (rs.get("lake") or {}).get("low_cardinality", 20)
    if mapped and conds:
        parts = []
        for c in mapped:
            lexpr = c.get("lake_expr") or f'"{c["lake"]}"'
            csel = ", ".join(f"{norm(x)} as \"{x.upper()}\"" for x in conds)
            cunp = ", ".join(f'"{x.upper()}"' for x in conds)
            parts.append(f"""select {_q(c['landing'].upper())} target, cond_col, cv, eq from (
    select t.*, equal_null(t.tv, l.lv) eq
    from (select {dsel_t}{tk} k, {norm(c['landing'])} tv, {csel} from {p['landing']} where {tw}) t
    join (select {dsel_l}{lk} k, {norm(lexpr)} lv from {p['lake']} where {lw}) l on t.k = l.k{' and t.d = l.d' if daily else ''})
  unpivot include nulls (cv for cond_col in ({cunp}))""")
        hide = ", ".join(_q(x) for x in sorted(classified)) or "''"
        out += f"""
-- 3. Conditional rules: each column marked explain, split by every other demanded column. A condition column SPLITS
--    the column when, for each of its values, the rows are all equal or all different: the rule depends on it.
with u as ({chr(10) + '  union all '.join(parts)}),
g0 as (select target, cond_col, cv, count(*) n, count_if(eq) equal from u group by target, cond_col, cv),
g as (select g0.*, count(*) over (partition by target, cond_col) n_values from g0),
s as (select target, cond_col, any_value(n_values) n_values, sum(n) n, sum(equal) equal,
             count_if(equal = n) values_all_equal, count_if(equal = 0) values_all_different,
             listagg(iff(equal = 0 and n_values <= {low} and cond_col not in ({hide}), coalesce(cv, 'null'), null), ', ')
               within group (order by cv) values_where_different
      from g group by target, cond_col)
select target landing_col, cond_col, n_values, n, equal, values_all_equal, values_all_different, values_where_different,
       iff(values_all_equal + values_all_different = n_values and values_all_equal > 0 and values_all_different > 0, 'SPLITS', 'NO SPLIT') verdict
from s where n_values between 2 and {max(low, 50)} and equal < n
order by verdict desc, landing_col, (values_all_equal + values_all_different) desc;
{save_sql(rs, sid, "explain_condition", name, scope)}"""
    return out


def hypotheses_sql(rs, p, hyps, tk, lk, tdd, lkd, tw, lw, scope, head):
    """D6. Each hypothesis (an Ab Initio transform, a reference lookup, or the agent's reading of D5b) tested on the
    matched rows: how many landing values the expression over the lake row reproduces."""
    sid = p["source"]
    daily = bool(tdd and lkd)
    dsel_t, dsel_l = (f"({tdd})::date d, ", f"({lkd})::date d, ") if daily else ("", "")
    parts = []
    for h in hyps:
        parts.append(f"""select {_q(h['id'])} hypothesis, {_q(h['column'].upper())} landing_col, {_q(h['from'])} source_of_rule, count(*) n,
       count_if(equal_null(t.tv, {norm(h['expr'])})) matched
from (select {dsel_t}{tk} k, {norm(h['column'])} tv from {p['landing']} where {tw}) t
join (select {dsel_l}{lk} k, * from {p['lake']} where {lw}) l on t.k = l.k{' and t.d = l.d' if daily else ''}
{h.get('join') or ''}""")
    return (head + clear_sql(rs, sid, ["hypothesis"], scope) + f"""
-- D6. Hypotheses (hypotheses.yaml) tested on the matched rows. CONFIRMED: every value reproduced.
select hypothesis, landing_col, source_of_rule, n, matched, round(matched / nullif(n, 0), 4) coverage,
       case when n = 0 then 'NO ROWS' when matched = n then 'CONFIRMED' when matched / n >= 0.95 then 'PARTIAL' else 'REFUTED' end verdict
from ({chr(10) + ' union all '.join(parts)})
order by hypothesis;
{save_sql(rs, sid, "hypothesis", f"q_hyp_{sid}.sql", scope)}""")


def statuses(g, d):
    src = {s["id"]: "READY" for s in d.get("sources") or []}
    for x in g.get("gaps") or []:
        st = STATUS[x["effect"]]
        if x["source"] in src and RANK.index(st) > RANK.index(src[x["source"]]):
            src[x["source"]] = st
    product = max(src.values(), key=RANK.index) if src else "READY"
    return src, product


def cmd_register(rs, run):
    d, g = read(run, "demand.yaml"), read(run, "gaps.yaml")
    probs = validate_demand(d) + validate_gaps(g, {s["id"] for s in d.get("sources") or []})
    if probs:
        print("\n".join("ERROR " + p for p in probs))
        sys.exit(1)
    src, product = statuses(g, d)
    lk = rs.get("lake") or {}
    gaps = g.get("gaps") or []
    md = [f"# Hydrated data gap analysis: {rs.get('product')}", "",
          f"Lake `{lk.get('database')}` ({lk.get('loaded_by', 'loader not stated')}) against the AIM-V landing layer, "
          f"business dates {g.get('business_dates', 'not stated')}.", "",
          f"**Product status: {product}.** {sum(1 for x in gaps if x['effect'] == 'blocking')} blocking gaps, "
          f"{sum(1 for x in gaps if x['effect'] == 'rule')} closed by a rule in FDP, "
          f"{sum(1 for x in gaps if x['effect'] == 'none')} with no effect.", "",
          "## Sources", "", "| Source | Landing | Lake | Status | Gaps |", "|---|---|---|---|---|"]
    for s in d["sources"]:
        ids = ", ".join(x["id"] for x in gaps if x["source"] == s["id"]) or "none"
        lake = ", ".join(s.get("lake_candidates") or []) or "not hydrated"
        md.append(f"| {s['id']} | `{s['landing']}` | {lake} | **{src[s['id']]}** | {ids} |")
    md += ["", "## Gap register", "", "| Gap | Type | Landing | Lake | Evidence | Needed by | Effect | Rule or fix |",
           "|---|---|---|---|---|---|---|---|"]
    for x in gaps:
        need = ", ".join(str(v) for v in as_list(x["needed_by"]))
        md.append(f"| {x['id']} | {x['type']} | {x['landing']} | {x.get('lake') or 'none'} | {x['evidence']} | {need} | "
                  f"{STATUS[x['effect']]} | {x.get('rule') or x.get('fix') or ''} |")
    (hdir(run) / "register.md").write_text("\n".join(md) + "\n")
    cr = [f"# Change requests to the hydration team: {rs.get('product')}", "",
          "Ranked by what each unblocks. Each is a blocking gap from register.md.", "",
          "| Gap | Change | Unblocks | Rows affected | Owner |", "|---|---|---|---|---|"]
    blocking = sorted((x for x in gaps if x["effect"] == "blocking"),
                      key=lambda x: -len(as_list(x["needed_by"])))
    for x in blocking:
        need = ", ".join(str(v) for v in as_list(x["needed_by"]))
        cr.append(f"| {x['id']} | {x['fix']} | {need} | {x.get('rows_affected', 'see evidence')} | {x.get('fix_owner', 'hydration')} |")
    if not blocking:
        cr.append("| none | | | | |")
    (hdir(run) / "change_requests.md").write_text("\n".join(cr) + "\n")
    print(f"product status {product}; " + "; ".join(f"{k} {v}" for k, v in src.items()))
    print(f"wrote {hdir(run) / 'register.md'} and change_requests.md")


FMT = "trim(to_varchar({x}::number, '999,999,999,999,990'))"


def cmd_evidence(rs, run):
    """<RUN>/evidence/e14_lake_readiness.sql: LAKE_SOURCES per source, computed in SQL from the saved query results
    (RUN.LAKE_RESULTS: rows, history, values) and the agreed column map and gaps; LAKE_GAPS from gaps.yaml. The
    report's Lake readiness tab reads these tables."""
    d, m, g = read(run, "demand.yaml"), read(run, "column_map.yaml", False), read(run, "gaps.yaml")
    probs = validate_demand(d) + validate_gaps(g, {s.get("id") for s in d.get("sources") or []})
    if probs:
        sys.exit("demand.yaml or gaps.yaml is not valid:\n  " + "\n  ".join(probs))
    pairs = {p["source"]: p for p in m.get("pairs") or []}
    gaps = g.get("gaps") or []
    runloc = location(rs, None, "run")
    run_id = run_id_of(run)
    lake = (rs.get("lake") or {}).get("database")
    facts = []
    for i, s in enumerate(d.get("sources") or []):
        sid = s["id"]
        p = pairs.get(sid) or {}
        mapped = [c for c in p.get("columns") or [] if c.get("lake")]
        missing = [c["landing"] for c in p.get("columns") or [] if not c.get("lake")]
        sg = [x for x in gaps if x["source"] == sid]
        worst = "blocking" if any(x["effect"] == "blocking" for x in sg) else ("rule" if any(x["effect"] == "rule" for x in sg) else "none")
        facts.append([i + 1, sid, s["landing"], p.get("lake") or (s.get("lake_candidates") or [None])[0], len(s["columns"]),
                      len(mapped), ", ".join(missing) or None, STATUS[worst], sum(x["effect"] == "blocking" for x in sg),
                      sum(x["effect"] == "rule" for x in sg), ", ".join(str(v) for v in as_list(s.get("needed_by")))])
    vals = ",\n  ".join("(" + ", ".join(str(v) if isinstance(v, int) else _q(v) for v in f) + ")" for f in facts)
    res = f"{runloc}.LAKE_RESULTS"
    span = lambda a: (f"iff({a}.d:FIRST_DATE::string is not null, {a}.d:FIRST_DATE::string || ' to ' || {a}.d:LAST_DATE::string || ' (' || "
                      f"{FMT.format(x=a + '.d:DATES')} || ' dates)', round({a}.d:ROWS_PER_KEY::number(38, 2), 2)::string || ' rows per key')")
    gap_rows = [[x["id"], x["source"], x["type"], x["landing"], x.get("lake"), x["evidence"], ", ".join(str(v) for v in as_list(x.get("needed_by"))),
                 x["effect"], x.get("fix") or x.get("rule"), x.get("fix_owner"), x.get("rows_affected"),
                 ", ".join(x.get("results") or [])] for x in gaps]
    sql = [session_sql(rs, run_id, "e14_lake_readiness.sql").rstrip("\n"),
           f"-- E14 (section 02 part D): lake readiness per source, computed from the saved results in {res}",
           "-- (hydration_gaps.py evidence). Counts only. Every number below is a column of a saved query result.",
           f"use role {rs['target']['factory_role']};", f"use warehouse {rs['target']['factory_warehouse']};",
           f"set RUN_ID = {_q(run_id)};",
           f"delete from {runloc}.LAKE_SOURCES where run_id = $RUN_ID;", f"delete from {runloc}.LAKE_GAPS where run_id = $RUN_ID;"]
    if not facts:   # validate_demand refuses this; kept so no empty values list is ever written
        sys.exit("demand.yaml has no sources: no LAKE_SOURCES rows to compute")
    sql.append(f"""insert into {runloc}.LAKE_SOURCES (run_id, lake, seq, source, landing, lake_table, columns_demanded, columns_mapped,
    columns_missing, rows_compared, landing_history, lake_history, values_compared, values_equal, values_different, status,
    blocking_gaps, rule_gaps, needed_by, compared_on)
with f (seq, source, landing, lake_table, columns_demanded, columns_mapped, columns_missing, status, blocking_gaps, rule_gaps, needed_by) as (
  select * from values
  {vals}),
sc as (select source, iff(count_if(scope = 'full' and kind in ('rows', 'values')) > 0, 'full', 'sample') scope
       from {res} where run_id = $RUN_ID group by source),
r as (select source, row_data d from {res} join sc using (source, scope) where run_id = $RUN_ID and kind = 'rows'
      qualify row_number() over (partition by source order by row_data:BUSINESS_DATE::date desc nulls last, seq) = 1),
hl as (select source, row_data d from {res} where run_id = $RUN_ID and kind = 'history' and row_data:SIDE::string = 'landing'),
hk as (select source, row_data d from {res} where run_id = $RUN_ID and kind = 'history' and row_data:SIDE::string = 'lake'),
v as (select source, count(*) n,
             count_if(row_data:VERDICT::string like 'EQUAL%' or row_data:VERDICT::string = 'MAPPED') eq
      from {res} join sc using (source, scope) where run_id = $RUN_ID and kind = 'values' group by 1)
select $RUN_ID, {_q(lake)}, f.seq, f.source, f.landing, f.lake_table, f.columns_demanded, f.columns_mapped, f.columns_missing,
       case when r.d is null then null
            when r.d:BUSINESS_DATE::string is not null then r.d:BUSINESS_DATE::string || ': ' || {FMT.format(x="r.d:IN_BOTH")} || ' in both, '
                 || {FMT.format(x="r.d:LANDING_ONLY")} || ' landing only, ' || {FMT.format(x="r.d:LAKE_ONLY")} || ' lake only'
            else {FMT.format(x="r.d:IN_BOTH")} || ' keys in both, ' || {FMT.format(x="r.d:LANDING_ONLY")} || ' landing only, '
                 || {FMT.format(x="r.d:LAKE_ONLY")} || ' lake only' end,
       {span("hl")}, {span("hk")},
       coalesce(v.n, 0), coalesce(v.eq, 0), coalesce(v.n, 0) - coalesce(v.eq, 0),
       f.status, f.blocking_gaps, f.rule_gaps, f.needed_by, coalesce(sc.scope, 'not compared')
from f left join sc using (source) left join r using (source) left join hl using (source) left join hk using (source)
       left join v using (source)
order by f.seq;""")
    if gap_rows:
        sql.append(f"insert into {runloc}.LAKE_GAPS (run_id, lake, gap_id, source, gap_type, landing, lake_column, evidence, needed_by, "
                   "effect, fix_or_rule, fix_owner, rows_affected, results) values\n" +
                   ",\n".join("($RUN_ID, " + _q(lake) + ", " + ", ".join(_q(v) for v in r) + ")" for r in gap_rows) + ";")
    sql.append(f"insert into {runloc}.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id) "
               f"select $RUN_ID, 'E14', '02', 'Lake readiness per source and every gap', 'evidence/e14_lake_readiness.sql', last_query_id(-1);")
    sql.append(f"select status, compared_on, count(*) sources, sum(blocking_gaps) blocking from {runloc}.LAKE_SOURCES "
               "where run_id = $RUN_ID group by 1, 2 order by 1, 2;")
    sql.append(f"-- every gap's results must be saved for its source: expect none\n"
               f"select g.gap_id, r.value::string missing_result from {runloc}.LAKE_GAPS g, "
               "table(flatten(input => split(g.results, ', '))) r where g.run_id = $RUN_ID and g.results is not null "
               f"and (g.source, r.value::string) not in (select source, kind from {res} where run_id = $RUN_ID);")
    sql.append(f"-- a source proposed for the lake must be compared on full history first (compare --scope full): expect none\n"
               f"select source, status, compared_on from {runloc}.LAKE_SOURCES where run_id = $RUN_ID "
               "and status in ('READY', 'READY WITH RULES') and compared_on <> 'full';")
    compared = [{"id": f[1]} for f in facts if f[3]]
    if compared:
        sql.append(f"-- sources with no saved result yet (run their q_*.sql files first): expect none\n"
                   f"select source, kind from (select f.value:id::string source, k.value::string kind from table(flatten(input => parse_json("
                   + _q(json.dumps(compared)) + "))) f, table(flatten(input => array_construct('rows', 'history', 'values'))) k)\n"
                   f"where (source, kind) not in (select source, kind from {res} where run_id = $RUN_ID);")
    out = run / "evidence" / "e14_lake_readiness.sql"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(sql) + "\n")
    print(f"wrote {out} ({len(facts)} sources, {len(gap_rows)} gaps): run it after every q_*.sql has saved its results")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["match", "compare", "register", "evidence", "check"])
    ap.add_argument("--runspec", required=True)
    ap.add_argument("--scope", choices=["sample", "full"], default="sample",
                    help="compare: the sample (three business dates, a key slice) or the whole history")
    a = ap.parse_args()
    rs, fw, run = load(a.runspec)
    if a.cmd == "evidence":
        return cmd_evidence(rs, run)
    if a.cmd == "check":
        d, m, g = read(run, "demand.yaml"), read(run, "column_map.yaml", False), read(run, "gaps.yaml", False)
        h = read(run, "hypotheses.yaml", False)
        probs = validate_demand(d) + validate_map(m) + (validate_gaps(g, {s["id"] for s in d.get("sources") or []}) if g else []) \
            + (validate_hypotheses(h, {x["source"] for x in m.get("pairs") or []}) if h else [])
        print("\n".join("ERROR " + p for p in probs) or "hydration files valid")
        sys.exit(1 if probs else 0)
    if a.cmd == "register":
        return cmd_register(rs, run)
    lake_of(rs)
    if a.cmd == "compare":
        from validate_framework import load_profile
        return cmd_compare(rs, run, load_profile(rs) or {}, a.scope)
    cmd_match(rs, run)


if __name__ == "__main__":
    main()
