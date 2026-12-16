"""The hydrated data gap analysis (section 02, part D): can the lake named in the estate file (`lake:`) feed this product?
Writes the SQL the agent runs and shows, and turns the confirmed gaps into the register and readiness statuses.
Reads only column metadata (INFORMATION_SCHEMA); every value comparison is SQL the agent runs with snow sql.

  hydration_gaps.py match    --runspec R   # <RUN>/analysis/hydration/q_match_<source>.sql: lake candidates per demanded column,
                                           # matched by value fingerprints (MinHash), from analysis/hydration/demand.yaml
  hydration_gaps.py compare  --runspec R   # q_rows_, q_history_, q_values_<source>.sql from the confirmed column_map.yaml
  hydration_gaps.py register --runspec R   # register.md and change_requests.md from gaps.yaml, with each source's and
                                           # the product's status; exit 1 if gaps.yaml is not valid
  hydration_gaps.py check    --runspec R   # validate demand.yaml, column_map.yaml and gaps.yaml only
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import re
import sys

import yaml

import csv

from common import IDENT, NoConnection, connect, load, location, sql_for_tool

GAP_TYPES = {   # type -> effect it usually has; the agent states the effect of each gap
    "missing_column", "missing_rows", "missing_history", "grain_mismatch", "transformed_values",
    "renamed_column", "written_by_sas", "late_arrival", "unexplained_difference"}
EFFECTS = {"blocking", "rule", "none"}   # blocking: the lake cannot feed it; rule: it can, once the rule is applied in FDP
FIX_OWNERS = {"hydration", "central", "domain"}
STATUS = {"blocking": "BLOCKED", "rule": "READY WITH RULES", "none": "READY"}
RANK = ["READY", "READY WITH RULES", "BLOCKED"]
FQN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")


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
        if not p.get("lake"):
            continue   # no lake counterpart: a missing_rows gap for the whole source
        for k in ("landing", "lake", "keys", "columns"):
            if not p.get(k):
                e.append(f"column_map[{pid}] missing {k}")
        for c in p.get("columns") or []:
            if "landing" not in c or "lake" not in c:
                e.append(f"column_map[{pid}] each column needs landing and lake (lake: null when there is none)")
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
        for k in ("type", "source", "landing", "evidence", "needed_by", "effect"):
            if x.get(k) in (None, "", []):
                e.append(f"gaps[{gid}] missing {k}")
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


class CsvColumns:
    """Column metadata from analysis/hydration/columns.csv (TABLE_FQN, COLUMN_NAME, DATA_TYPE), the result of
    q_columns.sql run by the SQL tool, for when the script cannot log in."""
    def __init__(self, path):
        self.cols = {}
        with open(path) as f:
            for row in csv.DictReader(f):
                row = {k.strip().upper(): (v or "").strip() for k, v in row.items()}
                self.cols.setdefault(row["TABLE_FQN"].upper(), []).append((row["COLUMN_NAME"], row["DATA_TYPE"]))


def columns_sql(d):
    """One query for the column metadata of every demanded landing table and lake candidate."""
    tables = sorted({s["landing"].upper() for s in d["sources"]} | {t.upper() for s in d["sources"] for t in s.get("lake_candidates") or []})
    parts = []
    for t in tables:
        db, sc, tb = t.split(".")
        parts.append(f"select '{t}' table_fqn, column_name, data_type, ordinal_position from {db}.information_schema.columns "
                     f"where table_schema = '{sc}' and table_name = '{tb}'")
    return "\nunion all\n".join(parts) + "\norder by table_fqn, ordinal_position"


def columns(cur, fqn):
    if isinstance(cur, CsvColumns):
        return cur.cols.get(fqn.upper(), [])
    db, sc, tb = fqn.upper().split(".")
    rows = cur.execute(
        f"select column_name, data_type from {db}.information_schema.columns "
        "where table_schema = %s and table_name = %s order by ordinal_position", (sc, tb)).fetchall()
    return [(c, t) for c, t in rows]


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


def fingerprints(cur, fqn, side, skip=()):
    cols = [(c, t) for c, t in columns(cur, fqn) if c.upper() not in skip and not c.startswith("_")]
    if not cols:
        sys.exit(f"{fqn}: no columns visible to the factory role")
    sel = ", ".join(f"{as_text(c, t)} as \"{c}\"" for c, t in cols)
    unp = ", ".join(f'"{c}"' for c, _ in cols)
    return (f"{side} as (select '{side}' side, '{fqn}' tbl, col, minhash(64, v) mh, count(distinct v) nd, count(*) n\n"
            f"  from (select {sel} from {fqn}) unpivot include nulls (v for col in ({unp})) group by col)")


def cmd_match(rs, run, cur):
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
        demanded = {c.upper() for c in s["columns"]}
        landing_cols = {c for c, _ in columns(cur, s["landing"])}
        missing = sorted(demanded - landing_cols)
        if missing:
            sys.exit(f"{s['id']}: demanded columns not in {s['landing']}: {', '.join(missing)}")
        ctes = [fingerprints(cur, s["landing"], "td", skip=landing_cols - demanded)]
        ctes += [fingerprints(cur, t, f"lk{i}") for i, t in enumerate(cands)]
        lake_union = " union all ".join(f"select * from lk{i}" for i in range(len(cands)))
        sql = f"""-- {s['id']}: which lake column is which landing column, matched by value fingerprints (MinHash, 64 hashes).
