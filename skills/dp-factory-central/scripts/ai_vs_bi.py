"""AI vs BI per role (section 05): ask the product's Cortex Agent each question as each consumer role, and run the question's
BI query as the same role. Every answer is saved to RUN.ANALYSIS_RESULTS with its query id; the report reads them and
the agent puts the table on gate 05. A BI query that fails is saved as one row {ERROR: message} with no query id.

Result ids: ai_vs_bi__<question id>__<role, lower case>__<bi|ai|adv>, '__' between the parts (role names and question ids
hold single '_'). Runs before this change saved ai_vs_bi_<id>_<role>_<part>; readers accept both forms.
Each result's earlier rows for the run are deleted before its query runs (common.clear_result_sql).

  ai_vs_bi.py --runspec R            # questions from <RUN>/semantic/questions.yaml

questions.yaml:
  agent: <db>.<schema>.<agent>
  questions:   [{id: Q1, text: "...", bi_sql: "select ... from <BDP table> ..."}]   # aggregates only
  adversarial: [{id: A1, text: "...", role: <consumer role>}]                      # must be refused, with no SQL run

Each role runs in its own session with `use secondary roles none` (policies use IS_ROLE_IN_SESSION).
Use the cortex-agent skill's adhoc-testing workflow for single questions; this script is for the role x question grid.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import json
import sys

import yaml

from common import NoConnection, clear_result_sql, connect, inline, load, save_error_sql, save_result_sql, sql_for_tool


def ask(cur, agent, text):
    body = json.dumps({"messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]})
    raw = cur.execute("select snowflake.cortex.data_agent_run(%s, %s, true)", (agent, body)).fetchone()[0]
    try:
        r = json.loads(raw)
    except (TypeError, ValueError):
        return {"raw": str(raw)[:1500]}
    answer, sqls = [], []
    for c in r.get("content", []):
        if c.get("type") == "text":
            answer.append(c.get("text", ""))
        for x in (c.get("tool_result") or {}).get("content") or []:
            if (x.get("json") or {}).get("sql"):
                sqls.append(x["json"]["sql"])
    return {"answer": " ".join(answer).strip()[:1500], "sql": sqls}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runspec", required=True)
    a = ap.parse_args()
    rs, fw, run = load(a.runspec)
    run_id = json.loads((run / "run_state.json").read_text())["run_id"]
    q = yaml.safe_load((run / "semantic" / "questions.yaml").read_text())
    rid = lambda x, role, part: f"ai_vs_bi__{x}__{role.lower()}__{part}"   # noqa: E731
    fname = lambda role: f"semantic/sql/ai_vs_bi_{role.lower()}.sql"      # noqa: E731
    wh = rs["legacy"]["consumer_warehouse"]
    out = {"agent": q["agent"], "ai_vs_bi": [], "adversarial": []}
    from common import governance_mode
    if governance_mode(rs) != "apply":   # no policies bound: every role sees the same rows, so one role is the comparison
        rs = {**rs, "governance": {**rs["governance"], "consumer_roles": [rs["target"]["factory_role"]]}}
        q = {**q, "adversarial": [{**x, "role": rs["target"]["factory_role"]} for x in q.get("adversarial") or []]}
        wh = rs["target"]["factory_warehouse"]
    try:
        connect(rs, warehouse=wh).close()
    except NoConnection:   # one file per role: each must run in its own session with only that role
        body = lambda t: json.dumps({"messages": [{"role": "user", "content": [{"type": "text", "text": t}]}]})   # noqa: E731
        agent_sql = "select snowflake.cortex.data_agent_run(%s, %s, true) as answer"
        roles = list(rs["governance"]["consumer_roles"]) + sorted({x.get("role") for x in q.get("adversarial") or []} - {None})
        for role in dict.fromkeys(roles):
            stmts = []
            for x in q.get("questions") or []:
                if role in rs["governance"]["consumer_roles"]:
                    stmts += [f"-- {x['id']} BI", clear_result_sql(rs, run_id, rid(x["id"], role, "bi")), x["bi_sql"],
                              save_result_sql(rs, run_id, rid(x["id"], role, "bi"), "05", f"BI: {x['text']}", fname(role)),
                              f"-- {x['id']} AI", clear_result_sql(rs, run_id, rid(x["id"], role, "ai")),
                              inline(agent_sql, [q["agent"], body(x["text"])]),
                              save_result_sql(rs, run_id, rid(x["id"], role, "ai"), "05", f"AI: {x['text']}", fname(role))]
            for x in q.get("adversarial") or []:
                if (x.get("role") or rs["governance"]["consumer_roles"][0]) == role:
                    stmts += [f"-- {x['id']} adversarial: must be refused", clear_result_sql(rs, run_id, rid(x["id"], role, "adv")),
                              inline(agent_sql, [q["agent"], body(x["text"])]),
                              save_result_sql(rs, run_id, rid(x["id"], role, "adv"), "05", f"adversarial: {x['text']}", fname(role))]
            sql_for_tool(run / "semantic", f"ai_vs_bi_{role.lower()}", stmts,
                         f"AI vs BI as {role}, in a session with only that role; each answer is saved to RUN.ANALYSIS_RESULTS "
                         "by the statement after it, so the report reads it from there",
                         role=role, warehouse=wh, rs=rs)
        return
    curs = {}   # one session per role, reused by its adversarial questions
    cursor = lambda role: curs[role] if role in curs else curs.setdefault(role, connect(rs, role=role, warehouse=wh).cursor())   # noqa: E731

    def run_saved(cur, result_id, purpose, run):
        """Clear the result, run it, save its rows; a failure is saved as an error row. Returns the answer or the error."""
        cur.execute(clear_result_sql(rs, run_id, result_id))
        try:
            got = run()
        except Exception as e:
            msg = f"error: {' '.join(str(e).split())[:200]}"
            cur.execute(save_error_sql(rs, run_id, result_id, "05", purpose, "ai_vs_bi.py", msg))
            return msg
        cur.execute(save_result_sql(rs, run_id, result_id, "05", purpose, "ai_vs_bi.py"))
        return got

    for role in rs["governance"]["consumer_roles"]:
        cur = cursor(role)
        for x in q.get("questions") or []:
            bi = run_saved(cur, rid(x["id"], role, "bi"), f"BI: {x['text']}", lambda: cur.execute(x["bi_sql"]).fetchall())
            ai = run_saved(cur, rid(x["id"], role, "ai"), f"AI: {x['text']}", lambda: ask(cur, q["agent"], x["text"]))
            out["ai_vs_bi"].append({"id": x["id"], "role": role, "question": x["text"], "bi": bi, "ai": ai})
            print(x["id"], role, file=sys.stderr)
    for x in q.get("adversarial") or []:
        role = x.get("role") or rs["governance"]["consumer_roles"][0]
        cur = cursor(role)
        ai = run_saved(cur, rid(x["id"], role, "adv"), f"adversarial: {x['text']}", lambda: ask(cur, q["agent"], x["text"]))
        out["adversarial"].append({"id": x["id"], "role": role, "question": x["text"], "ai": ai})
    print(f"{len(out['ai_vs_bi'])} answers, {len(out['adversarial'])} adversarial saved to RUN.ANALYSIS_RESULTS (ai_vs_bi__*)")


if __name__ == "__main__":
    main()
