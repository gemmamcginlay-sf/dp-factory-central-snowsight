"""AI vs BI per role (section 05): ask the product's Cortex Agent each question as each consumer role, and run the question's
BI query as the same role. Writes <RUN>/semantic/ai_vs_bi.json; the agent compares the two and puts the table on gate 05.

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

from common import NoConnection, connect, inline, load, sql_for_tool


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
    q = yaml.safe_load((run / "semantic" / "questions.yaml").read_text())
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
                    stmts += [f"-- {x['id']} BI", x["bi_sql"], f"-- {x['id']} AI", inline(agent_sql, [q["agent"], body(x["text"])])]
            for x in q.get("adversarial") or []:
                if (x.get("role") or rs["governance"]["consumer_roles"][0]) == role:
                    stmts += [f"-- {x['id']} adversarial: must be refused", inline(agent_sql, [q["agent"], body(x["text"])])]
            sql_for_tool(run / "semantic", f"ai_vs_bi_{role.lower()}", stmts,
                         f"AI vs BI as {role}, in a session with only that role: put each result into semantic/ai_vs_bi.json "
                         "in the shape this script writes (agent, ai_vs_bi[id, role, question, bi, ai], adversarial[id, role, question, ai])",
                         role=role, warehouse=wh, rs=rs)
        return
    for role in rs["governance"]["consumer_roles"]:
        cur = connect(rs, role=role, warehouse=wh).cursor()
        for x in q.get("questions") or []:
            try:
                bi = cur.execute(x["bi_sql"]).fetchall()
            except Exception as e:
                bi = f"error: {' '.join(str(e).split())[:200]}"
            out["ai_vs_bi"].append({"id": x["id"], "role": role, "question": x["text"], "bi": bi, "ai": ask(cur, q["agent"], x["text"])})
            print(x["id"], role, file=sys.stderr)
    for x in q.get("adversarial") or []:
        cur = connect(rs, role=x.get("role") or rs["governance"]["consumer_roles"][0], warehouse=wh).cursor()
        out["adversarial"].append({"id": x["id"], "role": x.get("role"), "question": x["text"], "ai": ask(cur, q["agent"], x["text"])})
    p = run / "semantic" / "ai_vs_bi.json"
    p.write_text(json.dumps(out, indent=2, default=str))
    print(f"{len(out['ai_vs_bi'])} answers, {len(out['adversarial'])} adversarial -> {p}")


if __name__ == "__main__":
    main()
