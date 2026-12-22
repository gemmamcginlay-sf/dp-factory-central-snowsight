"""Run state and human gates for dp-factory.

  run_state.py new      --name N --views S.V[,S.V] [--max-dates K] [--product P] [--framework-product F]
                                                    # writes runs/<N>/run.yaml (the run record) from section 01's answers
  run_state.py init     --runspec R [--fresh]       # new run id (or resume); --fresh archives the existing state
  run_state.py show     --runspec R                 # sections done, gates decided
  run_state.py approve  --runspec R --gate G --decision APPROVED|APPROVED_WITH_EDITS|REJECTED [--note "..."]
                                                    # G is the gate (conventions, design, proof, release), an old
                                                    # gate name (scope, build, parity, ...), a stage or a section number;
                                                    # --stage S (estate, design, proof, release) is the same as --gate
  run_state.py done     --runspec R --section NN    # refuses if the section's gate is not approved
  run_state.py check    --runspec R --gate G        # exit 1 unless the gate is approved
  run_state.py verify   --runspec R [--gate G]      # exit 1 if an approved gate's evidence or pages changed since approval
  run_state.py reopen   --runspec R --gate G --note "why"   # an approved gate goes back to open (a later finding or
                                                    # direction changes what it approved); its section returns to pending
  run_state.py set      --runspec R --key a.b.c --value V [--file framework] --note "gate 02 DD-07"
                                                    # writes one gate choice into the run record (or the framework file),
                                                    # keeping comments, and logs old -> new in <RUN>/record_changes.md

One role (target.factory_role) builds, governs and records approvals. The human's answer at the gate is the check:
run `approve` only after the user has answered. Decisions go to <factory.database>.RUN.APPROVALS with the user name,
the evidence hash (hash_agg of the gate's evidence rows and referenced results), the card hash (sha256 of the gate's
pages) and the query ids of the referenced results. RUN.APPROVALS (latest row per run and gate) is the record: show,
check, done and confirm read it when a connection is possible; run_state.json is a local copy.
Approving a gate refuses while an earlier approved gate has drifted (--accept-drift --note "why" records it anyway).
Reopening a gate supersedes every later approved gate (SUPERSEDED rows) and returns their stages' sections to pending.
Rows recorded under the old gate names count as their new gate: framework -> conventions, design -> design,
parity -> proof, serve_govern -> release (an old scope or build approval alone does not).
Every conclusion id on a gate's pages (DD-n, DQ-n, HG-n, L-n, An) needs a current RUN.CONCLUSIONS row resting on saved
results (assets/sql/conclusions.sql).
R is a product name (runs/<name>/run.yaml) or a path.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import hashlib
import json
import re
import secrets
import sys

import yaml

from common import PKG, GATES, SECTION_GATE, STAGE_GATE, GATE_OLD_APPROVAL, canonical_gate, gate_names, stage_of, NoConnection, approvals_table, location, approver_role, connect, inline, sql_for_tool, framework_path, load, new_record, now, record_path, resolve_runspec, sections_for

DDL = """create table if not exists {table} (run_id varchar, gate varchar, decision varchar, approver_role varchar,
         approver_user varchar, note varchar, decided_at timestamp_ltz default current_timestamp(),
         evidence_hash varchar, card_hash varchar, result_query_ids variant)"""
# tables created before the hashes were recorded
DDL_ADD = ["alter table {table} add column if not exists evidence_hash varchar",
           "alter table {table} add column if not exists card_hash varchar",
           "alter table {table} add column if not exists result_query_ids variant"]
# conclusion ids on a gate's pages: decisions, DQ rules, hydration gaps, ledger entries, assumptions
CONCLUSION_ID = re.compile(r"\b(DD-\d+|DQ-\d+|HG-\d+|L-\d+|A\d+[a-z]?)\b")


def _q(v):
    return "'" + str(v).replace("'", "''") + "'"


def counts_as(row_gate):
    """The gate an APPROVALS row (or local entry) decides: its gate id, or the gate an old approval counts as
    (framework, design, parity, serve_govern); None for an old scope or build row."""
    if row_gate in GATES:
        return row_gate
    return next((g for g, o in GATE_OLD_APPROVAL.items() if o == row_gate), None)


def approved(state, gate, db=None):
    """db: the latest RUN.APPROVALS row per gate (latest_approvals), when a connection is possible; else the local copy."""
    if db is not None:
        row = db.get(gate)
        return bool(row) and str(row["DECISION"]).startswith("APPROVED")
    ds = [a for a in state["approvals"] if counts_as(a["gate"]) == gate]
    return bool(ds) and ds[-1]["decision"].startswith("APPROVED")


# the gate id of an APPROVALS row: old rows whose approval counts as a new gate get its id; scope and build keep theirs
GATE_ID_SQL = ("case gate " + " ".join(f"when {_q(o)} then {_q(g)}" for g, o in GATE_OLD_APPROVAL.items() if o != g)
               + " else gate end")


def latest_sql(rs, run_id, gate=None):
    """The latest APPROVALS row per gate id (column GATE_ID), old rows read as their new gate; with `gate`, that gate's row."""
    names = sorted({gate, GATE_OLD_APPROVAL.get(gate, gate)}) if gate else []
    return (f"select *, {GATE_ID_SQL} gate_id from {approvals_table(rs)} where run_id = {_q(run_id)}"
            + (f" and gate in ({_in(names)})" if gate else "")
            + " qualify row_number() over (partition by run_id, gate_id order by decided_at desc) = 1")


