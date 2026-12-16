"""Run state and human gates for dp-factory.

  run_state.py new      --name N --views S.V[,S.V] [--max-dates K] [--product P] [--framework-product F]
                                                    # writes runs/<N>/run.yaml (the run record) from section 01's answers
  run_state.py init     --runspec R [--fresh]       # new run id (or resume); --fresh archives the existing state
  run_state.py show     --runspec R                 # sections done, gates decided
  run_state.py approve  --runspec R --gate G --decision APPROVED|APPROVED_WITH_EDITS|REJECTED [--note "..."]
                                                    # G is the gate name (design) or its section number (02)
  run_state.py done     --runspec R --section NN    # refuses if the section's gate is not approved
  run_state.py check    --runspec R --gate G        # exit 1 unless the gate is approved
  run_state.py reopen   --runspec R --gate G --note "why"   # an approved gate goes back to open (a later finding or
                                                    # direction changes what it approved); its section returns to pending
  run_state.py set      --runspec R --key a.b.c --value V [--file framework] --note "gate 02 DD-07"
                                                    # writes one gate choice into the run record (or the framework file),
                                                    # keeping comments, and logs old -> new in <RUN>/record_changes.md

One role (target.factory_role) builds, governs and records approvals. The human's answer at the gate is the check:
run `approve` only after the user has answered. Decisions go to <factory.database>.RUN.APPROVALS with the user name.
R is a product name (runs/<name>/run.yaml) or a path.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import json
import re
import sys

import yaml

from common import PKG, GATES, SECTION_GATE, NoConnection, approvals_table, location, approver_role, connect, inline, sql_for_tool, framework_path, load, new_record, now, record_path, resolve_runspec, sections_for

DDL = """create table if not exists {table} (run_id varchar, gate varchar, decision varchar, approver_role varchar,
         approver_user varchar, note varchar, decided_at timestamp_ltz default current_timestamp())"""


def approved(state, gate):
    ds = [a for a in state["approvals"] if a["gate"] == gate]
    return bool(ds) and ds[-1]["decision"].startswith("APPROVED")


def gate_name(g):
    """'02' or 'design' -> 'design'."""
    if g in GATES:
        return g
    if g in SECTION_GATE and SECTION_GATE[g]:
        return SECTION_GATE[g]
    sys.exit(f"unknown gate {g}: one of {GATES} or a section number {[s for s, x in SECTION_GATE.items() if x]}")


# the evidence each gate needs before it can be approved: (table, condition that must be false, what is wrong)
GATE_EVIDENCE = {
    "scope": [("REPORT_MIGRATION", None, "no reports recorded (evidence/e05: the reports this product replaces)")],
    "design": [("DECISION_IMPACT", None, "no decision impact recorded (evidence/e08: what each value-changing decision changes)"),
               ("ESTATE_INVENTORY", None, "no estate inventory (evidence/e09: feeds, jobs, marts, views and what is wrong today)"),
               ("COLUMN_LINEAGE", None, "no column lineage (evidence/e10: every column reports read, today and in the target)"),
               ("DESIGN_LINEAGE", None, "no designed lineage (evidence/e13: every feed to every report, layer by layer)")],
    "build": [("RUN_FACTS", None, "no run facts recorded (evidence/e07)"),
              ("COLUMN_LINEAGE", "target_found = 'NOT FOUND'", "lineage target columns not found in the built objects"),
              ("PRINCIPLE_CHECK", None, "no principles check (evidence/e12)")],
    "parity": [("PARITY_BY_DATE", None, "no parity per view and date (evidence/e01)"),
               ("PARITY_BY_DATE", "ledger_id = 'unexplained'", "parity differences with no ledger entry"),
               ("RECON_FUNNEL", None, "no balance funnel (evidence/e02)"),
               ("REPEAT_RUNS", None, "no repeat runs R1-R3 (evidence/e03)"),
               ("REPEAT_RUNS", "not matches_r1", "repeat runs that differ from R1"),
               ("REPORT_MIGRATION", None, "no report migration (evidence/e05)"),
               ("REPORT_TRACE", "part = 'result' and side <> 'equal'", "traced report result rows that differ from legacy")],
    "serve_govern": [("ROLE_PROOF", None, "no role proof (evidence/e04)"),
                     ("ROLE_PROOF", "matches = false", "a role whose rows differ from its legacy copy")],
}


def gate_evidence(rs, gate):
    """The evidence a gate needs; the role proof only when governance is applied (analyse and off bind no policy)."""
    from common import governance_mode
    return [x for x in GATE_EVIDENCE.get(gate, []) if not (x[0] == "ROLE_PROOF" and governance_mode(rs) != "apply")]


def evidence_gaps(cur, rs, run_id, gate):
    """What the gate's evidence tables lack for this run: empty tables, unexplained differences, failed repeat runs."""
    runloc = location(rs, None, "run")
    out = []
    for table, bad, msg in gate_evidence(rs, gate):
        try:
            if bad is None:
                n = cur.execute(f"select count(*) from {runloc}.{table} where run_id = %s", (run_id,)).fetchone()[0]
                if not n:
                    out.append(msg)
            else:
                n = cur.execute(f"select count(*) from {runloc}.{table} where run_id = %s and {bad}", (run_id,)).fetchone()[0]
                if n:
                    out.append(f"{n} {msg}")
        except Exception:   # the table does not exist yet: assets/sql/evidence_tables.sql was not run
            out.append(f"{runloc}.{table} missing (run assets/sql/evidence_tables.sql)")
    return out