-- Aggregates only: distinct counts and similarity, never values. Threshold {thr} (lake.match_threshold); columns with
-- <= {low} distinct values (lake.low_cardinality) are BY KEY: pair them by name and type, and decide with q_values.
use role {rs['target']['factory_role']};
use warehouse {rs['target']['factory_warehouse']};
with {(',' + chr(10)).join(ctes)},
lk as ({lake_union}),
pairs as (select td.col landing_col, lk.tbl lake_table, lk.col lake_col, td.nd td_distinct, lk.nd lake_distinct, td.mh m
          from td cross join lk
          union all
          select td.col, lk.tbl, lk.col, td.nd, lk.nd, lk.mh from td cross join lk),
scored as (select landing_col, lake_table, lake_col, any_value(td_distinct) td_distinct, any_value(lake_distinct) lake_distinct,
                  round(approximate_similarity(m), 2) similarity
           from pairs group by 1, 2, 3)
select landing_col, lake_table, lake_col, similarity, td_distinct, lake_distinct,
       case when td_distinct <= {low} then 'BY KEY'   -- few distinct values: a fingerprint cannot tell flags apart
            when similarity >= {thr} then 'MATCH' when similarity >= {thr} / 2 then 'CONFIRM' else 'NONE' end verdict
from scored
qualify row_number() over (partition by landing_col order by similarity desc, abs(td_distinct - lake_distinct)) <= 3
order by landing_col, similarity desc;
"""
        out = hdir(run) / f"q_match_{s['id']}.sql"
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
            f"where {cols.get('status', 'STATUS')} = '{c.get('closed_value', 'CLOSED')}')")


def cmd_compare(rs, run, prof):
    m = read(run, "column_map.yaml")
    probs = validate_map(m)
    if probs:
        sys.exit("column_map.yaml is not valid:\n  " + "\n  ".join(probs))
    head = f"use role {rs['target']['factory_role']};\nuse warehouse {rs['target']['factory_warehouse']};\n"
    latest = clock(rs, prof)
    for p in m.get("pairs") or []:
        sid = p["source"]
        if not p.get("lake"):
            print(f"{sid}: no lake table: record a missing_rows gap; no comparison")
            continue
        tk, lk = key_expr(p["keys"], "landing"), key_expr(p["keys"], "lake")
        dt = p.get("date") or {}
        tdd, lkd = dt.get("landing"), dt.get("lake")
        tw, lw = p.get("landing_where", "true"), p.get("lake_where", "true")
        # rows: keys present on each side, per business date when both sides carry one
        if tdd and lkd:
            rows = f"""-- {sid}: rows only in the landing layer, only in the lake, or in both, per business date
{head}with t as (select distinct ({tdd})::date d, {tk} k from {p['landing']} where {tw}),
l as (select distinct ({lkd})::date d, {lk} k from {p['lake']} where {lw})
select coalesce(t.d, l.d) business_date, count_if(l.k is null) landing_only, count_if(t.k is null) lake_only,
       count_if(t.k is not null and l.k is not null) in_both