def latest_approvals(cur, rs, run_id):
    """{gate: row} with upper-case keys: the latest RUN.APPROVALS row per gate id for the run."""
    cur.execute(latest_sql(rs, run_id))
    cols = [d[0].upper() for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {r["GATE_ID"]: r for r in rows if r["GATE_ID"] in GATES}


def later_gates(gate):
    gate = canonical_gate(gate)
    return GATES[GATES.index(gate) + 1:] if gate in GATES else []


def earlier_gates(gate):
    gate = canonical_gate(gate)
    return GATES[:GATES.index(gate)] if gate in GATES else []


def gate_files(run_dir, gate):
    """The gate's pages: its card, details file and results files (evidence.RESULT_FILES), run-relative, sorted; under
    the gate id and its old names (gates/02_design.md and gates/01_scope.md both belong to design)."""
    import evidence as E
    out = set()
    for n in gate_names(gate):
        out |= set(E.RESULT_FILES.get(n, [])) | {str(p.relative_to(run_dir)) for p in (run_dir / "gates").glob(f"[0-9][0-9]_{n}.md")}
    return sorted(out)


def references(run_dir, gate):
    """evidence.references for the gate id and its old names, merged: [(kind R|L, id)]."""
    import evidence as E
    return sorted({x for n in gate_names(gate) for x in E.references(run_dir, n)})


def untraced(run_dir, gate):
    """evidence.untraced_files for the gate id and its old names, merged: {file: [typed numbers]}."""
    import evidence as E
    out = {}
    for n in gate_names(gate):
        for f, xs in E.untraced_files(run_dir, n).items():
            out[f] = out.get(f, []) + [x for x in xs if x not in out.get(f, [])]
    return out


def card_hash(run_dir, gate):
    """sha256 over the gate's pages, name and content in order; a missing file counts as '<missing>'."""
    h = hashlib.sha256()
    for f in gate_files(run_dir, gate):
        p = run_dir / f
        h.update(f.encode() + b"\0" + (p.read_bytes() if p.exists() else b"<missing>") + b"\0")
    return h.hexdigest()


def conclusion_ids(run_dir, gate):
    ids = set()
    for f in gate_files(run_dir, gate):
        p = run_dir / f
        if p.exists():
            ids |= set(CONCLUSION_ID.findall(p.read_text()))
    return sorted(ids)


def _refs(run_dir, gate):
    refs = references(run_dir, gate) if run_dir is not None else []
    return sorted({i for k, i in refs if k == "R"}), sorted({i for k, i in refs if k == "L" and "/" in i})


def _in(xs):
    return ", ".join(_q(x) for x in xs)


def evidence_hash_sql(rs, run_id, gate, run_dir=None):
    """A scalar SQL expression: sha2 over hash_agg(*) of each evidence table's rows for the run (the gate's
    GATE_EVIDENCE tables; of ANALYSIS_RESULTS / LAKE_RESULTS only the results its pages reference; of CONCLUSIONS the
    current rows of the ids on its pages). The same expression at approve and at verify, so the two compare."""
    runloc, r = location(rs, None, "run"), _q(run_id)
    parts = {t: f"select * from {runloc}.{t} where run_id = {r}" for t, _, _ in gate_evidence(rs, gate)
             if t not in ("ANALYSIS_RESULTS", "LAKE_RESULTS")}
    R, L = _refs(run_dir, gate)
    if R:
        parts["ANALYSIS_RESULTS"] = f"select * from {runloc}.ANALYSIS_RESULTS where run_id = {r} and result_id in ({_in(R)})"
    if L:
        parts["LAKE_RESULTS"] = f"select * from {runloc}.LAKE_RESULTS where run_id = {r} and source || '/' || kind in ({_in(L)})"
    ids = conclusion_ids(run_dir, gate) if run_dir is not None else []
    if ids:
        parts["CONCLUSIONS"] = (f"select * from {runloc}.CONCLUSIONS where run_id = {r} and superseded_at is null "
                                f"and conclusion_id in ({_in(ids)})")
    if not parts:
        return "null"
    branches = " union all ".join(f"select {_q(t)} t, hash_agg(*) h from ({s})" for t, s in sorted(parts.items()))
    return f"(select sha2(listagg(t || '=' || coalesce(h::string, 'null'), ';') within group (order by t), 256) from ({branches}))"


def result_query_ids_sql(rs, run_id, gate, run_dir=None):
    """A scalar SQL expression: the distinct query ids of the results the gate's pages reference."""
    runloc, r = location(rs, None, "run"), _q(run_id)
    R, L = _refs(run_dir, gate)
    qs = ([f"select query_id from {runloc}.ANALYSIS_RESULTS where run_id = {r} and result_id in ({_in(R)})"] if R else []) + \
         ([f"select query_id from {runloc}.LAKE_RESULTS where run_id = {r} and source || '/' || kind in ({_in(L)})"] if L else [])
    return f"(select array_agg(distinct query_id) from ({' union '.join(qs)}))" if qs else "array_construct()"


def drift_sql(rs, run_id, gate, run_dir):
    """One row per approved gate: the recorded hashes and the ones measured now."""
    return (f"select gate, decision, evidence_hash, card_hash, {evidence_hash_sql(rs, run_id, gate, run_dir)} evidence_hash_now, "
            f"{_q(card_hash(run_dir, gate))} card_hash_now from ({latest_sql(rs, run_id, gate)}) where decision like 'APPROVED%'")


def verify(cur, rs, run_id, run_dir, gates):
    """[(gate, what changed)] for the approved gates among `gates` whose evidence or pages changed since approval.
    A gate approved before hashes were recorded is not checked (no hash to compare)."""
    out = []
    for g in gates:
        row = cur.execute(drift_sql(rs, run_id, g, run_dir)).fetchone()
        if not row or row[2] is None:
            continue
        if row[0] != g:   # approved under an old gate name: its hashes cover the old gate's evidence, so they do not compare
            continue
        what = (["evidence rows changed"] if row[2] != row[4] else []) + (["pages changed"] if row[3] != row[5] else [])
        if what:
            out.append((g, ", ".join(what)))
    return out


def gate_name(g):
    """'design', 'scope', '01' or '02' -> 'design'; 'parity', 'proof' or '04' -> 'proof'."""
    out = canonical_gate(g) or (STAGE_GATE.get(stage_of(g)) if g in SECTION_GATE else None)
    if out:
        return out
    sys.exit(f"unknown gate {g}: one of {GATES}, a stage {sorted(STAGE_GATE)}, an old gate name or a section number {sorted(SECTION_GATE)}")


# the evidence each gate needs before it can be approved: (table, condition that must be false, what is wrong)
# (table, condition, message): condition None = rows must exist; "+<cond>" = rows matching <cond> must exist;
# otherwise rows matching the condition must not exist.
# design = the old scope and design gates; proof = the old build and parity gates; release = the old serve_govern gate.
GATE_EVIDENCE = {
    "design": [("REPORT_MIGRATION", None, "no reports recorded (evidence/e05: the reports this product replaces)"),
               ("ANALYSIS_RESULTS", "+section = '01'", "no section 01 query results saved (each analysis query ends with its save into RUN.ANALYSIS_RESULTS)"),
               ("ANALYSIS_RESULTS", "+section = '02'", "no section 02 query results saved (each analysis query ends with its save into RUN.ANALYSIS_RESULTS)"),
               ("DECISION_IMPACT", None, "no decision impact recorded (evidence/e08: what each value-changing decision changes)"),
               ("ESTATE_LINEAGE", None, "no table-level lineage of today's estate (evidence/e15_estate_lineage.sql)"),
               ("ESTATE_INVENTORY", None, "no estate inventory (evidence/e09: feeds, jobs, marts, views and what is wrong today)"),
               ("COLUMN_LINEAGE", None, "no column lineage (evidence/e10: every column reports read, today and in the target)"),
               ("DESIGN_LINEAGE", None, "no designed lineage (evidence/e13: every feed to every report, layer by layer)")],
    "proof": [("RUN_FACTS", None, "no run facts recorded (evidence/e07)"),
              ("BUILD_OBJECTS", None, "no built objects measured (build/o01_objects.sql saves them to RUN.BUILD_OBJECTS)"),
              ("COLUMN_LINEAGE", "target_found = 'NOT FOUND'", "lineage target columns not found in the built objects"),
              ("PRINCIPLE_CHECK", None, "no principles check (evidence/e12)"),
              ("PARITY_BY_DATE", None, "no parity per view and date (evidence/e01)"),
              ("PARITY_BY_DATE", "ledger_id = 'unexplained'", "parity differences with no ledger entry"),
              ("RECON_FUNNEL", None, "no balance funnel (evidence/e02)"),
              ("REPEAT_RUNS", None, "no repeat runs R1-R3 (evidence/e03)"),
              ("REPEAT_RUNS", "not matches_r1", "repeat runs that differ from R1"),
              ("REPORT_MIGRATION", None, "no report migration (evidence/e05)"),
              ("REPORT_TRACE", "part = 'result' and side <> 'equal'", "traced report result rows that differ from legacy")],
    "release": [("ROLE_PROOF", None, "no role proof (evidence/e04)"),
                ("ROLE_PROOF", "matches = false", "a role whose rows differ from its legacy copy")],
}


def conclusion_evidence(rs, run_dir, gate, run_id):
    """Every conclusion id on the gate's pages has a current CONCLUSIONS row with a non-empty rests_on, and every result
    it rests on is saved. Hydration gaps also need e14's checks: each gap's results saved, no READY source compared on a
    sample only."""
    ids = conclusion_ids(run_dir, gate)
    if not ids:
        return []
    runloc, r = location(rs, None, "run"), _q(run_id)
    out = [("CONCLUSIONS", f"+conclusion_id = {_q(i)} and superseded_at is null and array_size(rests_on) > 0",
            f"no current conclusion {i} resting on saved results (it is on the gate's pages; assets/sql/conclusions.sql)")
           for i in ids]
    unresolved = (f"select x.cid from (select c.conclusion_id cid, f.value:kind::string k, f.value:id::string i "
                  f"from {runloc}.CONCLUSIONS c, lateral flatten(input => c.rests_on) f where c.run_id = {r} and c.superseded_at is null) x "
                  f"left join (select distinct result_id from {runloc}.ANALYSIS_RESULTS where run_id = {r}) a on x.k = 'R' and a.result_id = x.i "
                  f"left join (select distinct source || '/' || kind sk from {runloc}.LAKE_RESULTS where run_id = {r}) l on x.k = 'L' and l.sk = x.i "
                  "where a.result_id is null and l.sk is null")
    out.append(("CONCLUSIONS", f"superseded_at is null and conclusion_id in ({_in(ids)}) and conclusion_id in ({unresolved})",
                "conclusion(s) on the gate's pages resting on a result that is not saved"))
    if any(i.startswith("HG-") for i in ids):
        out.append(("LAKE_GAPS", f"results is not null and gap_id in (select g.gap_id from {runloc}.LAKE_GAPS g, "
                    f"table(flatten(input => split(g.results, ', '))) x where g.run_id = {r} and g.results is not null "
                    f"and (g.source, x.value::string) not in (select source, kind from {runloc}.LAKE_RESULTS where run_id = {r}))",
                    "hydration gap(s) whose results are not saved (e14)"))
        out.append(("LAKE_SOURCES", "status in ('READY', 'READY WITH RULES') and compared_on <> 'full'",
                    "source(s) proposed for the lake not compared on full history (compare --scope full, then e14)"))
    return out


def gate_evidence(rs, gate, run_dir=None, run_id=None):
    """The evidence a gate needs; the role proof only when governance is applied (analyse and off bind no policy).
    With the run folder: also every saved result the gate's pages reference ({{R:...}}, {{L:...}}) must exist, and with
    the run id every conclusion id on them must have a current CONCLUSIONS row (conclusion_evidence)."""
    from common import governance_mode
    out = [x for x in GATE_EVIDENCE.get(canonical_gate(gate), []) if not (x[0] == "ROLE_PROOF" and governance_mode(rs) != "apply")]
    if run_dir is not None:
        for kind, rid in references(run_dir, gate):
            q = lambda v: "'" + v.replace("'", "''") + "'"   # noqa: E731
            if kind == "R":
                out.append(("ANALYSIS_RESULTS", f"+result_id = {q(rid)}", f"no saved result {rid} (referenced on the gate's pages)"))
            elif "/" in rid:
                src, k = rid.split("/", 1)
                out.append(("LAKE_RESULTS", f"+source = {q(src)} and kind = {q(k)}", f"no saved gap result {rid} (referenced on the gate's pages)"))
        if run_id is not None:
            out += conclusion_evidence(rs, run_dir, gate, run_id)
    return out


def typed_numbers(run_dir, gate):
    """Numbers typed on a gate's pages instead of a result reference: the gate is not ready while any remain."""
    return [f"{f}: {len(xs)} typed number(s), e.g. {xs[0]}" for f, xs in untraced(run_dir, gate).items()]


def evidence_gaps(cur, rs, run_id, gate, run_dir=None):
    """What the gate's evidence tables lack for this run: empty tables, unexplained differences, failed repeat runs."""
    runloc = location(rs, None, "run")
    out = []
    for table, bad, msg in gate_evidence(rs, gate, run_dir, run_id):
        try:
            if bad is None or bad.startswith("+"):
                cond = f" and {bad[1:]}" if bad else ""
                n = cur.execute(f"select count(*) from {runloc}.{table} where run_id = %s{cond}", (run_id,)).fetchone()[0]
                if not n:
                    out.append(msg)
            else:
                n = cur.execute(f"select count(*) from {runloc}.{table} where run_id = %s and {bad}", (run_id,)).fetchone()[0]
                if n:
                    out.append(f"{n} {msg}")
        except Exception as e:
            if getattr(e, "errno", None) == 2003 or "does not exist or not authorized" in str(e):
                out.append(f"{runloc}.{table} missing (run assets/sql/evidence_tables.sql)")   # not created yet
            else:
                raise RuntimeError(f"checking {runloc}.{table} for gate {gate}: {' '.join(str(e).split())}") from e
    return out


def drift_conditions(rs, run_id, gate, run_dir):
    """No earlier approved gate (with recorded hashes) whose evidence or pages changed since its approval."""
    out = []
    for g in earlier_gates(gate):
        out.append(f"not exists (select 1 from ({latest_sql(rs, run_id, g)}) a where a.decision like 'APPROVED%' "
                   f"and a.evidence_hash is not null and (a.evidence_hash is distinct from {evidence_hash_sql(rs, run_id, g, run_dir)} "
                   f"or a.card_hash is distinct from {_q(card_hash(run_dir, g)) if run_dir is not None else 'a.card_hash'}))")
    return out


def supersede_sql(rs, run_id, gate, role, note):
    """Reopening `gate`: a SUPERSEDED row for every later gate whose latest decision is an approval."""
    later = later_gates(gate)
    if not later:
        return []
    return [f"insert into {approvals_table(rs)} (run_id, gate, decision, approver_role, approver_user, note)\n"
            f"  select run_id, gate_id, 'SUPERSEDED', {_q(role)}, current_user(), {_q(f'gate {gate} reopened: {note}')}\n"
            f"  from ({latest_sql(rs, run_id)}) where gate_id in ({_in(later)}) and decision like 'APPROVED%'"]


def approval_sql(rs, run_id, gate, decision, role, note, run_dir=None, accept_drift=False):
    """One statement that records the decision only when the gate's evidence is complete (the same checks as
    evidence_gaps) and no earlier approved gate has drifted (unless accept_drift), with the evidence hash, card hash
    and referenced query ids; for a reopen the SUPERSEDED rows of later gates; then one that shows what was recorded."""
    runloc = location(rs, None, "run")
    conds = []
    approving = decision.startswith("APPROVED")
    if approving and rs.get("mode") != "framework":
        for table, bad, _ in gate_evidence(rs, gate, run_dir, run_id):
            need = bad is None or bad.startswith("+")
            cond = (bad[1:] if bad.startswith("+") else bad) if bad else None
            q = f"select 1 from {runloc}.{table} where run_id = %s" + (f" and {cond}" if cond else "")
            conds.append(("exists" if need else "not exists") + f" ({inline(q, [run_id])})")
        if not accept_drift and run_dir is not None:   # the hashes need the pages
            conds += drift_conditions(rs, run_id, gate, run_dir)
    where = ("\n  where " + "\n    and ".join(conds)) if conds else ""
    if approving:
        hashes = (f"{evidence_hash_sql(rs, run_id, gate, run_dir)}, "
                  f"{_q(card_hash(run_dir, gate)) if run_dir is not None else 'null'}, {result_query_ids_sql(rs, run_id, gate, run_dir)}")
    else:
        hashes = "null, null, null"
    ins = (inline(f"insert into {approvals_table(rs)} (run_id, gate, decision, approver_role, approver_user, note, "
                  "evidence_hash, card_hash, result_query_ids)\n  select %s, %s, %s, %s, current_user(), %s, ",
                  [run_id, gate, decision, role, note]) + hashes + where)
    chk = inline(f"select gate, decision, approver_user, decided_at, evidence_hash, card_hash from {approvals_table(rs)} "
                 "where run_id = %s and gate = %s order by decided_at desc limit 1", [run_id, gate])
    return [ins] + (supersede_sql(rs, run_id, gate, role, note) if decision == "REOPENED" else []) + [chk]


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
    ap.add_argument("cmd", choices=["new", "init", "show", "approve", "confirm", "done", "check", "set", "reopen", "verify"])
    ap.add_argument("--runspec")
    ap.add_argument("--name")
    ap.add_argument("--views")
    ap.add_argument("--max-dates", type=int)
    ap.add_argument("--product")
    ap.add_argument("--framework-product")
    ap.add_argument("--subject-area")
    ap.add_argument("--domain", help="new: the domain this product belongs to; names its schemas ({DOMAIN})")
    ap.add_argument("--gate")
    ap.add_argument("--stage", choices=sorted(STAGE_GATE), help="the stage whose gate is meant: the same as --gate <its gate>")
    ap.add_argument("--key")
    ap.add_argument("--value")
    ap.add_argument("--file", choices=["record", "framework"], default="record")
    ap.add_argument("--decision", choices=["APPROVED", "APPROVED_WITH_EDITS", "REJECTED"])
    ap.add_argument("--approved-for", help="the roles this answer approves for, one per gate part, e.g. CENTRAL_LEAD_ROLE,DOMAIN_OWNER_ROLE")
    ap.add_argument("--note", default="")
    ap.add_argument("--user", help="confirm: the APPROVER_USER Snowflake recorded")
    ap.add_argument("--section", choices=sorted(SECTION_GATE))
    ap.add_argument("--fresh", action="store_true", help="init: archive any existing run state and start a new run id")
    ap.add_argument("--accept-drift", action="store_true",
                    help="approve / done: go on although an earlier approved gate changed since approval (needs --note)")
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
    if a.stage:
        if a.gate and gate_name(a.gate) != STAGE_GATE[a.stage]:
            sys.exit(f"--stage {a.stage} is gate {STAGE_GATE[a.stage]}, not {a.gate}: give one of them")
        a.gate = STAGE_GATE[a.stage]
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
        ddl = [DDL.format(table=approvals_table(rs))] + [x.format(table=approvals_table(rs)) for x in DDL_ADD]
        try:
            cur = connect(rs).cursor()
            for s in ddl:
                cur.execute(s)
        except NoConnection:
            sql_for_tool(run_dir, "init_approvals", ddl, "create the approvals table", rs=rs)
        if state and a.fresh:
            arch = run_dir / f"run_state.{state['run_id']}.archived.json"
            if arch.exists():
                sys.exit(f"{arch.name} exists: run {state['run_id']} was archived before; move one of them aside first")
            p.rename(arch)
            print(f"archived previous run {state['run_id']} -> {arch.name} (its APPROVALS rows stay, keyed by that run id)")
            state = None
        if state:
            print(f"resuming {state['run_id']}")
            return
        stamp = now()[:19].replace("-", "").replace(":", "").replace("T", "_")
        run_id = f"{rs['run_id_prefix']}_{stamp}_{secrets.token_hex(2)}"
        if (run_dir / f"run_state.{run_id}.archived.json").exists():
            sys.exit(f"run id {run_id} equals an archived run: run init --fresh again")
        state = {"run_id": run_id, "product": rs["product"],
                 "sections": {s: "pending" for s in sections_for(rs)}, "approvals": [], "created_at": now()}
        p.write_text(json.dumps(state, indent=2))
        print(f"new run {state['run_id']}")
        return
    if not state:
        sys.exit("no run: run_state.py init first")
    run_id = state["run_id"]
    try:   # RUN.APPROVALS is the record; run_state.json is the local copy used without a connection
        cur = connect(rs).cursor()
        db = latest_approvals(cur, rs, run_id)
    except NoConnection:
        cur, db = None, None
    is_ok = lambda g: approved(state, g, db)   # noqa: E731
    src = "RUN.APPROVALS" if db is not None else "local copy, not read from RUN.APPROVALS"

    def save():
        p.write_text(json.dumps(state, indent=2))

    def reset_sections(gates):
        """Every section of the gates' stages goes back to pending (reopening design: 01 and 02)."""
        for s in state["sections"]:
            if STAGE_GATE.get(stage_of(s)) in gates:
                state["sections"][s] = "pending"

    def supersede_local(gate, note):
        """Later gates approved in the local copy get a SUPERSEDED entry; their sections go back to pending."""
        later = [g for g in later_gates(gate) if approved(state, g)]
        for g in later:
            state["approvals"].append({"gate": g, "decision": "SUPERSEDED", "note": f"gate {gate} reopened: {note}", "at": now()})
        reset_sections([gate] + later)
        return later

    if a.cmd == "show":
        for s in sections_for(rs):
            g = SECTION_GATE[s]
            print(f"  {s} {state['sections'].get(s, 'pending'):<8} gate={g or '-':<13} {'' if g is None else ('APPROVED' if is_ok(g) else 'open')}")
        print(f"  (approvals: {src})")
        return
    if a.cmd == "verify":
        gates = [a.gate] if a.gate else [g for g in GATES if is_ok(g)]
        if cur is None:
            f = sql_for_tool(run_dir, "verify", [drift_sql(rs, run_id, g, run_dir) for g in gates],
                             "recorded vs current evidence and card hashes per approved gate: a row whose pairs differ has drifted", rs=rs)
            print(f"verify: run {f.relative_to(PKG)}; drift = EVIDENCE_HASH <> EVIDENCE_HASH_NOW or CARD_HASH <> CARD_HASH_NOW")
            return
        drift = verify(cur, rs, run_id, run_dir, gates)
        for g, what in drift:
            print(f"gate {g}: DRIFT since approval ({what}): reopen it (run_state.py reopen) or re-approve after review")
        print(f"verify: {len(gates)} gate(s) checked, {len(drift)} drifted")
        sys.exit(1 if drift else 0)
    if a.cmd in ("approve", "reopen"):
        if a.cmd == "reopen":
            if not (a.gate and a.note):
                sys.exit("reopen needs --gate and --note (why the approved gate must be decided again)")
            if not is_ok(a.gate):
                sys.exit(f"gate {a.gate} is not approved: nothing to reopen")
            a.decision = "REOPENED"
        if not (a.gate and a.decision):
            sys.exit("approve needs --gate and --decision")
        role = approver_role(rs)
        approving = a.decision.startswith("APPROVED")
        if approving and rs.get("mode") != "framework":
            typed = typed_numbers(run_dir, a.gate)
            if typed:
                sys.exit(f"gate {a.gate} is not ready: numbers are typed on its pages instead of read from a saved result.\n  "
                         + "\n  ".join(typed) + "\nWrite each as {{R:<result_id>.<COLUMN>}} (references/evidence.md "
                         "\"Result references\") and render the card again.")
        if a.approved_for:
            a.note = f"[for {a.approved_for}] {a.note or ''}".strip()
        if approving and a.accept_drift:
            if not a.note:
                sys.exit("--accept-drift needs --note (why the earlier gates' changed evidence does not change their decision)")
        if cur is None:
            stmts = approval_sql(rs, run_id, a.gate, a.decision, role, a.note, run_dir, accept_drift=a.accept_drift)
            f = sql_for_tool(run_dir, f"approve_{a.gate}", stmts,
                             f"record gate {a.gate} {a.decision}; it inserts nothing unless the gate's evidence is complete and no "
                             "earlier approved gate has drifted", rs=rs)
            state.setdefault("pending_approvals", []).append({"gate": a.gate, "decision": a.decision, "role": role,
                                                            "note": a.note, "at": now(), "sql": str(f.relative_to(PKG))})
            save()
            print(f"gate {a.gate}: {a.decision} is NOT recorded yet. Run the file; if its last query returns this decision, "
                  f"run: run_state.py confirm --runspec {a.runspec} --gate {a.gate} --user <APPROVER_USER from that row>")
            return
        if approving and rs.get("mode") != "framework":
            missing = evidence_gaps(cur, rs, run_id, a.gate, run_dir)
            if missing:
                sys.exit(f"gate {a.gate} cannot be approved: " + "; ".join(missing) + " (sections/<NN>_*.md, 'Evidence')")
            drift = verify(cur, rs, run_id, run_dir, [g for g in earlier_gates(a.gate) if is_ok(g)])
            if drift:
                listed = "; ".join(f"{g} ({w})" for g, w in drift)
                print(f"WARNING: earlier approved gates changed since approval: {listed}", file=sys.stderr)
                if not a.accept_drift:
                    sys.exit(f"gate {a.gate} cannot be approved while earlier gates have drifted: reopen them, or approve with "
                             "--accept-drift --note \"why\"")
                a.note = f"[accepted drift: {', '.join(g for g, _ in drift)}] {a.note}"
        stmts = approval_sql(rs, run_id, a.gate, a.decision, role, a.note, run_dir, accept_drift=True)
        cur.execute(stmts[0])
        if not cur.rowcount:
            sys.exit(f"gate {a.gate}: nothing recorded: the approval's evidence conditions failed (run_state.py verify, then approve again)")
        for s in stmts[1:-1]:   # reopen: SUPERSEDED rows for later approved gates
            cur.execute(s)
        row = cur.execute(stmts[-1]).fetchone()
        user = row[2]
        state["approvals"].append({"gate": a.gate, "decision": a.decision, "role": role, "user": user, "note": a.note, "at": now(),
                                   "evidence_hash": row[4], "card_hash": row[5]})
        if a.cmd == "reopen":
            db = latest_approvals(cur, rs, run_id)
            later = [g for g in later_gates(a.gate) if db.get(g, {}).get("DECISION") == "SUPERSEDED"]
            for g in later:
                state["approvals"].append({"gate": g, "decision": "SUPERSEDED", "note": f"gate {a.gate} reopened: {a.note}", "at": now()})
            reset_sections([a.gate] + later)
            print(f"superseded later gates: {', '.join(later) or 'none'}")
        save()
        print(f"gate {a.gate}: {a.decision} by {user} ({role})")
        return
    if a.cmd == "confirm":   # a decision recorded by the SQL tool (approve with no connection)
        pend = [x for x in state.get("pending_approvals", []) if canonical_gate(x["gate"]) == a.gate]
        if not pend:
            sys.exit("confirm needs --gate with a pending approval")
        x = pend[-1]
        if db is not None:   # the row must be in RUN.APPROVALS; its user is the approver
            row = db.get(a.gate)
            if not row or row["DECISION"] != x["decision"]:
                sys.exit(f"gate {a.gate}: RUN.APPROVALS has {row['DECISION'] if row else 'no row'}, not {x['decision']}: "
                         "the SQL tool recorded nothing (its conditions failed); fix the evidence and approve again")
            entry = {"user": row["APPROVER_USER"], "recorded_by": "sql tool", "verified": True,
                     "evidence_hash": row.get("EVIDENCE_HASH"), "card_hash": row.get("CARD_HASH")}
        else:
            if not a.user:
                sys.exit("confirm with no connection needs --user (APPROVER_USER of the row the SQL tool returned)")
            entry = {"user": a.user, "recorded_by": "sql tool", "verified": False, "status": "unverified"}
        state["approvals"].append({"gate": a.gate, "decision": x["decision"], "role": x["role"], "note": x["note"], "at": now(), **entry})
        if x["decision"] == "REOPENED":
            later = supersede_local(a.gate, x["note"])
            print(f"superseded later gates: {', '.join(later) or 'none'}")
        state["pending_approvals"] = [y for y in state["pending_approvals"] if y is not x]
        save()
        print(f"gate {a.gate}: {x['decision']} by {entry['user']} ({x['role']}), recorded in Snowflake by the SQL tool"
              + ("" if entry["verified"] else " (unverified: no connection to read RUN.APPROVALS)"))
        return
    if a.cmd == "check":
        ok = is_ok(a.gate)
        print(f"gate {a.gate}: {'APPROVED' if ok else 'open'} ({src})")
        sys.exit(0 if ok else 1)
    if a.cmd == "done":
        if a.section not in state["sections"]:
            sys.exit(f"section {a.section} is not part of this run ({sorted(state['sections'])})")
        g = SECTION_GATE[a.section]
        if g and not is_ok(g):
            sys.exit(f"section {a.section} cannot be done: gate {g} not approved ({src})")
        if g and cur is not None:
            drift = verify(cur, rs, run_id, run_dir, [x for x in earlier_gates(g) + [g] if is_ok(x)])
            if drift:
                listed = "; ".join(f"{x} ({w})" for x, w in drift)
                if not a.accept_drift:
                    sys.exit(f"section {a.section} cannot be done: approved gates changed since approval: {listed} "
                             "(reopen, or --accept-drift)")
                print(f"WARNING: drift accepted: {listed}", file=sys.stderr)
        state["sections"][a.section] = "done"
        save()
        print(f"section {a.section} done")


if __name__ == "__main__":
    main()
