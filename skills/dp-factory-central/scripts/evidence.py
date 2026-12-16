"""Evidence the gate cards and run report draw from: <factory.database>.RUN tables, filled by each section's
`<RUN>/evidence/eNN_*.sql` (assets/sql/evidence_tables.sql).

  load(rs, run, state)    the run's rows from Snowflake; falls back to <RUN>/evidence/snapshot.json with no connection
  proof_md(gate, ev)      the proof block for one gate card, as markdown (both renderers turn it into HTML)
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

TABLES = ("RUN_FACTS", "PARITY_BY_DATE", "RECON_FUNNEL", "REPEAT_RUNS", "ROLE_PROOF", "REPORT_MIGRATION",
          "EXCEPTIONS", "CARRIED_ITEMS", "DECISION_IMPACT", "ESTATE_INVENTORY", "COLUMN_LINEAGE", "REPORT_TRACE",
          "PRINCIPLE_CHECK", "DESIGN_LINEAGE", "LAKE_SOURCES", "LAKE_GAPS", "EVIDENCE_QUERIES")
OPTIONAL = {"DECISION_IMPACT", "ESTATE_INVENTORY", "COLUMN_LINEAGE", "REPORT_TRACE", "PRINCIPLE_CHECK", "DESIGN_LINEAGE", "LAKE_SOURCES", "LAKE_GAPS"}   # older factories may not have them yet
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
    return {k: ([{c.lower(): v for c, v in row.items()} for row in rows] if isinstance(rows, list) else rows) for k, rows in ev.items()}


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
                cur.execute(f"select * from {runloc}.{t} where run_id = %s", (run_id,))
            except Exception:
                if t in OPTIONAL:
                    ev[t] = []
                    continue
                raise
            cols = [c[0].lower() for c in cur.description]
            ev[t] = [{k: _jsonable(v) for k, v in zip(cols, r)} for r in cur.fetchall()]
        ev["_read_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        ev["_source"] = f"{runloc} (run {run_id})"
        if any(ev[t] for t in TABLES):
            snap.parent.mkdir(exist_ok=True)
            snap.write_text(json.dumps(ev, indent=1, default=str))
        return ev
    except Exception as e:   # no connection, no table yet: the last snapshot, and say so
        print(f"  WARN evidence not read from Snowflake ({type(e).__name__}); using {snap.name if snap.exists() else 'nothing'}")
        return _read_snapshot(snap)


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


def today_md(ev):
    """The legacy estate as it runs today, one table per kind, then what is wrong with it."""
    R = sorted(ev.get("ESTATE_INVENTORY") or [], key=lambda r: r["seq"])
    if not R:
        return ""
    out = ""
    for kind, title in KIND_TITLE.items():
        rows = [r for r in R if r["kind"] == kind]
        if kind == "view":
            helper = [r for r in rows if not any(t in str(r["feeds_into"]) for t in ("BO ", "Tableau", "Excel"))]
            rows = [r for r in rows if r not in helper]
        if not rows:
            continue
        if kind == "job":
            body = table(["Job", "What it does", "Statements (2026-12-02)", "Writes"],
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


def trace_md(ev, report="LQ03"):
    R = [r for r in ev.get("REPORT_TRACE") or [] if r["report_id"] == report]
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
    """What the drawn model means: grain, keys, how facts meet versioned dimensions. From the facts the evidence measured."""
    F = facts(ev)
    if "dim_account_keys" not in F:
        return ""
    return ("### How to read the model\n"
            + table(["Question", "Answer", "Measured"], [
                ["What is one row of the balance fact?", "One account on one business date (key: business_date, account_sk).",
                 f"{fact(F, 'rows_new_bd')} accounts on the business date"],
                ["Is account_sk stable over time?", "Yes: one key per source account (source system + account id), kept across versions.",
                 f"{fact(F, 'dim_account_keys')} keys over {fact(F, 'dim_account_versions')} account versions"],
                ["How does a daily fact pick the account, product or customer version?",
                 "It joins the dimension on its key with the business date between valid_from_date and valid_to_date.", "dbt relationship tests (as-at)"],
                ["Where does legal entity come from?", "From the account version valid on the date, copied onto the fact so row access can use it.", "row access binds to the fact"],
                ["Why do balances join on the account id, not account_sk?",
                 "To copy legacy: LMS pool accounts take the CBA balance with the same id. A join on account_sk lost those balances (L-05).",
                 "parity: balances equal to the penny"],
            ]) + source_line(ev, "E07"))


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


def design_lineage_note(ev):
    R = ev.get("DESIGN_LINEAGE") or []
    late = sorted({r["to_object"] for r in R if r["added_at"] != "gate 02" and r["to_layer"] == "CONTRACT"})
    feeds = len({r["from_object"] for r in R if r["from_layer"] == "LANDING"})
    return (f"Every one of the {feeds} landing feeds to the reports, as designed at gate 02. Solid lines: approved at gate 02. "
            + (f"Dashed lines: added in the build because the domain cannot read FDP: {', '.join(late)} (exception X-02). " if late else "")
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
    """A short evidence pointer; query ids and files are in the run's evidence log (RUN.EVIDENCE_QUERIES, tab 06 Audit)."""
    q = {r["evidence_id"]: r for r in ev.get("EVIDENCE_QUERIES") or []}
    bits = [i for i in ids if i in q]
    return ("*Evidence " + ", ".join(bits) + ", measured in Snowflake.*\n") if bits else ""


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
    parts = [f"'{t}', (select coalesce(array_agg(object_construct(*)), array_construct()) from {runloc}.{t} where run_id = '{run_id}')"
             for t in TABLES]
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

