"""Turn <RUN>/analysis/dq_rules.yaml (approved at gate 02) into what sections 03 and 05 apply. Deterministic; no Snowflake calls.

  dq_rules.py tests --runspec R    # <RUN>/build/dq_tests.yml: the dbt tests per model and column, each with meta.dq_id
                                   # (merge them into the model YAML; dbt refuses a second patch of the same model)
  dq_rules.py dmfs  --runspec R    # <RUN>/governance/dq_dmfs.sql: DMFs with expectations named after the rule ids
  dq_rules.py check --runspec R    # exit 1 unless every build_test rule has a dbt test carrying its dq_id
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import re
import sys

import yaml

from common import load, location, pkg_path
from validate_framework import central_location, central_run_dir, validate_dq_rules


MODEL_LEVEL = {   # check -> (generic test, arguments built from the rule)
    "unique_combination": ("dpf_unique_combination", lambda r: {"columns": r["columns"]}),
    "relationship_asof": ("dpf_relationship_asof", lambda r: {"date_column": r["date_column"], "child_columns": r["columns"],
                                                              "to": r["to"], "parent_columns": r["parent_columns"]}),
    "row_count": ("dpf_not_empty", lambda r: {}),
    "expect_empty": ("dpf_expect_empty", lambda r: {"group_column": r["group_column"]} if r.get("group_column") else {}),
    "scd2_single_current": ("dpf_single_current", lambda r: {"key_columns": r["columns"]}),
    "scd2_no_overlap": ("dpf_no_overlap", lambda r: {"key_columns": r["columns"]}),
    "freshness_business_date": ("dpf_business_date_freshness", lambda r: {"date_expression": r["columns"][0],
                                                                          "max_lag_business_days": r.get("threshold", 1)}),
}
COLUMN_LEVEL = {
    "not_null": ("not_null", lambda r: {}),
    "unique": ("unique", lambda r: {}),
    "accepted_values": ("accepted_values", lambda r: {"values": r["values"]}),
    "relationship": ("relationships", lambda r: {"to": r["to"], "field": r["field"]}),
}


def rules_of(run):
    p = run / "analysis" / "dq_rules.yaml"
    if not p.exists():
        sys.exit(f"no {p}: section 02 writes it")
    rules = (yaml.safe_load(p.read_text()) or {}).get("rules") or []
    probs = validate_dq_rules(rules)
    if probs:
        sys.exit("dq_rules.yaml is not valid:\n  " + "\n  ".join(probs))
    return rules


def config(r):
    c = {"severity": r["severity"], "meta": {"dq_id": r["id"]}}
    # freshness returns at most one row, and its lag threshold is max_lag_business_days: no error_if / warn_if
    if r.get("threshold") and r["check"] != "freshness_business_date":
        c["error_if" if r["severity"] == "error" else "warn_if"] = f">{r['threshold']}"
    if r.get("where"):
        c["where"] = r["where"]
    return c


def tests(rules):
    """{model: {"data_tests": [...], "columns": {column: [...]}}}; custom_sql rules become singular tests."""
    out, singular = {}, []
    for r in rules:
        if not r.get("build_test"):
            continue
        if r["check"] == "custom_sql":
            singular.append(r)
            continue
        m = out.setdefault(r["object"], {"data_tests": [], "columns": {}})
        if r["check"] in COLUMN_LEVEL:
            name, args = COLUMN_LEVEL[r["check"]]
            for col in r["columns"]:
                m["columns"].setdefault(col, []).append({name: {**args(r), "config": config(r)}})
        else:
            name, args = MODEL_LEVEL[r["check"]]
            m["data_tests"].append({name: {**args(r), "config": config(r)}})
    return out, singular


def dmf_sql(rules, rs, fw=None):
    layer_key = {"FDP": "fdp", "BDP": "bdp", "UC": "uc", "FACADE": "facade",
                 "SEMANTIC": "semantic"}
    lines, scheduled = [f"-- dp-factory: DMFs with expectations from analysis/dq_rules.yaml (gate 02). Run as {rs['target']['factory_role']}.",
                        "-- Expectation names are the DQ ids. A rule with a filter is applied with the data-quality skill, workflows/dmf-filter.md."], set()
    for r in rules:
        if r.get("monitor") != "dmf":
            continue
        key = layer_key.get(str(r["layer"]).upper())
        if not key:
            sys.exit(f"{r['id']}: layer {r['layer']} has no location (one of {sorted(layer_key)})")
        dom = str(r.get("domain") or "").upper() or None   # a rule on a shared BDP: domain SHARED
        t = f"{location(rs, fw or {}, key, domain=dom)}.{r['object'].upper()}"   # the schema the organisation gave, or the default
        fn = r["dmf"]["function"]
        cols = ", ".join(r.get("columns") or []) if fn.upper().split(".")[-1] != "ROW_COUNT" else ""
        exp = re.sub(r"[^A-Za-z0-9_]", "_", r["id"])
        if t not in scheduled:
            lines.append(f"alter table {t} set data_metric_schedule = 'TRIGGER_ON_CHANGES';")
            scheduled.add(t)
        lines.append(f"alter table {t} add data metric function {fn} on ({cols});")
        lines.append(f"alter table {t} modify data metric function {fn} on ({cols}) add expectation {exp} ({r['dmf']['expectation']});")
        if r["dmf"].get("filter"):
            lines.append(f"-- {r['id']}: add filter {r['dmf']['filter']!r} (data-quality workflows/dmf-filter.md)")
    lines.append(f"-- check: select * from table(system$evaluate_data_quality_expectations(ref_entity_name => '<table>'));")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tests", "dmfs", "check"])
    ap.add_argument("--runspec", required=True)
    a = ap.parse_args()
    rs, fw, run = load(a.runspec)
    rules = rules_of(run)
    if a.cmd == "tests":
        t, singular = tests(rules)
        doc = {"version": 2, "models": [{"name": m, **({"data_tests": v["data_tests"]} if v["data_tests"] else {}),
                                         **({"columns": [{"name": c, "data_tests": ts} for c, ts in v["columns"].items()]} if v["columns"] else {})}
                                        for m, v in t.items()]}
        p = run / "build" / "dq_tests.yml"
        p.write_text("# generated by dq_rules.py tests: merge into the model YAML (one patch per model)\n" + yaml.safe_dump(doc, sort_keys=False))
        print(f"{sum(len(v['data_tests']) + sum(len(x) for x in v['columns'].values()) for v in t.values())} tests for {len(t)} models -> {p}")
        for r in singular:
            print(f"  {r['id']}: custom_sql -> write tests/dq_{r['id'].lower().replace('-', '_')}.sql with config meta dq_id {r['id']}")
    elif a.cmd == "dmfs":
        p = run / "governance" / "dq_dmfs.sql"
        p.write_text(dmf_sql(rules, rs, fw))
        print(f"{sum(r.get('monitor') == 'dmf' for r in rules)} DMF expectations -> {p}")
    else:
        # every rule's test is in the estate's one project (a sandbox keeps a copy in <RUN>/central/dbt)
        central_dir = central_run_dir(fw or {}, rs)
        folders = [pkg_path(central_dir) / "dbt"] if central_dir else []
        text = "\n".join(p.read_text() for d in folders if d.exists() for p in list(d.rglob("*.yml")) + list((d / "tests").rglob("*.sql")))
        # dq_id as YAML meta, a config(meta={'dq_id': ...}) call, or a `-- dq_id: DQ-nn` comment
        missing = [r["id"] for r in rules if r.get("build_test")
                   and not re.search(rf"dq_id['\"]?\s*[:=]\s*['\"]?{re.escape(r['id'])}\b", text)]
        print("every build_test rule has a dbt test" if not missing else f"no dbt test carries dq_id: {', '.join(missing)}")
        sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