def approval_sql(rs, run_id, gate, decision, role, note):
    """With no connection: one statement that records the decision only when the gate's evidence is complete
    (the same checks as evidence_gaps), then one that shows what was recorded."""
    runloc = location(rs, None, "run")
    conds = []
    if decision.startswith("APPROVED") and rs.get("mode") != "framework":
        for table, bad, _ in gate_evidence(rs, gate):
            q = f"select 1 from {runloc}.{table} where run_id = %s" + (f" and {bad}" if bad else "")
            conds.append(("not exists" if bad else "exists") + f" ({inline(q, [run_id])})")
    where = ("\n  where " + "\n    and ".join(conds)) if conds else ""
    ins = inline(f"insert into {approvals_table(rs)} (run_id, gate, decision, approver_role, approver_user, note)\n"
                 "  select %s, %s, %s, %s, current_user(), %s", [run_id, gate, decision, role, note]) + where
    chk = inline(f"select gate, decision, approver_user, decided_at from {approvals_table(rs)} where run_id = %s and gate = %s "
                 "order by decided_at desc limit 1", [run_id, gate])
    return [ins, chk]


def parse_value(v):
    """YAML scalars and flow collections: 'trading_entity', '2', 'true', '[a, b]', '{x: 1}'."""
    return yaml.safe_load(v) if v.strip() else ""