from t full join l on t.d = l.d and t.k = l.k
group by 1 order by 1 desc limit 40;
"""
        else:
            rows = f"""-- {sid}: keys only in the landing layer, only in the lake, or in both (the lake side has no business date)
{head}with t as (select distinct {tk} k from {p['landing']} where {tw}),
l as (select distinct {lk} k from {p['lake']} where {lw})
select count_if(l.k is null) landing_only, count_if(t.k is null) lake_only, count_if(t.k is not null and l.k is not null) in_both
from t full join l on t.k = l.k;
"""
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
select 'landing' side, max(v) max_versions_per_key, count_if(v > 1) keys_with_history from (select {tk} k, count(distinct ({vt['landing']})) v from {p['landing']} where {tw} group by 1)
union all
select 'lake', max(v), count_if(v > 1) from (select {lk} k, count(distinct ({vt['lake']})) v from {p['lake']} where {lw} group by 1);
"""
        history = (f"-- {sid}: how far back each side goes, how many dates and versions it holds, and the latest closed business date\n"
                   f"{head}{hist('landing', p['landing'], tk, tdd, tw)}\nunion all\n{hist('lake', p['lake'], lk, lkd, lw)}\n"
                   f"union all\nselect 'latest closed business date', {latest}::varchar, null, null, null, null, null;\n{ver}")
        # values: every mapped column on the matched keys (and dates), classified; codes listed only for unclassified columns
        mapped = [c for c in p["columns"] if c.get("lake")]
        if mapped:
            on = "t.k = l.k" + (" and t.d = l.d" if tdd and lkd else "")
            tsel = ", ".join(f"({c['landing']})::varchar c{i}" for i, c in enumerate(mapped))
            lsel = ", ".join(f"({c['lake_expr'] if c.get('lake_expr') else chr(34) + c['lake'] + chr(34)})::varchar c{i}" for i, c in enumerate(mapped))
            dsel_t = f"({tdd})::date d, " if tdd and lkd else ""
            dsel_l = f"({lkd})::date d, " if tdd and lkd else ""
            unions = "\n  union all ".join(
                f"select '{c['landing']}' landing_col, '{c['lake']}' lake_col, {str(bool(c.get('classified'))).lower()} classified, "
                f"tc{i} tv, lc{i} lv from j" for i, c in enumerate(mapped))
            jsel = ", ".join(f"t.c{i} tc{i}, l.c{i} lc{i}" for i in range(len(mapped)))
            latest_q = (f"\n  qualify row_number() over (partition by {tk} order by {p['landing_latest_by']}) = 1"
                      if p.get("landing_latest_by") else "")
            values = f"""-- {sid}: each mapped column on matched keys: equal, equal once trimmed and upper-cased, a constant numeric ratio,
-- a consistent code mapping, or different. Counts only; the code mapping is listed only for unclassified columns with <= 20 codes.
{head}with t as (select {dsel_t}{tk} k, {tsel} from {p['landing']} where {tw}{latest_q}),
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
        count(distinct upper(trim(tv)) || '>' || coalesce(upper(trim(lv)), '~null')) code_pairs,
        count_if(tv is not null and lv is null) lake_null_only, count_if(tv is null and lv is not null) landing_null_only
      from r2 group by 1, 2),
m as (select landing_col, listagg(distinct coalesce(upper(trim(tv)), 'null') || '>' || coalesce(upper(trim(lv)), 'null'), ', ') code_map
      from v group by 1)
select s.*, iff(not s.classified and s.landing_codes <= 20, m.code_map, null) code_map,
       case when s.equal = s.n then 'EQUAL' when s.equal_normalised = s.n then 'EQUAL NORMALISED'
            when s.at_median_ratio = s.n and s.median_ratio not in (0, 1) then 'RATIO ' || round(s.median_ratio, 6)
            when s.landing_codes = s.code_pairs and s.lake_codes = s.landing_codes and s.landing_codes <= 50 then 'MAPPED'
            when s.landing_codes = s.code_pairs and s.lake_codes < s.landing_codes and s.landing_codes <= 50 then 'COLLAPSED'   -- codes merged: information lost
            else 'DIFFERENT' end verdict
from s join m using (landing_col) order by verdict desc, landing_col;
"""
        else:
            values = f"-- {sid}: no mapped columns\n"
        for kind, sql in (("rows", rows), ("history", history), ("values", values)):
            out = hdir(run) / f"q_{kind}_{sid}.sql"
            out.write_text(sql)
            print(f"wrote {out}")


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
        need = ", ".join(x["needed_by"]) if isinstance(x["needed_by"], list) else x["needed_by"]
        md.append(f"| {x['id']} | {x['type']} | {x['landing']} | {x.get('lake') or 'none'} | {x['evidence']} | {need} | "
                  f"{STATUS[x['effect']]} | {x.get('rule') or x.get('fix') or ''} |")
    (hdir(run) / "register.md").write_text("\n".join(md) + "\n")
    cr = [f"# Change requests to the hydration team: {rs.get('product')}", "",
          "Ranked by what each unblocks. Each is a blocking gap from register.md.", "",
          "| Gap | Change | Unblocks | Rows affected | Owner |", "|---|---|---|---|---|"]
    blocking = sorted((x for x in gaps if x["effect"] == "blocking"),
                      key=lambda x: -len(x["needed_by"] if isinstance(x["needed_by"], list) else [x["needed_by"]]))
    for x in blocking:
        need = ", ".join(x["needed_by"]) if isinstance(x["needed_by"], list) else x["needed_by"]
        cr.append(f"| {x['id']} | {x['fix']} | {need} | {x.get('rows_affected', 'see evidence')} | {x.get('fix_owner', 'hydration')} |")
    if not blocking:
        cr.append("| none | | | | |")
    (hdir(run) / "change_requests.md").write_text("\n".join(cr) + "\n")
    print(f"product status {product}; " + "; ".join(f"{k} {v}" for k, v in src.items()))
    print(f"wrote {hdir(run) / 'register.md'} and change_requests.md")


