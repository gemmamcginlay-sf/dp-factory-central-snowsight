"""Evidence the gate cards and run report draw from: <factory.database>.RUN tables, filled by each section's
`<RUN>/evidence/eNN_*.sql` (assets/sql/evidence_tables.sql).

  load(rs, run, state)    the run's rows from Snowflake; falls back to <RUN>/evidence/snapshot.json with no connection
  proof_md(gate, ev)      the proof block for one gate card, as markdown (both renderers turn it into HTML)
  fill_refs(md, ev)       replaces each result reference with the saved value and its query id (see RESULT REFERENCES)
  untraced(md)            numbers typed into a results table instead of a reference: a gate refuses them

RESULT REFERENCES: a number on a page is never typed; it is a reference to a saved result, filled when the page is drawn.
  {{R:<result_id>.<COLUMN>}}            RUN.ANALYSIS_RESULTS, first row of the result
  {{R:<result_id>.<COLUMN>#<n>}}        the n-th row (1 = first)
  {{R:<result_id>.<COLUMN>|<KEY>=<v>}}  the row whose KEY column is v
  {{R:<result_id>#rows}}                the number of rows the result has
  {{R:<result_id>}}                     the whole result as a table (first 20 rows)
  {{L:<source>/<kind>.<COLUMN>...}}     the same, on RUN.LAKE_RESULTS (the gap analysis), full scope before sample
A filled value is followed by \x01<query id>\x03<result id>\x03<sql file>\x02 (lake: result id L-<source>-<kind>);
the renderer turns it into a link to #res-<anchor>. Only the latest save of each result is read.

  conclusions_md(ev)      RUN.CONCLUSIONS: each conclusion, its status and the results it rests on
  evidence_queries_md(ev) RUN.EVIDENCE_QUERIES: every evidence query with its file and query id
  outcome_md(ev)          the report's first screen: outcome, the funnel, report readiness, open items

Every number here is a column of an evidence table; nothing is typed. The snapshot records when it was read and the
query id of each evidence query, so a page opened offline still says which data it shows.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import datetime as dt
import json
import os
import re

from common import location

TABLES = ("ESTATE_LINEAGE", "RUN_FACTS", "PARITY_BY_DATE", "RECON_FUNNEL", "REPEAT_RUNS", "ROLE_PROOF", "REPORT_MIGRATION",
          "EXCEPTIONS", "CARRIED_ITEMS", "DECISION_IMPACT", "ESTATE_INVENTORY", "COLUMN_LINEAGE", "REPORT_TRACE",
          "PRINCIPLE_CHECK", "DESIGN_LINEAGE", "LAKE_SOURCES", "LAKE_GAPS", "BUILD_OBJECTS", "ANALYSIS_RESULTS",
          "EVIDENCE_QUERIES", "CONCLUSIONS")
RESULT_ROWS = 200   # rows kept per saved result for references and the Results tab; the table keeps them all
OPTIONAL = {"ESTATE_LINEAGE", "DECISION_IMPACT", "ESTATE_INVENTORY", "COLUMN_LINEAGE", "REPORT_TRACE", "PRINCIPLE_CHECK", "DESIGN_LINEAGE", "LAKE_SOURCES", "LAKE_GAPS",
            "BUILD_OBJECTS", "ANALYSIS_RESULTS", "CONCLUSIONS"}   # older factories may not have them yet
GATE_SECTION = {"scope": "01", "design": "02", "build": "03", "parity": "04", "serve_govern": "05"}


def _jsonable(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float)):   # Decimal
        return float(v)
    return v


def _read_snapshot(snap):
    """snapshot.json, with column names lower-cased (one saved from the SQL tool's object_construct(*) is upper case)."""
    if not snap.exists():
        return {}
    ev = json.loads(snap.read_text())
    if isinstance(ev, dict) and "SNAPSHOT" in ev and len(ev) == 1:   # the whole result row was saved
        ev = ev["SNAPSHOT"]
        if isinstance(ev, str):   # the variant saved as its JSON text
            ev = json.loads(ev)
    if not isinstance(ev, dict):
        return {}
    low = lambda row: {c.lower(): v for c, v in row.items()} if isinstance(row, dict) else row
    ev = {k: ([low(row) for row in rows] if isinstance(rows, list) else rows) for k, rows in ev.items()}
    return _from_snapshot_rows(ev)


def _from_snapshot_rows(ev):
    """A snapshot saved from the SQL tool carries the raw saved rows (snapshot_sql): rebuild the per-result summary and
    the rows behind references, as load() builds them with a connection."""
    data = lambda r: json.loads(r["row_data"]) if isinstance(r.get("row_data"), str) else r.get("row_data")
    latest = lambda raw, key: {key(r): (str(r.get("saved_at") or ""), str(r.get("query_id") or "")) for r in sorted(
        raw, key=lambda r: (str(r.get("saved_at") or ""), str(r.get("query_id") or "")))}   # the last save of each key
    raw = ev.pop("analysis_results_rows", None) or ev.pop("ANALYSIS_RESULTS_ROWS", None)
    if raw is not None and "_RESULTS" not in ev:
        raw = [r for r in raw if isinstance(r, dict)]
        last = latest(raw, lambda r: r["result_id"])
        res = {}
        for r in raw:
            if (str(r.get("saved_at") or ""), str(r.get("query_id") or "")) != last[r["result_id"]]:
                continue   # an earlier save of a re-saved result
            x = res.setdefault(r["result_id"], {"query_id": r.get("query_id"), "sql_file": r.get("sql_file"),
                                                "purpose": r.get("purpose"), "section": r.get("section"), "rows": [], "n": 0})
            x["rows"].append(data(r))
            x["n"] = max(x["n"] + 1, int(r.get("n") or 0))   # the snapshot carries the true count; else the raw rows
        ev["_RESULTS"] = res
        ev["ANALYSIS_RESULTS"] = [{"result_id": k, "section": v["section"], "purpose": v["purpose"], "sql_file": v["sql_file"],
                                   "result_rows": v["n"], "query_id": v["query_id"]} for k, v in sorted(res.items())]
    raw = ev.pop("lake_results_rows", None) or ev.pop("LAKE_RESULTS_ROWS", None)
    if raw is not None and "_LAKE" not in ev:
        raw = [r for r in raw if isinstance(r, dict)]
        last = latest(raw, lambda r: (r["source"], r["kind"], r.get("scope")))
        lake = {}
        best = {}
        for r in raw:
            k = f"{r['source']}/{r['kind']}"
            best[k] = "full" if r.get("scope") == "full" or best.get(k) == "full" else (best.get(k) or r.get("scope"))
        for r in raw:
            k = f"{r['source']}/{r['kind']}"
            if r.get("scope") != best[k] or (str(r.get("saved_at") or ""), str(r.get("query_id") or "")) != last[(r["source"], r["kind"], r.get("scope"))]:
                continue
            x = lake.setdefault(k, {"scope": r.get("scope"), "query_id": r.get("query_id"), "sql_file": r.get("sql_file"), "rows": [], "n": 0})
            x["rows"].append(data(r))
            x["n"] = max(x["n"] + 1, int(r.get("n") or 0))
        ev["_LAKE"] = lake
    return ev


def load(rs, run, state):
    """{table: [row dicts]} for this run id, plus '_read_at' and '_source'. Empty dict when nothing was recorded."""
    run_id = (state or {}).get("run_id")
    snap = run / "evidence" / "snapshot.json"
    if not run_id or rs.get("mode") == "framework" or os.environ.get("DPF_OFFLINE"):
        return _read_snapshot(snap)
    try:
        from common import connect
        runloc = location(rs, None, "run")
        cur = connect(rs).cursor()
        ev = {}
        for t in TABLES:
            try:
                if t == "ANALYSIS_RESULTS":   # can be large: one summary row per saved result, its latest save only
                    cur.execute(f"select result_id, any_value(section) section, any_value(purpose) purpose, any_value(sql_file) sql_file, "
                                f"count(*) result_rows, any_value(query_id) query_id, max(saved_at) saved_at from (select * from {runloc}.{t} "
                                f"where run_id = %s qualify {_LATEST_R}) group by 1 order by 2, 1", (run_id,))
                elif t == "CONCLUSIONS":   # current rows only
                    cur.execute(f"select * from {runloc}.{t} where run_id = %s and superseded_at is null", (run_id,))
                else:
                    cur.execute(f"select * from {runloc}.{t} where run_id = %s", (run_id,))
            except Exception as e:
                if t in OPTIONAL and (getattr(e, "errno", None) == 2003 or "does not exist" in str(e)):
                    ev[t] = []
                    continue
                raise
            cols = [c[0].lower() for c in cur.description]
            ev[t] = [{k: _jsonable(v) for k, v in zip(cols, r)} for r in cur.fetchall()]
        ev["_RESULTS"], ev["_LAKE"] = _result_rows(cur, runloc, run_id, run, ev.get("ANALYSIS_RESULTS"))
        ev["_read_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        ev["_source"] = f"{runloc} (run {run_id})"
        if any(ev[t] for t in TABLES):
            snap.parent.mkdir(exist_ok=True)
            snap.write_text(json.dumps(ev, indent=1, default=str))
        return ev
    except Exception as e:   # no connection, no table yet: the last snapshot, and say so
        reason = " ".join(str(e).split())[:160] or type(e).__name__
        print(f"  WARN evidence not read from Snowflake ({type(e).__name__}: {reason}); using {snap.name if snap.exists() else 'nothing'}")
        ev = _read_snapshot(snap)
        if ev:
            ev["_source"] = f"snapshot (stale: {reason})"
        return ev


# the latest save of a result: a re-saved result is not merged with its earlier rows
_LATEST_R = "query_id = first_value(query_id) over (partition by result_id order by saved_at desc, query_id desc)"
_LATEST_L = "query_id = first_value(query_id) over (partition by source, kind, scope order by saved_at desc, query_id desc)"


def referenced_ids(run):
    """(R ids, L source/kind ids) referenced on any gate's pages; None when no reference can be found."""
    if run is None:
        return None
    refs = {x for g in RESULT_FILES for x in references(run, g)}
    if not refs:
        return None
    return {i for k, i in refs if k == "R"}, {i for k, i in refs if k == "L"}


def _result_rows(cur, runloc, run_id, run=None, summary=None):
    """The saved rows behind references: {result_id: {query_id, sql_file, purpose, rows, n}} and
    {source/kind: {scope, query_id, sql_file, rows, n}} (the full scope when both were saved). Rows are read only for
    results a gate's pages reference (all when none can be found); n, the true row count, for every result."""
    res, lake = {}, {}
    want = referenced_ids(run)
    for s in summary or []:
        res[s["result_id"]] = {"query_id": s.get("query_id"), "sql_file": s.get("sql_file"), "purpose": s.get("purpose"),
                               "rows": [], "n": int(s.get("result_rows") or 0)}
    try:
        only, args = "", [run_id]
        if want is not None:
            ids = sorted(want[0]) or [""]
            only, args = f" and result_id in ({', '.join(['%s'] * len(ids))})", args + ids
        cur.execute(f"select result_id, query_id, sql_file, purpose, row_data from {runloc}.ANALYSIS_RESULTS "
                    f"where run_id = %s{only} qualify seq <= {RESULT_ROWS} and {_LATEST_R} order by result_id, seq", tuple(args))
        for rid, qid, f, purpose, row in cur.fetchall():
            r = res.setdefault(rid, {"query_id": qid, "sql_file": f, "purpose": purpose, "rows": [], "n": 0})
            r["rows"].append(json.loads(row) if isinstance(row, str) else row)
            r["n"] = max(r["n"], len(r["rows"]))
    except Exception as e:
        print(f"  WARN saved analysis results not read ({' '.join(str(e).split())[:160]})")
    try:
        cur.execute(f"select source, kind, scope, query_id, sql_file, row_data, n from (select *, count(*) over (partition by source, kind, scope, query_id) n "
                    f"from {runloc}.LAKE_RESULTS where run_id = %s qualify {_LATEST_L}) "
                    f"qualify seq <= {RESULT_ROWS} and dense_rank() over (partition by source, kind "
                    "order by iff(scope = 'full', 0, 1)) = 1 order by source, kind, seq", (run_id,))
        for src, kind, scope, qid, f, row, cnt in cur.fetchall():
            r = lake.setdefault(f"{src}/{kind}", {"scope": scope, "query_id": qid, "sql_file": f, "rows": [], "n": int(cnt or 0)})
            if want is None or f"{src}/{kind}" in want[1]:
                r["rows"].append(json.loads(row) if isinstance(row, str) else row)
    except Exception as e:
        print(f"  WARN saved gap analysis results not read ({' '.join(str(e).split())[:160]})")
    return res, lake


REF = re.compile(r"\{\{([RL]):([^}.#|]+)(?:\.([A-Za-z0-9_]+))?(?:#(rows|\d+))?(?:\|([A-Za-z0-9_]+)=([^}]*))?\}\}")


def _fmt(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):   # a number the query cast to text
        v = float(v) if "." in v else int(v)
    if isinstance(v, (int, float)):
        if float(v).is_integer():
            return f"{int(v):,}"
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    return "null" if v is None else str(v)


def _upper_rows(r):
    """The result's rows with upper-case column names, built once per result."""
    if "_U" not in r:
        r["_U"] = [{k.upper(): v for k, v in (x or {}).items()} for x in r.get("rows") or []]
    return r["_U"]


def _num(v):
    try:
        return float(str(v).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _same(a, b):
    """A KEY=value match: numerically when both sides are numbers, else as text."""
    x, y = _num(a), _num(b)
    if x is not None and y is not None:
        return x == y
    return str(a).strip() == str(b).strip()


def ref_target(m, ev):
    """(result id for the anchor, saved result or None) of a reference: L references are L-<source>-<kind>."""
    kind, rid = m.group(1), m.group(2).strip()
    src = (ev.get("_RESULTS") if kind == "R" else ev.get("_LAKE")) or {}
    return (rid if kind == "R" else "L-" + rid.replace("/", "-")), src.get(rid)


def resolve(m, ev):
    """(text, query_id, missing): the value a reference points to, or why it is missing."""
    kind, rid, col, nth, key, val = m.groups()
    _, r = ref_target(m, ev)
    if not r:
        return None, None, f"no saved result {kind}:{rid}"
    rows = _upper_rows(r)
    total = max(int(r.get("n") or 0), len(rows))
    if nth == "0":
        return None, None, f"{kind}:{rid}#0: rows count from 1"
    if nth == "rows":
        if col:
            return None, None, f"{kind}:{rid}.{col}#rows: #rows is the row count and takes no column"
        return _fmt(total), r["query_id"], None
    beyond = f"beyond the {len(rows)} rows loaded (result has {total})"
    if not col:
        if not rows:
            return "(no rows)", r["query_id"], None
        cols = list(rows[0])
        esc = lambda v: _fmt(v).replace("|", "\\|").replace("\n", " ")
        t = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
        t += "".join("| " + " | ".join(esc(x.get(c)) for c in cols) + " |\n" for x in rows[:20])
        more = f"\n{total - 20} more rows in the Results tab.\n" if total > 20 else ""
        return "\n" + t + more, r["query_id"], None
    if key:
        val = (val or "").strip()
        rows = [x for x in rows if _same(x.get(key.upper()), val)]
    i = int(nth) - 1 if nth else 0
    if i >= len(rows):
        if total > len(_upper_rows(r)):
            return None, None, f"{kind}:{rid} {'row with ' + key + '=' + val if key else 'row ' + str(i + 1)} is {beyond}"
        return None, None, f"{kind}:{rid} has no row {'with ' + key + '=' + val if key else i + 1}"
    if col.upper() not in rows[i]:
        return None, None, f"{kind}:{rid} has no column {col.upper()} (it has {', '.join(list(rows[i])[:12])})"
    return _fmt(rows[i][col.upper()]), r["query_id"], None


def marker(qid, rid, sql_file):
    """The mark after a filled value: the renderer turns it into a link to #res-<anchor>, after escaping."""
    return f"\x01{qid or ''}\x03{rid}\x03{sql_file or ''}\x02"


def fill_refs(md, ev, problems=None):
    """Each {{R:...}} / {{L:...}} replaced by its saved value, marked with the query id; a missing one is marked and listed."""
    md = md or ""

    def sub(m):
        text, qid, missing = resolve(m, ev or {})
        line = md[md.rfind("\n", 0, m.start()) + 1:m.start()]
        if not missing and text.startswith("\n") and line.lstrip().startswith("|"):
            missing = f"whole-result reference inside a table row: {m.group(0)}"
        if missing:
            if problems is not None:
                problems.append(missing)
            return f"⚠ {missing}"
        rid, r = ref_target(m, ev or {})
        mark = marker(qid, rid, r.get("sql_file"))
        if text.startswith("\n"):
            return text + f"\nSaved result {rid}{mark}\n"
        return text + mark
    return REF.sub(sub, md)


ID_LIKE = re.compile(r"\b(?:20\d{6}|\d{4}-\d{2}-\d{2}"                                   # dates
                     r"|(?:DD|DQ|HG|L|H|X|C)-\d+[a-z]?|E\d\d|R\d+|Q\d+|A\d+[a-z]?|S\d+|D\d[a-z]?"   # ids with a known prefix
                     r"|(?i:gate|section|tab)\s+\d{1,2}"                                 # a gate or section by number
                     r"|\w*_\w*|[a-z_]*\d+[a-z_]*\.sql)\b")                             # snake_case names and sql files
STATUS_WORDS = re.compile(r"\b(CONFIRMED|REFUTED|PARTIAL)\b")


def _bare(text):
    """The text with what is not a measured number removed: references, code spans, links' targets, tags, ids, dates."""
    s = REF.sub(" ", text)
    s = re.sub(r"`[^`]*`", " ", s)                       # SQL and names in code spans
    s = re.sub(r"\]\([^)]*\)", "]", s)                   # link targets
    s = re.sub(r"<[^>]+>|https?://\S+", " ", s)          # anchors, tags, urls
    return ID_LIKE.sub(" ", s)


def untraced(md, assumptions=False):
    """Typed numbers on a results page (not an id, date, file or reference), in table cells and in prose (paragraphs,
    list items, card lines): each is a number with no saved result. In an assumptions table (assumptions=True, or a
    header naming the assumption) a typed CONFIRMED / REFUTED / PARTIAL in the Status column is one too."""
    out = []
    head, fence = None, False
    for line in (md or "").splitlines():
        s = line.strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence or not s or s.startswith("#"):
            head = None if not s.startswith("|") else head
            continue
        if s.startswith("|") and s.endswith("|"):
            if re.match(r"^\|[\s:|-]+\|$", s):
                continue
            masked = REF.sub("REF", s)   # a reference may contain | (KEY=value): mask it before splitting cells
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", masked[1:-1])]
            if head is None:
                head = cells
                continue
            label = re.sub(r"<[^>]+>", "", cells[0])[:40]
            for j, c in enumerate(cells):
                if j == 0 and head and head[0] in ("#", "") and re.fullmatch(r"\d{1,3}", c):
                    continue   # the row's number
                if re.search(r"\d", _bare(c.replace("REF", " "))):
                    out.append(f"{label}: {c[:60]}")
                hj = head[j] if j < len(head) else ""
                if (hj.lower() == "status" and (assumptions or any("assumption" in h.lower() for h in head))
                        and STATUS_WORDS.search(REF.sub(" ", c.replace("REF", " ")))):
                    out.append(f"{label}: typed status {c[:60]}")
            continue
        head = None
        s = re.sub(r"^(?:>\s*)?(?:[-*+]|\d+[.)])\s+", "", s)   # a list marker is not a number
        if re.search(r"\d", _bare(s)):
            out.append(f"{s[:40]}: {s[:60]}")
    return out


RESULT_FILES = {   # files whose tables and prose hold measured numbers: each number is a reference, never typed
    "scope": ["analysis/view_ranking.md", "gates/details/01_scope.md"],
    "framework": ["analysis/framework_rationale.md", "framework_rationale.md"],
    "design": ["analysis/assumptions.md", "analysis/rules.md", "analysis/dq_baseline.md", "analysis/findings.md",
               "design/design_decisions.md",  "gates/details/02_design.md"],
    "build": ["gates/details/03_build.md"],
    "parity": ["design/parity_ledger.md", "gates/details/04_parity.md"],
    "serve_govern": ["gates/details/05_serve_govern.md"],
}
RESULT_FILES["conventions"] = RESULT_FILES["framework"]       # the simplified gate names
RESULT_FILES["proof"] = RESULT_FILES["build"] + RESULT_FILES["parity"]
RESULT_FILES["release"] = RESULT_FILES["serve_govern"]


def untraced_files(run, gate=None):
    """{file: [typed numbers]} for the results files of one gate (or all), and its card."""
    out = {}
    gates = [gate] if gate else list(RESULT_FILES)
    for g in gates:
        files = list(RESULT_FILES.get(g, [])) + [str(p.relative_to(run)) for p in (run / "gates").glob(f"[0-9][0-9]_{g}.md")]
        for f in files:
            p = run / f
            if p.exists():
                xs = untraced(p.read_text(), assumptions=f.endswith("assumptions.md"))
                if xs:
                    out[f] = xs
    return out


def references(run, gate):
    """Every result reference in a gate's files: [(kind R|L, id)]."""
    refs = set()
    files = list(RESULT_FILES.get(gate, [])) + [str(p.relative_to(run)) for p in (run / "gates").glob(f"[0-9][0-9]_{gate}.md")]
    for f in files:
        p = run / f
        if p.exists():
            refs |= {(m.group(1), m.group(2).strip()) for m in REF.finditer(p.read_text())}
    return sorted(refs)


def results_md(ev):
    """The Results tab: every saved result of the run, by section, with its query id; then the gap analysis results."""
    R = ev.get("ANALYSIS_RESULTS") or []
    out = ""
    if R:
        out += "### Analysis results (RUN.ANALYSIS_RESULTS)\n" + table(
            ["Section", "Result", "What it shows", "Rows", "Query file", "Query id"],
            [[r["section"], f"`{r['result_id']}`", r.get("purpose") or "", n(r["result_rows"]), r.get("sql_file") or "",
              f"`{r.get('query_id') or ''}`"] for r in R])
    L = ev.get("_LAKE") or {}
    if L:
        out += "### Gap analysis results (RUN.LAKE_RESULTS)\n" + table(
            ["Source", "Kind", "Scope", "Rows", "Query file", "Query id"],
            [[k.split("/")[0], k.split("/")[1], v["scope"], n(v.get("n") or len(v["rows"])), v["sql_file"], f"`{v['query_id']}`"] for k, v in sorted(L.items())])
    return out


def res_anchor(rid):
    """The anchor of a saved result on the Results tab: #res-<anchor>."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(rid))


def _rests_on(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return [x for x in v or [] if isinstance(x, dict)]


def conclusions_md(ev):
    """RUN.CONCLUSIONS (current rows): each conclusion, who decided it and the saved results it rests on."""
    C = sorted([r for r in ev.get("CONCLUSIONS") or [] if not r.get("superseded_at")], key=lambda r: str(r.get("conclusion_id")))
    if not C:
        return ""
    rows, bare = [], []
    for r in C:
        links = []
        for x in _rests_on(r.get("rests_on")):
            k = str(x.get("kind") or x.get("KIND") or "R").upper()
            i = str(x.get("id") or x.get("ID") or "")
            rid = i if k == "R" or i.startswith("L-") else "L-" + i.replace("/", "-")
            col = x.get("column") or x.get("COLUMN")
            links.append(f"[{rid}{'.' + col if col else ''}](#res-{res_anchor(rid)})")
        if not links:
            bare.append(r["conclusion_id"])
        rows.append([f"<a id='c-{r['conclusion_id']}'></a>{r['conclusion_id']}", r.get("kind") or "", r.get("statement") or "",
                     r.get("status") or "", r.get("decided_by") or "", ", ".join(links) or "⚠ rests on no saved result", r.get("gate") or ""])
    return ("### Conclusions (RUN.CONCLUSIONS)\n" + table(["Id", "Kind", "Statement", "Status", "Decided by", "Rests on", "Gate"], rows)
            + (f"Resting on no saved result: {', '.join(bare)}.\n" if bare else ""))


def evidence_queries_md(ev):
    """RUN.EVIDENCE_QUERIES: every evidence query of the run, its file and query id."""
    Q = sorted(ev.get("EVIDENCE_QUERIES") or [], key=lambda r: str(r.get("evidence_id")))
    if not Q:
        return ""
    return "### Evidence queries (RUN.EVIDENCE_QUERIES)\n" + table(
        ["Id", "Section", "Purpose", "Query file", "Query id"],
        [[f"<a id='ev-{r['evidence_id']}'></a>{r['evidence_id']}", r.get("section") or "", r.get("purpose") or "", r.get("sql_file") or "",
          f"`{r.get('query_id') or ''}`"] for r in Q])


def lake_detail_md(ev):
    """The gap analysis findings beyond readiness: how each source was compared, the filters and amounts missing,
    the logic found in the data, and every hypothesis with its verdict."""
    L = ev.get("_LAKE") or {}
    S = {r["source"]: r for r in ev.get("LAKE_SOURCES") or []}
    by = lambda kind: {k.split("/")[0]: v for k, v in L.items() if k.endswith("/" + kind)}
    out = ""
    if S:
        imp = by("rows_impact")
        rows = []
        for src, r in S.items():
            i = ({k.upper(): v for k, v in (imp.get(src) or {}).get("rows", [{}])[0].items()} if imp.get(src) else {})
            rows.append([sname(src), r.get("compared_on") or "—", n(i.get("LANDING_ROWS")), n(i.get("LANDING_ONLY_ROWS")),
                         gbp(i.get("LANDING_ONLY_AMOUNT")) if i.get("MEASURE") else "—", r["status"]])
        out += "### How each source was compared\n" + table(
            ["Source", "Compared on", "Landing rows compared", "Missing from the lake", "Amount missing", "Status"], rows)
        out += ("A sample (three business dates, a key slice) can find a gap; only the full history clears a source for the lake.\n")
    flt = by("rows_filter")
    fr = [[sname(src), x.get("LANDING_COL"), _fmt(x.get("VALUE")), n(x.get("LANDING_ONLY_ROWS")), f"{float(x.get('SHARE_OF_ALL_MISSING') or 0):.0%}"]
          for src, v in flt.items() for x in ({k.upper(): w for k, w in y.items()} for y in v["rows"][:5])]
    if fr:
        out += "### What the missing rows have in common (the likely filter)\n" + table(
            ["Source", "Landing column", "Value", "Rows missing", "Share of the missing rows"], fr)
    lk, fm, cd = by("explain_lookup"), by("explain_formula"), by("explain_condition")
    er = []
    for src, v in lk.items():
        for x in ({k.upper(): w for k, w in y.items()} for y in v["rows"]):
            er.append([sname(src), x.get("LANDING_COL"), f"lookup on {x.get('LAKE_COL')} ({n(x.get('X_VALUES'))} values)", x.get("VERDICT"), f"{float(x.get('PURITY') or 0):.2%}"])
    for src, v in fm.items():
        for x in ({k.upper(): w for k, w in y.items()} for y in v["rows"]):
            if x.get("FORMULA"):
                er.append([sname(src), x.get("LANDING_COL"), f"formula {x.get('FORMULA')}", x.get("VERDICT"), f"{float(x.get('COVERAGE') or 0):.2%}"])
    for src, v in cd.items():
        for x in ({k.upper(): w for k, w in y.items()} for y in v["rows"]):
            if x.get("VERDICT") == "SPLITS":
                er.append([sname(src), x.get("LANDING_COL"), f"depends on {x.get('COND_COL')}" + (f" (differs for {x.get('VALUES_WHERE_DIFFERENT')})" if x.get("VALUES_WHERE_DIFFERENT") else ""), "SPLITS", ""])
    if er:
        out += "### The load's logic, found in the data\n" + table(["Source", "Landing column", "Finding", "Verdict", "Coverage"], er)
        out += "Each finding is a lead; it becomes a rule only when its hypothesis is confirmed (below).\n"
    hy = by("hypothesis")
    hr = [[sname(src), x.get("HYPOTHESIS"), x.get("LANDING_COL"), x.get("SOURCE_OF_RULE"), f"{n(x.get('MATCHED'))} of {n(x.get('N'))}", x.get("VERDICT")]
          for src, v in hy.items() for x in ({k.upper(): w for k, w in y.items()} for y in v["rows"])]
    if hr:
        out += "### Hypotheses tested on the data\n" + table(["Source", "Hypothesis", "Landing column", "From", "Reproduced", "Verdict"], hr)
        out += "From: abinitio (the load's own transform), reference (a reference table), agent (read from the results above).\n"
    return out


def gap_register_md(ev):
    """The gap register from RUN.LAKE_GAPS, each gap with the saved results behind it."""
    G = ev.get("LAKE_GAPS") or []
    if not G:
        return ""
    return "### Gap register (RUN.LAKE_GAPS)\n" + table(
        ["Gap", "Source", "Type", "Landing", "Lake", "Evidence", "Results", "Effect", "Fix or rule", "Owner"],
        [[g["gap_id"], sname(g["source"]), g["gap_type"], g.get("landing") or "", g.get("lake_column") or "none", g.get("evidence") or "",
          g.get("results") or "", g["effect"], g.get("fix_or_rule") or "", g.get("fix_owner") or ""] for g in G])


def gbp(v, short=False):
    """One money format: £ with thousands and 2 dp in tables; £m / £bn in tiles."""
    if v is None or v == "":
        return "—"
    f = float(v)
    if short:
        return f"£{f / 1e9:,.3f}bn" if abs(f) >= 1e9 else (f"£{f / 1e6:,.1f}m" if abs(f) >= 1e6 else f"£{f:,.2f}")
    return f"-£{abs(f):,.2f}" if f < 0 else f"£{f:,.2f}"


KIND_TITLE = {"feed": "Landing feeds (read-only)", "job": "Batch jobs", "mart": "Staging and mart tables the jobs write",
              "view": "Consumer views reports read"}


def report_readers(ev):
    """Names that mark a view as read by a report: the report tools and reports in RUN.REPORT_MIGRATION and the REPORT
    nodes of RUN.ESTATE_LINEAGE. Empty when neither is recorded (then every view counts as read)."""
    names = set()
    for r in ev.get("REPORT_MIGRATION") or []:
        names |= {str(r.get(k)) for k in ("tool", "report_id", "report_name") if r.get(k)}
    for r in ev.get("ESTATE_LINEAGE") or []:
        if r.get("to_layer") == "REPORT":
            names.add(str(r["to_object"]))
    return names or {""}


def today_md(ev):
    """The legacy estate as it runs today, one table per kind, then what is wrong with it."""
    R = sorted(ev.get("ESTATE_INVENTORY") or [], key=lambda r: r["seq"])
    if not R:
        return ""
    out = ""
    for kind, title in KIND_TITLE.items():
        rows = [r for r in R if r["kind"] == kind]
        if kind == "view":
            read = report_readers(ev)
            helper = [r for r in rows if not any(t and t in str(r["feeds_into"]) for t in read)]
            rows = [r for r in rows if r not in helper]
        if not rows:
            continue
        if kind == "job":
            body = table(["Job", "What it does", f"Statements ({business_date(ev) or 'business date'})", "Writes"],
                         [[r["object_name"].replace("CMA_LQMI_", ""), r["what_it_does"], n(r["row_count"]), r["feeds_into"]] for r in rows])
        elif kind == "view":
            vname = lambda r: r["object_name"].split(".", 1)[-1] + (" (" + r["object_name"].split(".")[0].split("_")[-1] + ")" if r["object_name"].split(".")[0].endswith(("_BI", "_RFB")) else "")
            body = table(["View", "What it holds", "Rows on the business date", "Columns", "Read by"],
                         [[vname(r), r["what_it_does"], n(r["row_count"]), n(r["column_count"]), r["feeds_into"]] for r in rows])
            if helper:
                body += "Also in the schema, read by no report: " + "; ".join(f"{vname(r)} ({r['what_it_does'].split(';')[0].lower()})" for r in helper) + ".\n"
        else:
            body = table(["Table", "What it holds", "Rows", "Columns", "Read by" if kind == "mart" else "Read by job"],
                         [[r["object_name"], r["what_it_does"], n(r["row_count"]), n(r["column_count"]), r["feeds_into"]] for r in rows])
        out += f"### {title} ({len(rows)})\n" + body
    return out + source_line(ev, "E09")


def problems_md(ev):
    R = sorted([r for r in ev.get("ESTATE_INVENTORY") or [] if r["kind"] == "problem"], key=lambda r: r["seq"])
    if not R:
        return ""
    return ("### What is wrong today\n"
            + table(["#", "Problem", "What happens today", "Why it matters", "Answered by"],
                    [[i + 1, r["object_name"], r["what_it_does"], r["problem"], r["decision_id"]] for i, r in enumerate(R)])
            + "Each problem is answered by a design decision (next tab): what the target does instead, and why.\n")


def lineage_md(ev):
    R = sorted(ev.get("COLUMN_LINEAGE") or [], key=lambda r: r["seq"])
    if not R:
        return ""
    rows = [[r["legacy_column"], r["read_by"], r["today_in_words"], r["rule_now_in_words"], r["rule_layer"],
             f"{r['target_table'].lower()}.{r['target_column'].lower()}" + ("" if r["target_found"] != "NOT FOUND" else " ❌ not built"),
             r["semantic_field"] or "—", r["change"], r["decision_id"] or ""] for r in R]
    found = sum(r["target_found"] != "NOT FOUND" for r in R)
    return (f"### Every column reports read: today, and where it comes from now ({found} of {len(R)} target columns found in the built objects)\n"
            + table(["Legacy column", "Read by", "Today", "Now", "Rule lives in", "Target column", "Semantic view field", "What changes", "Decision"], rows)
            + source_line(ev, "E10"))


def trace_md(ev, report=None):
    T = sorted(ev.get("REPORT_TRACE") or [], key=lambda r: r.get("seq") or 0)
    report = report or (T[0]["report_id"] if T else None)
    R = [r for r in T if r["report_id"] == report]
    if not R:
        return ""
    path = {s: [r for r in sorted(R, key=lambda x: x["seq"]) if r["part"] == "path" and r["side"] == s] for s in ("today", "new")}
    rows = [[a["label"], a["detail"], b["detail"]] for a, b in zip(path["today"], path["new"])]
    q = {r["side"]: r["detail"] for r in R if r["part"] == "query"}
    res = sorted([r for r in R if r["part"] == "result"], key=lambda x: x["seq"])
    eq = sum(r["side"] == "equal" for r in res)
    out = (f"### One report end to end: {report} ({eq} of {len(res)} result rows equal)\n"
           + table(["Step", "Today", "On the product"], rows)
           + f"**Query today:** `{q.get('today', '')}`\n\n**The same question on the product:** `{q.get('new', '')}`\n\n"
           + table(["Group", "Legacy", "New", "Equal"],
                   [[r["label"]] + [x.strip().removeprefix("legacy ").removeprefix("new ") for x in r["detail"].split("|")] + [yes(r["side"] == "equal")] for r in res])
           + source_line(ev, "E11"))
    return out


def model_notes_md(ev):
    """What the evidence measured about the drawn model: keys and versions of the dimensions, rows on the business date."""
    F = facts(ev)
    keys = [k for k in ("rows_new_bd", "dim_account_keys", "dim_account_versions") if k in F]
    if not keys:
        return ""
    return ("### The model, measured\n" + table(["Measure", "Value"], [[F[k].get("label") or k, fact(F, k)] for k in keys])
            + source_line(ev, "E07"))


def principles_md(ev):
    R = sorted(ev.get("PRINCIPLE_CHECK") or [], key=lambda r: r["principle_id"])
    if not R:
        return ""
    mark = {"met": "✅ met", "partly": "⚠ partly", "not met": "❌ not met"}
    return (f"### Against the estate's modelling principles ({sum(r['result'] == 'met' for r in R)} of {len(R)} met)\n"
            + table(["Principle", "Result", "How the build does it, or the gap", "Measured", "Item"],
                    [[f"{r['principle_id']} {r['principle']}", mark.get(r["result"], r["result"]), r["how"], r["measured"], r["gap_id"] or ""] for r in R])
            + source_line(ev, "E12"))


def blocker(reason):
    """What stops a report, from its readiness reason: the clause after 'but' or after the last colon."""
    r = str(reason or "")
    if " but " in r:
        r = r.split(" but ", 1)[1]
    elif ": " in r:
        r = r.rsplit(": ", 1)[1]
    return r.split(";")[0].strip().rstrip(".")[:110]


def reports_short_md(ev):
    R = sorted(ev.get("REPORT_MIGRATION") or [], key=lambda r: (not r["ready"], r["report_id"]))
    if not R:
        return ""
    return (f"### Reports: {sum(bool(r['ready']) for r in R)} of {len(R)} can move off AIM-V now\n"
            + table(["Report", "Ready", "What stops it"], [[r["report_id"] + " · " + r["report_name"], yes(r["ready"]), blocker(r["reason"]) if not r["ready"] else "—"] for r in R])
            + (f"Owner of every report: {R[0]['owner_role']}.\n" if len({r['owner_role'] for r in R}) == 1 else ""))


RANK = ((r"mask|breach|personal|tokeni", 1), (r"recorded as|did not happen|was not report", 2), (r"answered by one|sign-?off|approv", 3),
        (r"classif|national_identifier", 4), (r"lineage", 5), (r"blocked|cannot read|grant", 6), (r"accept|confirm", 8))


def before_production_items(ev):
    """(id, what, owner) for every open exception and carried item, most serious first: a control not built, a step
    recorded that did not happen and missing sign-off before data questions and confirmations."""
    rank = lambda w: next((p for rx, p in RANK if re.search(rx, w, re.I)), 7)
    ex = [(r["exception_id"], r["what"], r.get("owner_role", "")) for r in ev.get("EXCEPTIONS") or [] if r["status"] == "open"]
    ci = [(r["item_id"], r["what"], r.get("owner_role") or "") for r in ev.get("CARRIED_ITEMS") or [] if r["status"] == "open"]
    return sorted(ex + ci, key=lambda x: (rank(x[1]), x[0]))


def before_production_md(ev):
    """Open items that must close before production, most serious first."""
    items = before_production_items(ev)
    if not items:
        return ""
    return ("### Before production\n" + table(["#", "Item", "Owner", "Id"], [[i + 1, (w[:200] + ("…" if len(w) > 200 else "")), o or "—", k] for i, (k, w, o) in enumerate(items)])
            + "Status and the full text: tab 06 Handover.\n")


LINEAGE_LAYERS = [("LANDING", "Landing feeds (legacy, read-only)"), ("FDP", "FDP · one model per feed"),
                  ("BDP", "BDP · shared and domain"), ("UC", "Use case"), ("SEMANTIC", "Semantic view"),
                  ("FACADE", "Facades (testing)"), ("REPORT", "Reports and agent")]


def design_lineage_mmd(ev):
    """Mermaid flowchart of the designed lineage, one column per layer, feed to report. Solid: approved at gate 02;
    dashed: added later (named in the edge's added_at), so the gap between design and build stays visible."""
    R = sorted(ev.get("DESIGN_LINEAGE") or [], key=lambda r: r["seq"])
    if not R:
        return ""
    nid = lambda layer, obj: re.sub(r"\W", "_", f"{layer}_{obj}")
    nodes = {}
    for r in R:
        nodes.setdefault(r["from_layer"], {})[r["from_object"]] = 1
        nodes.setdefault(r["to_layer"], {})[r["to_object"]] = 1
    g = ['%%{init: {"flowchart": {"useMaxWidth": false, "nodeSpacing": 18, "rankSpacing": 70}}}%%', "flowchart LR"]
    for layer, title in LINEAGE_LAYERS:
        if layer not in nodes:
            continue
        g.append(f'  subgraph L_{layer}["{title}"]')
        g.append("    direction TB")
        shape = ("[[", "]]") if layer == "CONTRACT" else (("([", "])") if layer == "REPORT" else ("[", "]"))
        g += [f'    {nid(layer, o)}{shape[0]}"{o}"{shape[1]}' for o in nodes[layer]]
        g.append("  end")
    for r in R:
        arrow = "-->" if r["added_at"] == "gate 02" else "-.->"
        g.append(f"  {nid(r['from_layer'], r['from_object'])} {arrow} {nid(r['to_layer'], r['to_object'])}")
    return "\n".join(g)


TODAY_LAYERS = [("FEED", "Landing feeds"), ("JOB", "Batch jobs"), ("STAGING", "Staging tables"), ("MART", "Marts"),
                ("VIEW", "Consumer views"), ("REPORT", "Reports")]


def _flow(edges, layers, prefix, solid=lambda r: True):
    """A table-level flowchart: one box per table, a column per layer, every edge."""
    nid = lambda layer, obj: re.sub(r"\W", "_", f"{prefix}{layer}_{obj}")
    nodes = {}
    for r in edges:
        nodes.setdefault(r["from_layer"], {})[r["from_object"]] = 1
        nodes.setdefault(r["to_layer"], {})[r["to_object"]] = 1
    g = []
    for layer, title in layers:
        if layer not in nodes:
            continue
        g.append(f'  subgraph {prefix}L_{layer}["{title}"]')
        g.append("    direction TB")
        shape = {"CONTRACT": ("[[", "]]"), "REPORT": ("([", "])"), "JOB": ("{{", "}}")}.get(layer, ("[", "]"))
        g += [f'    {nid(layer, o)}{shape[0]}"{o}"{shape[1]}' for o in nodes[layer]]
        g.append("  end")
    for r in edges:
        g.append(f"  {nid(r['from_layer'], r['from_object'])} {'-->' if solid(r) else '-.->'} {nid(r['to_layer'], r['to_object'])}")
    return g, nid


def today_lineage_mmd(ev):
    """Today's estate at table level, from RUN.ESTATE_LINEAGE: feed -> batch job -> staging -> mart -> view -> report."""
    R = sorted(ev.get("ESTATE_LINEAGE") or [], key=lambda r: r["seq"])
    if not R:
        return ""
    g, _ = _flow(R, TODAY_LAYERS, "t")
    return "\n".join(['%%{init: {"flowchart": {"useMaxWidth": false, "nodeSpacing": 16, "rankSpacing": 70}}}%%', "flowchart LR"] + g)


def end_to_end_mmd(ev):
    """Today and the product in one table-level picture. Both start at the same landing feeds and end at the same reports:
    today's batch path (jobs, marts, views) and the designed path (FDP to semantic view) run between them."""
    T = sorted(ev.get("ESTATE_LINEAGE") or [], key=lambda r: r["seq"])
    D = sorted(ev.get("DESIGN_LINEAGE") or [], key=lambda r: r["seq"])
    if not (T and D):
        return ""
    fix = lambda l: "LANDING" if l == "FEED" else (l if l in ("LANDING", "REPORT") else "T_" + l)
    T = [{**r, "from_layer": fix(r["from_layer"]), "to_layer": fix(r["to_layer"]), "added_at": "today"} for r in T]
    layers = ([("LANDING", "Landing feeds (both paths)")]
              + [("T_" + l, "Today · " + t) for l, t in TODAY_LAYERS if l not in ("FEED", "REPORT")]
              + [(l, "New · " + t) for l, t in LINEAGE_LAYERS if l not in ("LANDING", "REPORT")]
              + [("REPORT", "Reports (both paths)")])
    g, _ = _flow(T + D, layers, "e", solid=lambda r: r["added_at"] in ("today", "gate 02"))
    return "\n".join(['%%{init: {"flowchart": {"useMaxWidth": false, "nodeSpacing": 14, "rankSpacing": 60}}}%%', "flowchart LR"] + g)


def er_from_models(models, rels):
    """erDiagram with attributes: models = {name: [(column, type, PK|FK|"", comment)]}, rels = [(parent, child, label)]."""
    ty = lambda t: re.sub(r"[^A-Za-z0-9_]", "_", str(t or "string").split("(")[0].lower()) or "string"
    g = ["erDiagram"]
    for n, cols in models.items():
        g.append(f"    {re.sub(chr(92) + 'W', '_', n)} {{")
        for c, t, k, note in cols:
            g.append(f'        {ty(t)} {re.sub(chr(92) + "W", "_", c)}{" " + k if k else ""}' + (f' "{str(note)[:40].replace(chr(34), chr(39))}"' if note else ""))
        g.append("    }")
    for parent, child, label in rels:
        g.append(f'    {re.sub(chr(92) + "W", "_", parent)} ||--o{{ {re.sub(chr(92) + "W", "_", child)} : "{label}"')
    return "\n".join(g)


def design_lineage_note(ev):
    R = ev.get("DESIGN_LINEAGE") or []
    late = [f"{r['from_object']} → {r['to_object']} ({r['added_at']})" for r in sorted(R, key=lambda r: r.get("seq") or 0)
            if r["added_at"] != "gate 02"]
    open_ex = sorted(r["exception_id"] for r in ev.get("EXCEPTIONS") or [] if r.get("status") == "open")
    feeds = len({r["from_object"] for r in R if r["from_layer"] == "LANDING"})
    return (f"Every one of the {feeds} landing feeds to the reports, as designed at gate 02. Solid lines: approved at gate 02. "
            + (f"Dashed lines, added after gate 02: {'; '.join(late)}. " if late else "")
            + (f"Open exceptions: {', '.join(open_ex)}. " if open_ex else "")
            + "Every object shown was found in Snowflake after the build (evidence E13).")


SOURCE_NAMES = {"cba_account": "CBA accounts", "cba_balance": "CBA balances", "gtx_account": "GTX accounts", "gtx_balance": "GTX balances",
                "lms_account": "LMS accounts", "lms_structure": "LMS netting structures", "rate": "Interest rates",
                "customer_xref": "Customer cross-reference", "fx_rate": "FX rates", "ref_product": "Product reference",
                "ref_profit_centre": "Profit centre reference"}
GAP_WORDS = {"missing_history": "history missing", "missing_column": "column missing", "missing_rows": "rows missing",
             "transformed_values": "values changed", "grain_mismatch": "wrong grain", "late_arrival": "arrives late",
             "unexplained_difference": "unexplained difference", "renamed_column": "renamed only", "written_by_sas": "written by SAS"}
STATUS_MARK = {"BLOCKED": "❌ BLOCKED", "READY WITH RULES": "⚠ READY WITH RULES", "READY": "✅ READY"}


def sname(s):
    return SOURCE_NAMES.get(s, s.replace("_", " "))


def lake_answer(ev):
    """(headline html-free text, facts) for the tab's answer box."""
    S = ev.get("LAKE_SOURCES") or []
    G = ev.get("LAKE_GAPS") or []
    if not S:
        return None
    ready = [s for s in S if s["status"] == "READY"]
    rules = [s for s in S if s["status"] == "READY WITH RULES"]
    blocked = [s for s in S if s["status"] == "BLOCKED"]
    return {"lake": S[0]["lake"], "sources": len(S), "ready": ready, "rules": rules, "blocked": blocked,
            "blocking": sum(g["effect"] == "blocking" for g in G), "rule": sum(g["effect"] == "rule" for g in G),
            "none": sum(g["effect"] == "none" for g in G), "gaps": len(G)}


def lake_compared_md(ev):
    S = sorted(ev.get("LAKE_SOURCES") or [], key=lambda r: r["seq"])
    if not S:
        return ""
    rows = [[sname(s["source"]), s["landing"].split(".", 2)[-1], (s["lake_table"] or "").split(".", 1)[-1] or "— not in the lake",
             f"{n(s['columns_mapped'])} of {n(s['columns_demanded'])}", s["columns_missing"] or "—"] for s in S]
    return ("### What we compared\n"
            + table(["Source", "AIM-V landing table", "Lake table", "Columns matched", "Not in the lake"], rows)
            + "For each source: the landing table the central FDP model reads today, the lake table that could replace it, and how many of "
              "the columns the model uses were found in the lake (the rest are keys and dates, used to line rows up). Columns were matched by "
              "their values, not their names, then compared on the same keys and dates. Lake database: " + f"`{S[0]['lake']}`.\n")


def lake_results_md(ev):
    S = sorted(ev.get("LAKE_SOURCES") or [], key=lambda r: r["seq"])
    if not S:
        return ""
    rows = [[sname(s["source"]), STATUS_MARK.get(s["status"], s["status"]), s["rows_compared"] or "not compared (no lake table)",
             f"landing {s['landing_history'] or '—'} · lake {s['lake_history'] or '—'}",
             f"{n(s['values_equal'])} of {n(s['values_compared'])} equal" if s["values_compared"] else "—",
             f"{n(s['blocking_gaps'])} blocking" + (f", {n(s['rule_gaps'])} rule" if s["rule_gaps"] else "")] for s in S]
    return ("### The results, source by source\n"
            + table(["Source", "Status", "Rows: same keys on both sides?", "History: how far back, versions kept", "Values on matched keys", "Gaps"], rows)
            + "A source is READY when nothing blocks it, READY WITH RULES when FDP must apply a rule to the lake data, BLOCKED when the lake "
              "lacks something the product needs. 'rows per key' 1.00 means the lake keeps only the current state.\n" + source_line(ev, "E14"))


def lake_gaps_by_source(ev):
    """[(title, markdown, status)] one per source: its gaps in plain words."""
    S = sorted(ev.get("LAKE_SOURCES") or [], key=lambda r: r["seq"])
    G = ev.get("LAKE_GAPS") or []
    out = []
    for s in S:
        gs = [g for g in G if g["source"] == s["source"] and g["effect"] != "none"]
        ok = [g for g in G if g["source"] == s["source"] and g["effect"] == "none"]
        body = ""
        if gs:
            body += table(["Gap", "What is wrong", "Evidence", "Needed by", "Fix", "Owner"],
                          [[g["gap_id"], f"{GAP_WORDS.get(g['gap_type'], g['gap_type'])}: {g['landing']}", g["evidence"].split(" (r_")[0], g["needed_by"],
                            g["fix_or_rule"], g["fix_owner"]] for g in gs])
        if ok:
            body += "Matches the landing layer: " + "; ".join(f"{g['gap_id']} {g['evidence'].split(' (r_')[0]}" for g in ok) + ".\n"
        out.append((f"{sname(s['source'])} · {STATUS_MARK.get(s['status'], s['status'])}", body or "No gaps.\n", s["status"]))
    return out


def lake_rules_md(ev):
    G = [g for g in ev.get("LAKE_GAPS") or [] if g["effect"] == "rule"]
    if not G:
        return ""
    return ("### Rules the lake already applies, or that FDP must apply\n"
            + table(["Gap", "Source", "Column", "Rule", "Evidence"],
                    [[g["gap_id"], sname(g["source"]), g["landing"], g["fix_or_rule"], g["evidence"].split(" (r_")[0]] for g in G])
            + "When a source moves to the lake, FDP must not rebuild a legacy rule the lake already applies, and must add the ones it does not.\n")


def lake_requests_md(ev):
    G = [g for g in ev.get("LAKE_GAPS") or [] if g["effect"] == "blocking"]
    if not G:
        return ""
    weight = lambda g: (-len(str(g["needed_by"]).split(",")), g["gap_id"])
    return (f"### What the hydration team must change ({len(G)} change requests, most needed first)\n"
            + table(["#", "Change", "Source", "Unblocks", "Rows affected"],
                    [[i + 1, g["fix_or_rule"], sname(g["source"]), g["needed_by"], g["rows_affected"] or "—"] for i, g in enumerate(sorted(G, key=weight))]))


def facts(ev):
    return {r["fact_key"]: r for r in ev.get("RUN_FACTS") or []}


def n(v, dp=0):
    if v is None or v == "":
        return "—"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:,.{dp}f}" if dp or f != int(f) else f"{int(f):,}"


def fact(F, k, dp=0, default="—"):
    return n(F[k]["value_num"], dp) if k in F and F[k].get("value_num") is not None else default


def table(head, rows):
    if not rows:
        return ""
    esc = lambda c: str("" if c is None else c).replace("|", "\\|").replace("\n", " ")
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]) + "\n"


def yes(b):
    return "✅" if b is True else ("❌" if b is False else "—")


def source_line(ev, *ids):
    """The evidence behind a table: 'E09 · <sql_file> · query <qid>', each linking to its row of the evidence log (#ev-E09)."""
    q = {r["evidence_id"]: r for r in ev.get("EVIDENCE_QUERIES") or []}
    bits = [f"[{i} · {q[i].get('sql_file') or '—'} · query {q[i].get('query_id') or '—'}](#ev-{i})" for i in ids if i in q]
    return ("*Evidence: " + "; ".join(bits) + ".*\n") if bits else ""


def business_date(ev):
    ds = [r["business_date"] for r in ev.get("RECON_FUNNEL") or []] or [r["business_date"] for r in ev.get("PARITY_BY_DATE") or []]
    return max(ds) if ds else None


def date_line(ev):
    F = facts(ev)
    if "parity_dates" not in F:
        return ""
    return (f"**Dates:** business date **{business_date(ev)}** (latest closed in the estate's batch clock). Parity covers "
            f"**{fact(F, 'parity_dates')} dates**, the ones both sides hold: {F['parity_dates']['label'].split('(', 1)[-1].rstrip(')')}. "
            "The new product keeps every daily date; the legacy views keep fewer (their retention).\n")


def open_items_md(ev, gate=None):
    """All open exceptions and carried items (no gate), or for a gate those raised at, due at or closed at it."""
    sec = GATE_SECTION.get(gate, gate)
    ex = [r for r in ev.get("EXCEPTIONS") or [] if (not sec and r["status"] == "open") or (sec and sec in str(r["gate"]) and r["status"] != "merged")]
    ci = [r for r in ev.get("CARRIED_ITEMS") or [] if (not sec and r["status"] == "open")
          or (sec and sec in (r["raised_gate"], r["due_gate"], r["closed_gate"]))]
    out = ""
    if ex:
        out += "### Exceptions to the process\n" + table(["Id", "Gate", "What happened", "Impact", "Owner", "Status"],
                                                          [[r["exception_id"], r["gate"], r["what"], r["impact"], r["owner_role"],
                                                            r["status"] + (f": {r['closed_note']}" if r.get("closed_note") else "")] for r in ex])
    if ci:
        out += "### Items carried between gates\n" + table(["Id", "Item", "Owner", "Raised at", "Due at", "Outcome", "Status"],
                                                           [[r["item_id"], r["what"], r.get("owner_role") or "—", r["raised_gate"], r["due_gate"] or "—", r["outcome"],
                                                             r["status"] + (f" (gate {r['closed_gate']})" if r.get("closed_gate") else "")] for r in ci])
    return out


def parity_md(ev):
    P = ev.get("PARITY_BY_DATE") or []
    if not P:
        return ""
    by = {}
    for r in P:
        by.setdefault(r["view_name"], []).append(r)
    bd = business_date(ev)
    rows = []
    for v, rs_ in sorted(by.items()):
        diff = [r for r in rs_ if r["legacy_rows"] != r["new_rows"] or r["legacy_amount"] != r["new_amount"]]
        last = next((r for r in rs_ if str(r["business_date"]) == str(bd)), None) or max(rs_, key=lambda r: str(r["business_date"]))
        rows.append([v.replace("LQMI_", ""), len(rs_), f"{sum(r['legacy_rows'] == r['new_rows'] for r in rs_)} of {len(rs_)}",
                     f"{sum(r['legacy_amount'] == r['new_amount'] for r in rs_)} of {len(rs_)}",
                     f"{n(last['legacy_rows'])} / {n(last['legacy_amount'], 2)}", f"{n(last['new_rows'])} / {n(last['new_amount'], 2)}",
                     "; ".join(f"{r['business_date']}: {n((r['new_rows'] or 0) - (r['legacy_rows'] or 0))} rows, "
                               f"{n((r['new_amount'] or 0) - (r['legacy_amount'] or 0), 2)} ({r['ledger_id'] or 'unexplained'})" for r in diff) or "none"])
    out = ("### Legacy vs new, every view and date\n"
           + table(["View", "Dates", "Rows equal", "Totals equal", f"Legacy on {bd}: rows / total", f"New on {bd}: rows / total", "Dates that differ (new − legacy)"], rows)
           + "Total = GBP ledger balance (netting: combined limit) on that date. Each date is compared on its own; a difference "
             "with a ledger id is explained in the parity ledger, and 'unexplained' blocks the gate.\n")
    return out + source_line(ev, "E01")


def funnel_md(ev):
    R = sorted(ev.get("RECON_FUNNEL") or [], key=lambda r: r["step_order"])
    if not R:
        return ""
    rows, prev = [], None
    for r in R:
        side = r["object_name"].endswith("_REJECTS")          # a side output, not a step of the main flow
        change = "" if prev is None or side or r["row_count"] is None else n(r["row_count"] - prev)
        rows.append([r["step_order"], r["layer"], r["object_name"], n(r["row_count"]), change,
                     (gbp(r["amount"]) if r["amount_currency"] == "GBP" else n(r["amount"], 2)) if r["amount"] is not None else "—", r["amount_currency"], r["reason"]])
        if not side and r["row_count"] is not None:
            prev = r["row_count"]
    return (f"### Balance funnel, landing to the legacy view ({R[0]['business_date']})\n"
            + table(["#", "Layer", "Object", "Rows", "Change", "Balance", "Currency", "Why"], rows)
            + source_line(ev, "E02"))


def repeat_md(ev):
    R = ev.get("REPEAT_RUNS") or []
    if not R:
        return ""
    by = {}
    for r in R:
        by.setdefault(r["repeat_run"], []).append(r)
    rows = [[k, v[0]["how"], f"{v[0]['pass_count']} / {v[0]['warn_count']} / {v[0]['error_count']}", len(v),
             f"{sum(bool(x['matches_r1']) for x in v)} of {len(v)}"] for k, v in sorted(by.items())]
    models = [[r["model"], n(r["row_count"]), n(r["distinct_keys"]), n(r["measure_sum"], 2), r["max_date"]]
              for r in sorted(by.get("R1", []), key=lambda x: x["model"])]
    return ("### Repeat runs (idempotent and incremental)\n"
            + table(["Run", "How", "Pass / warn / error", "Models checked", "Equal to R1"], rows)
            + "Each incremental model after R1 (R2 and R3 must be identical):\n"
            + table(["Model", "Rows", "Distinct keys", "Check total (all dates)", "Latest date"], models) + source_line(ev, "E03"))


def roles_md(ev):
    R = ev.get("ROLE_PROOF") or []
    if not R:
        return ""
    rows = [[re.sub(r"^.*?_CONSUMER_", "", r["role_name"] or ""), r["object_name"], n(r["row_count"]), r["entities"],
             (r["legacy_object"] or "—").split(".")[-1] + (f" ({n(r['legacy_rows'])})" if r["legacy_rows"] is not None else ""),
             yes(r["matches"]), r["note"] if "query" not in str(r["note"]) or "contract" in r["object_name"].lower() else ""]
            for r in sorted(R, key=lambda x: (x["role_name"], x["object_name"]))]
    return ("### What each consumer role sees, as that role\n"
            + table(["Role", "Object", "Rows", "Entities", "Legacy copy (rows)", "Equal", "Note"], rows) + source_line(ev, "E04"))


def reports_md(ev, short=False):
    R = sorted(ev.get("REPORT_MIGRATION") or [], key=lambda r: r["report_id"])
    if not R:
        return ""
    if short:
        rows = [[r["report_id"], r["report_name"], r["tool"], r["legacy_view"], r["owner_role"]] for r in R]
        return "### Reports this product replaces\n" + table(["Report", "What it shows", "Tool", "Legacy view", "Owner"], rows) + source_line(ev, "E05")
    rows = [[r["report_id"], r["report_name"], r["new_source"], "equal" if r["replay_result"].startswith("PASS") else r["replay_result"].split(" (")[0],
             yes(r["params_confirmed"]), yes(r["ready"]), r["reason"]] for r in R]
    return (f"### Can each report move off AIM-V? ({sum(bool(r['ready']) for r in R)} of {len(R)} ready)\n"
            + table(["Report", "What it shows", "Reads on Snowflake", "Replay result", "Parameters confirmed", "Ready", "Why"], rows)
            + "A replay runs the report's own query on the legacy view and, rewritten, on the new product: 'equal' means the two "
              "return exactly the same rows. A report can replay equal and still wait on a confirmation or an access decision.\n" + source_line(ev, "E05"))


def layers_md(ev):
    F = facts(ev)
    keys = [("objects_fdp", "FDP"), ("objects_bdp", "BDP"),
            ("objects_uc", "Use-case BDP"), ("objects_facade", "Facades (testing)")]
    rows = [[lab, fact(F, k), F[k]["label"]] for k, lab in keys if k in F]
    if not rows:
        return ""
    rows.append(["Data quality rules", fact(F, "dq_rules"), F.get("dq_rules", {}).get("label", "")])
    return "### What was built\n" + table(["Layer", "Objects", "Where"], rows) + source_line(ev, "E07")


def impact_md(ev):
    R = ev.get("DECISION_IMPACT") or []
    if not R:
        return ""
    rows = [[r["decision_id"], r["measure"], r["scope"], n(r["rows_affected"]), n(r["amount_affected"], 2), r["before_value"],
             r["after_value"], r["reports_affected"], r["note"] or ""] for r in R]
    return ("### What each value-changing decision changes\n"
            + table(["Decision", "Change", "Measured on", "Rows that change", "Their GBP balance", "Before", "After", "Reports", "Means"], rows)
            + source_line(ev, "E08"))


def proof_md(gate, ev):
    """The proof block for a gate card: the data that lets the approver check the claim on the card."""
    if not ev:
        return ""
    parts = {"scope": [reports_md(ev, short=True)],
             "design": [impact_md(ev)],
             "build": [layers_md(ev)],
             "parity": [funnel_md(ev), parity_md(ev), repeat_md(ev), reports_md(ev)],
             "serve_govern": [roles_md(ev)]}.get(gate, [])
    body = "".join(p for p in parts if p)
    return body


def outcome_md(ev):
    """The run report's first screen."""
    if not ev:
        return "", []
    F = facts(ev)
    tiles = []
    if "reports_total" in F:
        tiles.append((f"{fact(F, 'reports_ready')} of {fact(F, 'reports_total')}", "reports ready to move off AIM-V"))
    if "parity_cells" in F:
        tiles.append((f"{fact(F, 'parity_gbp_equal')} of {fact(F, 'parity_cells')}", f"view × date totals equal to legacy ({fact(F, 'parity_unexplained')} unexplained)"))
    if "gbp_new_bd" in F:
        same = F["gbp_new_bd"]["value_num"] == (F.get("gbp_legacy_bd") or {}).get("value_num")
        tiles.append((gbp(F['gbp_new_bd']['value_num'], short=True), f"GBP balance on {business_date(ev)}, " + ("equal to legacy to the penny" if same else "differs from legacy")))
    if "build_seconds_new" in F:
        tiles.append((f"{fact(F, 'build_seconds_new')} s", f"one-date incremental build, central + domain, from task history (legacy batch {fact(F, 'build_seconds_legacy', 1)} s)"))
    if "repeat_runs_matching" in F:
        tiles.append((f"{fact(F, 'repeat_runs_matching')}%", "repeat runs identical to the first"))
    if "exceptions_open" in F:
        tiles.append((f"{fact(F, 'exceptions_open')} + {fact(F, 'carried_open')}", "open exceptions + open carried items"))
    body = funnel_md(ev) + reports_md(ev) + open_items_md(ev)
    return body, tiles


def snapshot_sql(rs, run_id):
    """One query returning this run's evidence as one JSON object, for when the renderers cannot log in: the agent runs
    it with the SQL tool and saves the value as <RUN>/evidence/snapshot.json."""
    runloc = location(rs, None, "run")
    parts = [f"'{t}', (select coalesce(array_agg(object_construct(*)), array_construct()) from {runloc}.{t} where run_id = '{run_id}'"
             + (" and superseded_at is null" if t == "CONCLUSIONS" else "") + ")"
             for t in TABLES if t != "ANALYSIS_RESULTS"]
    parts.append(f"'ANALYSIS_RESULTS_ROWS', (select coalesce(array_agg(object_construct('result_id', result_id, 'section', section, "
                 f"'purpose', purpose, 'sql_file', sql_file, 'query_id', query_id, 'saved_at', to_varchar(saved_at), 'n', n, 'row_data', row_data)) "
                 f"within group (order by result_id, seq), array_construct()) from (select *, count(*) over (partition by result_id) n "
                 f"from {runloc}.ANALYSIS_RESULTS where run_id = '{run_id}' qualify {_LATEST_R}) where seq <= {RESULT_ROWS})")
    parts.append(f"'LAKE_RESULTS_ROWS', (select coalesce(array_agg(object_construct('source', source, 'kind', kind, 'scope', scope, "
                 f"'sql_file', sql_file, 'query_id', query_id, 'saved_at', to_varchar(saved_at), 'n', n, 'row_data', row_data)) "
                 f"within group (order by source, kind, seq), array_construct()) from (select *, count(*) over (partition by source, kind, scope) n "
                 f"from {runloc}.LAKE_RESULTS where run_id = '{run_id}' qualify {_LATEST_L}) where seq <= {RESULT_ROWS})")
    return ("select object_construct(" + ",\n  ".join(parts) +
            f",\n  '_read_at', to_varchar(current_timestamp()), '_source', '{runloc} (run {run_id}, SQL tool)') as snapshot")


if __name__ == "__main__":   # evidence.py snapshot-sql --runspec R
    import argparse
    import sys
    from common import load as load_run, sql_for_tool
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["snapshot-sql"])
    ap.add_argument("--runspec", required=True)
    a = ap.parse_args()
    rs, _, run = load_run(a.runspec)
    st = run / "run_state.json"
    if not st.exists():
        sys.exit("no run_state.json: run_state.py init first")
    sql_for_tool(run, "evidence_snapshot", [snapshot_sql(rs, json.loads(st.read_text())["run_id"])],
                 "this run's evidence tables as one JSON value: save it as evidence/snapshot.json (upper-case column names are fine: the renderers lower-case them)", rs=rs)