def set_key(path, key, value):
    """Set a dotted key in a YAML file. Rewrites the file from the parsed YAML but keeps the leading comment block, so
    hand-written header comments survive; inline comments on other lines do not (the change log records each change).
    A list of named items is addressed by name: shared_models.dim_account.status sets status on the item whose
    name is dim_account (products and bus_matrix processes the same way)."""
    text = path.read_text()
    head = "".join(re.match(r"((?:#.*\n|\s*\n)*)", text).group(1))
    doc = yaml.safe_load(text) or {}
    node, parts = doc, key.split(".")
    for k in parts[:-1]:
        if isinstance(node, list):
            match = [x for x in node if isinstance(x, dict) and x.get("name") == k]
            if not match:
                sys.exit(f"{key}: no item named {k} in {path.name}")
            node = match[0]
            continue
        node = node.setdefault(k, {})
        if not isinstance(node, (dict, list)):
            sys.exit(f"{key}: {k} is not a mapping or a list of named items in {path.name}")
    if isinstance(node, list):
        sys.exit(f"{key}: the last part must be a field of an item, e.g. {key}.status")
    old = node.get(parts[-1])
    node[parts[-1]] = value
    path.write_text(head + yaml.safe_dump(doc, sort_keys=False, width=140))
    return old


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["new", "init", "show", "approve", "confirm", "done", "check", "set", "reopen"])
    ap.add_argument("--runspec")
    ap.add_argument("--name")
    ap.add_argument("--views")
    ap.add_argument("--max-dates", type=int)
    ap.add_argument("--product")
    ap.add_argument("--framework-product")
    ap.add_argument("--subject-area")
    ap.add_argument("--domain", help="new: the domain this product belongs to; names its schemas ({DOMAIN})")
    ap.add_argument("--gate")
    ap.add_argument("--key")
    ap.add_argument("--value")
    ap.add_argument("--file", choices=["record", "framework"], default="record")
    ap.add_argument("--decision", choices=["APPROVED", "APPROVED_WITH_EDITS", "REJECTED"])
    ap.add_argument("--approved-for", help="the roles this answer approves for, one per gate part, e.g. CENTRAL_LEAD_ROLE,DOMAIN_OWNER_ROLE")
    ap.add_argument("--note", default="")
    ap.add_argument("--user", help="confirm: the APPROVER_USER Snowflake recorded")
    ap.add_argument("--section", choices=sorted(SECTION_GATE))
    ap.add_argument("--fresh", action="store_true", help="init: archive any existing run state and start a new run id")
    a = ap.parse_args()
    if a.cmd == "new":
        if not (a.name and a.views):
            sys.exit("new needs --name and --views")
        p = record_path(a.name)
        if p.exists():
            sys.exit(f"{p.relative_to(PKG)} exists: the run already has a record (edit it, or pick another name)")
        rec = new_record(a.name, [v.strip() for v in a.views.split(",") if v.strip()], a.product, a.max_dates, a.framework_product, a.subject_area,
                         domain=a.domain)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# dp-factory run record: written by run_state.py new from the answers at section 01; the rest is inherited from the\n"
                     "# estate file. Gates add their choices here (governance.audience_column, governance.contacts).\n"
                     + yaml.safe_dump(rec, sort_keys=False))
        print(f"run record {p.relative_to(PKG)}: target {rec['target']['database']}, built in the estate's one project")
        return
    if not a.runspec:
        sys.exit(f"{a.cmd} needs --runspec")
    if a.gate:
        a.gate = gate_name(a.gate)
    rs, fw, run_dir = load(a.runspec)
    if a.cmd == "set":
        if not (a.key and a.value is not None and a.note):
            sys.exit("set needs --key, --value and --note (the gate and decision id the change comes from)")
        target = framework_path(rs) if a.file == "framework" else resolve_runspec(a.runspec)
        old = set_key(target, a.key, parse_value(a.value))
        log = run_dir / "record_changes.md"
        if not log.exists():
            log.write_text("| When | File | Key | Was | Now | Why |\n|---|---|---|---|---|---|\n")
        with log.open("a") as f:
            f.write(f"| {now()[:16]} | {target.relative_to(PKG)} | {a.key} | {old!s:.60} | {a.value:.60} | {a.note} |\n")
        print(f"{target.relative_to(PKG)}: {a.key} = {a.value} (was {old}); logged in {log.relative_to(PKG)}")
        return
    p = run_dir / "run_state.json"
    state = json.loads(p.read_text()) if p.exists() else None

    if a.cmd == "init":
        try:
            connect(rs).cursor().execute(DDL.format(table=approvals_table(rs)))
        except NoConnection:
            sql_for_tool(run_dir, "init_approvals", [DDL.format(table=approvals_table(rs))], "create the approvals table", rs=rs)
        if state and a.fresh:
            arch = run_dir / f"run_state.{state['run_id']}.archived.json"
            p.rename(arch)
            print(f"archived previous run {state['run_id']} -> {arch.name} (its APPROVALS rows stay, keyed by that run id)")
            state = None
        if state:
            print(f"resuming {state['run_id']}")
            return
        state = {"run_id": f"{rs['run_id_prefix']}_{now()[:16].replace('-', '').replace(':', '').replace('T', '_')}", "product": rs["product"],
                 "sections": {s: "pending" for s in sections_for(rs)}, "approvals": [], "created_at": now()}
        p.write_text(json.dumps(state, indent=2))
        print(f"new run {state['run_id']}")
        return
    if not state:
        sys.exit("no run: run_state.py init first")
    if a.cmd == "show":
        for s in sections_for(rs):
            g = SECTION_GATE[s]
            print(f"  {s} {state['sections'].get(s, 'pending'):<8} gate={g or '-':<13} {'' if g is None else ('APPROVED' if approved(state, g) else 'open')}")
        return
    if a.cmd in ("approve", "reopen"):
        if a.cmd == "reopen":
            if not (a.gate and a.note):
                sys.exit("reopen needs --gate and --note (why the approved gate must be decided again)")
            if not approved(state, a.gate):
                sys.exit(f"gate {a.gate} is not approved: nothing to reopen")
            a.decision = "REOPENED"
            for s, g in SECTION_GATE.items():
                if g == a.gate and s in state["sections"]:
                    state["sections"][s] = "pending"
        if not (a.gate and a.decision):
            sys.exit("approve needs --gate and --decision")
        role = approver_role(rs)
        if a.approved_for:
            a.note = f"[for {a.approved_for}] {a.note or ''}".strip()
        try:
            cur = connect(rs).cursor()
        except NoConnection:
            f = sql_for_tool(run_dir, f"approve_{a.gate}", approval_sql(rs, state["run_id"], a.gate, a.decision, role, a.note),
                             f"record gate {a.gate} {a.decision}; it inserts nothing unless the gate's evidence is complete", rs=rs)
            state.setdefault("pending_approvals", []).append({"gate": a.gate, "decision": a.decision, "role": role,
                                                            "note": a.note, "at": now(), "sql": str(f.relative_to(PKG))})
            p.write_text(json.dumps(state, indent=2))
            print(f"gate {a.gate}: {a.decision} is NOT recorded yet. Run the file; if its last query returns this decision, "
                  f"run: run_state.py confirm --runspec {a.runspec} --gate {a.gate} --user <APPROVER_USER from that row>")
            return
        if a.decision.startswith("APPROVED") and rs.get("mode") != "framework":
            missing = evidence_gaps(cur, rs, state["run_id"], a.gate)
            if missing:
                sys.exit(f"gate {a.gate} cannot be approved: " + "; ".join(missing) + " (sections/<NN>_*.md, 'Evidence')")
        user = cur.execute("select current_user()").fetchone()[0]
        cur.execute(f"insert into {approvals_table(rs)} (run_id, gate, decision, approver_role, approver_user, note) values (%s,%s,%s,%s,%s,%s)",
                    (state["run_id"], a.gate, a.decision, role, user, a.note))
        state["approvals"].append({"gate": a.gate, "decision": a.decision, "role": role, "user": user, "note": a.note, "at": now()})
        p.write_text(json.dumps(state, indent=2))
        print(f"gate {a.gate}: {a.decision} by {user} ({role})")
        return
    if a.cmd == "confirm":   # a decision recorded by the SQL tool (approve with no connection)
        pend = [x for x in state.get("pending_approvals", []) if x["gate"] == a.gate]
        if not (pend and a.user):
            sys.exit("confirm needs --gate with a pending approval and --user (APPROVER_USER of the row the SQL tool returned)")
        x = pend[-1]
        state["approvals"].append({"gate": a.gate, "decision": x["decision"], "role": x["role"], "user": a.user,
                                   "note": x["note"], "at": now(), "recorded_by": "sql tool"})
        state["pending_approvals"] = [y for y in state["pending_approvals"] if y is not x]
        p.write_text(json.dumps(state, indent=2))
        print(f"gate {a.gate}: {x['decision']} by {a.user} ({x['role']}), recorded in Snowflake by the SQL tool")
        return
    if a.cmd == "check":
        ok = approved(state, a.gate)
        print(f"gate {a.gate}: {'APPROVED' if ok else 'open'}")
        sys.exit(0 if ok else 1)
    if a.cmd == "done":
        if a.section not in state["sections"]:
            sys.exit(f"section {a.section} is not part of this run ({sorted(state['sections'])})")
        g = SECTION_GATE[a.section]
        if g and not approved(state, g):
            sys.exit(f"section {a.section} cannot be done: gate {g} not approved")
        state["sections"][a.section] = "done"
        p.write_text(json.dumps(state, indent=2))
        print(f"section {a.section} done")


if __name__ == "__main__":
    main()