def _csv_blocks(path):
    """Every result set in a snow sql --format csv output, as (header, rows)."""
    import csv
    if not path.exists():
        return []
    out, cur = [], None
    for row in csv.reader(path.read_text().splitlines()):
        if not row or row[0] in ("status", "Statement executed successfully.") or row[0].startswith(("╭", "│", "╰")):
            cur = None
            continue
        if cur is None:
            cur = (row, [])
            out.append(cur)
        else:
            cur[1].append(row)
    return out


def _block(path, first_col):
    return next(((h, r) for h, r in _csv_blocks(path) if h and h[0] == first_col), (None, []))


def _q(v):
    return "null" if v is None or v == "" else "'" + str(v).replace("'", "''") + "'"


def cmd_evidence(rs, run):
    """<RUN>/evidence/e14_lake_readiness.sql: the comparison per source (rows, history, values) and every gap, from the
    run's result files, into <factory>.RUN.LAKE_SOURCES and LAKE_GAPS so the report's Lake readiness tab reads tables."""
    d, m, g = read(run, "demand.yaml"), read(run, "column_map.yaml", False), read(run, "gaps.yaml")
    hd = hdir(run)
    pairs = {p["source"]: p for p in m.get("pairs") or []}
    gaps = g.get("gaps") or []
    runloc = location(rs, None, "run")
    state = __import__("json").loads((run / "run_state.json").read_text())
    run_id = state["run_id"]
    src_rows = []
    for i, s in enumerate(d.get("sources") or []):
        sid = s["id"]
        p = pairs.get(sid) or {}
        mapped = [c for c in p.get("columns") or [] if c.get("lake")]
        missing = [c["landing"] for c in p.get("columns") or [] if not c.get("lake")]
        rh, rr = _block(hd / f"r_rows_{sid}.csv", "BUSINESS_DATE")
        if rh:   # daily: the latest date both sides were compared on
            r0 = dict(zip(rh, rr[0])) if rr else {}
            rows_txt = (f"{r0.get('BUSINESS_DATE')}: {int(r0.get('IN_BOTH') or 0):,} in both, {int(r0.get('LANDING_ONLY') or 0):,} landing only, "
                        f"{int(r0.get('LAKE_ONLY') or 0):,} lake only") if r0 else None
            in_both, land_only = (int(r0.get("IN_BOTH") or 0), int(r0.get("LANDING_ONLY") or 0)) if r0 else (None, None)
        else:
            rh, rr = _block(hd / f"r_rows_{sid}.csv", "LANDING_ONLY")
            r0 = dict(zip(rh, rr[0])) if rh and rr else {}
            in_both, land_only = (int(r0["IN_BOTH"]), int(r0["LANDING_ONLY"])) if r0 else (None, None)
            rows_txt = f"{in_both:,} keys in both, {land_only:,} landing only, {int(r0['LAKE_ONLY']):,} lake only" if r0 else None
        hh, hr = _block(hd / f"r_history_{sid}.csv", "SIDE")
        hist = {r[0]: dict(zip(hh, r)) for r in hr} if hh else {}
        def span(side):
            x = hist.get(side) or {}
            if x.get("FIRST_DATE"):
                return f"{x['FIRST_DATE']} to {x['LAST_DATE']} ({int(x['DATES']):,} dates)"
            return f"{float(x.get('ROWS_PER_KEY') or 0):.2f} rows per key" if x else None
        vh, vr = _block(hd / f"r_values_{sid}.csv", "LANDING_COL")
        verdicts = [r[-1] for r in vr] if vh else []
        equal = sum(v.startswith("EQUAL") or v == "MAPPED" for v in verdicts)
        sg = [x for x in gaps if x["source"] == sid]
        worst = "blocking" if any(x["effect"] == "blocking" for x in sg) else ("rule" if any(x["effect"] == "rule" for x in sg) else "none")
        status = {"blocking": "BLOCKED", "rule": "READY WITH RULES", "none": "READY"}[worst]
        src_rows.append([i + 1, sid, s["landing"], p.get("lake") or (s.get("lake_candidates") or [None])[0], len(s["columns"]), len(mapped),
                         ", ".join(missing) or None, rows_txt, span("landing"), span("lake"), len(verdicts), equal,
                         sum(v not in ("",) and not (v.startswith("EQUAL") or v == "MAPPED") for v in verdicts),
                         status, sum(x["effect"] == "blocking" for x in sg), sum(x["effect"] == "rule" for x in sg), ", ".join(s.get("needed_by") or [])])
    cols = ("seq, source, landing, lake, columns_demanded, columns_mapped, columns_missing, rows_compared, landing_history, lake_history, "
            "values_compared, values_equal, values_different, status, blocking_gaps, rule_gaps, needed_by")
    gap_rows = [[x["id"], x["source"], x["type"], x["landing"], x.get("lake"), x["evidence"], ", ".join(x.get("needed_by") or []),
                 x["effect"], x.get("fix") or x.get("rule"), x.get("fix_owner"), x.get("rows_affected")] for x in gaps]
    gcols = "gap_id, source, gap_type, landing, lake, evidence, needed_by, effect, fix_or_rule, fix_owner, rows_affected"
    sql = [f"-- E14 (section 02 part D): lake readiness, from analysis/hydration (hydration_gaps.py evidence). Counts only.",
           f"set RUN_ID = '{run_id}';",
           f"create table if not exists {runloc}.LAKE_SOURCES (run_id string, lake string, seq number, source string, landing string, lake_table string, "
           "columns_demanded number, columns_mapped number, columns_missing string, rows_compared string, landing_history string, lake_history string, "
           "values_compared number, values_equal number, values_different number, status string, blocking_gaps number, rule_gaps number, needed_by string, "
           "measured_at timestamp_ltz default current_timestamp());",
           f"create table if not exists {runloc}.LAKE_GAPS (run_id string, lake string, gap_id string, source string, gap_type string, landing string, lake_column string, "
           "evidence string, needed_by string, effect string, fix_or_rule string, fix_owner string, rows_affected string, measured_at timestamp_ltz default current_timestamp());",
           f"delete from {runloc}.LAKE_SOURCES where run_id = $RUN_ID;", f"delete from {runloc}.LAKE_GAPS where run_id = $RUN_ID;"]
    lake = (rs.get("lake") or {}).get("database")
    sql.append(f"insert into {runloc}.LAKE_SOURCES (run_id, lake, {cols.replace('lake,', 'lake_table,')}) values\n" +
               ",\n".join("($RUN_ID, " + _q(lake) + ", " + ", ".join(_q(v) for v in r) + ")" for r in src_rows) + ";")
    if gap_rows:
        sql.append(f"insert into {runloc}.LAKE_GAPS (run_id, lake, {gcols.replace('lake,', 'lake_column,')}) values\n" +
                   ",\n".join("($RUN_ID, " + _q(lake) + ", " + ", ".join(_q(v) for v in r) + ")" for r in gap_rows) + ";")
    sql.append(f"insert into {runloc}.EVIDENCE_QUERIES (run_id, evidence_id, section, purpose, sql_file, query_id) "
               f"select $RUN_ID, 'E14', '02', 'Lake readiness per source and every gap', 'evidence/e14_lake_readiness.sql', last_query_id(-1);")
    sql.append(f"select status, count(*) sources, sum(blocking_gaps) blocking from {runloc}.LAKE_SOURCES where run_id = $RUN_ID group by 1;")
    out = run / "evidence" / "e14_lake_readiness.sql"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(sql) + "\n")
    print(f"wrote {out} ({len(src_rows)} sources, {len(gap_rows)} gaps): run it with snow sql -f")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["match", "compare", "register", "evidence", "check"])
    ap.add_argument("--runspec", required=True)
    a = ap.parse_args()
    rs, fw, run = load(a.runspec)
    if a.cmd == "evidence":
        return cmd_evidence(rs, run)
    if a.cmd == "check":
        d, m, g = read(run, "demand.yaml"), read(run, "column_map.yaml", False), read(run, "gaps.yaml", False)
        probs = validate_demand(d) + validate_map(m) + (validate_gaps(g, {s["id"] for s in d.get("sources") or []}) if g else [])
        print("\n".join("ERROR " + p for p in probs) or "hydration files valid")
        sys.exit(1 if probs else 0)
    if a.cmd == "register":
        return cmd_register(rs, run)
    lake_of(rs)
    if a.cmd == "compare":
        from validate_framework import load_profile
        return cmd_compare(rs, run, load_profile(rs) or {})
    try:
        cur = connect(rs).cursor()
    except NoConnection:
        cf = hdir(run) / "columns.csv"
        if not cf.exists():
            d = read(run, "demand.yaml")
            probs = validate_demand(d)
            if probs:
                sys.exit("demand.yaml is not valid:\n  " + "\n  ".join(probs))
            sql_for_tool(hdir(run), "q_columns", [columns_sql(d)], "column metadata for the match queries: save the result, "
                         f"with its header row, as {cf.relative_to(run)} (TABLE_FQN, COLUMN_NAME, DATA_TYPE), then run match again", rs=rs)
            return
        cur = CsvColumns(cf)
    cmd_match(rs, run, cur)


if __name__ == "__main__":
    main()
