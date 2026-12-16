"""Visual run report for dp-factory: one self-contained, Snowflake-branded HTML page per run.

  render_report.py --runspec R        # writes <RUN>/report.html from the run's documents, gate cards and run state

render_gate.py calls it after every gate card, so the report fills in as the run goes. It reads files only (no Snowflake
queries), draws charts as inline SVG and data models with Mermaid (pinned copy in assets/vendor, embedded; no network), and shows "not run yet" for steps
without outputs. Content comes from the run's own documents; nothing is summarised by AI.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import collections
import datetime as dt
import html
import json
import math
import os
import pathlib
import re
import sys

import yaml

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import PKG, SKILL_DIR, SECTION_GATE, location, fmt_at, framework_path, is_framework_mode, load, sections_for  # noqa: E402
from render_gate import BAD, OK, WARN, inline, load_glossary, md_to_html  # noqa: E402

STEPS = {   # section -> (tab title, what the step shows, documents in <RUN>, gate card)
    "00": ("Framework", "The estate's data model and the framework every product follows",
           ["analysis/data_model.md", "analysis/estate_model.md", "analysis/principles_check.md", "framework_rationale.md"], "00_framework.md"),
    "01": ("Scope", "What the estate holds, who uses it, and what this product rebuilds", [], "01_scope.md"),
    "02": ("From today to the design", "What was wrong today, how each problem was answered, the model it leads to, and every column and report traced from legacy to new",
           ["analysis/findings.md", "analysis/data_model.md", "analysis/dq_baseline.md", "analysis/assumptions.md", "analysis/rules.md",
            "design/design.md", "design/design_decisions.md", "analysis/hydration/register.md"],
           "02_design.md"),
    "03": ("Build", "The dbt project: models, tests and the verifier's result", [], "03_build.md"),
    "04": ("Parity", "New results against legacy, and every difference explained", ["design/parity_ledger.md"], "04_parity.md"),
    "05": ("Serve & govern", "Semantic view, agent, what each role can see, and the quality monitors", [], "05_serve_govern.md"),
    "06": ("Handover", "What must close before production, how to run it, what was delivered and who decided", ["EVIDENCE.md"], None),
}
LAYER_ORDER = ["FDP", "BDP", "UC", "SEMANTIC", "FACADE", "RETIRE", "CONSUME", "ROW ACCESS"]
DOC_TITLES = {"analysis/findings.md": "What we found", "analysis/data_model.md": "Data model", "analysis/dq_baseline.md": "Quality baseline",
              "analysis/assumptions.md": "Assumptions tested", "analysis/rules.md": "Legacy rules and where they go",
              "design/design.md": "Layers, materialisation and unit tests", "design/design_decisions.md": "Design decisions",
              "analysis/estate_model.md": "Estate model", "analysis/principles_check.md": "Principles check",
              "framework_rationale.md": "Framework rationale and decisions", "design/parity_ledger.md": "Parity ledger", "EVIDENCE.md": "Evidence"}
PALETTE = ["#29B5E8", "#11567F", "#49C0B6", "#7D44CF", "#FF9F36", "#D45B90", "#8A99A8", "#0D2B3E"]

CSS = """
:root{--blue:#29B5E8;--deep:#11567F;--navy:#0D2B3E;--teal:#49C0B6;--ink:#1F2D3D;--muted:#5E6E80;--line:#E1E8EF;--bg:#F6F9FB;--soft:#E8F7FC;
 --ok:#1F8A5B;--ok-bg:#E6F6EE;--bad:#C2362F;--bad-bg:#FDECEB;--warn:#B86A00;--warn-bg:#FFF5E6}
*{box-sizing:border-box}body{margin:0;font-family:"Lato",-apple-system,"Segoe UI",Helvetica,Arial,sans-serif;color:var(--ink);background:#fff;font-size:15.5px;line-height:1.6}
img,svg{max-width:100%;height:auto}a{color:var(--deep)}
code{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12.5px;background:#EAF1F6;border-radius:4px;padding:1px 5px}
pre{background:var(--navy);color:#E6F0F7;border-radius:8px;padding:12px 14px;overflow:auto;font-size:12.5px}pre code{background:none;color:inherit}
header{background:#fff;border-bottom:3px solid var(--blue);position:sticky;top:0;z-index:20}
.bar{max-width:1240px;margin:0 auto;display:flex;align-items:center;gap:18px;padding:12px clamp(16px,3vw,28px)}
.logo{height:30px;width:auto}.title{border-left:1px solid var(--line);padding-left:18px;line-height:1.25}
.title b{display:block;font-size:18px;font-weight:800;color:var(--blue)}.title span{font-size:13px;color:var(--muted)}
.chips{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.chip{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:12.5px;color:var(--muted);background:var(--bg)}.chip b{color:var(--ink)}
nav.tabs{max-width:1240px;margin:0 auto;display:flex;gap:2px;padding:0 clamp(16px,3vw,28px);overflow-x:auto}
nav.tabs button{border:0;background:none;font:inherit;font-size:14px;font-weight:700;color:var(--muted);padding:9px 13px;border-bottom:3px solid transparent;margin-bottom:-3px;cursor:pointer;white-space:nowrap;display:flex;gap:7px;align-items:center}
nav.tabs button.on{color:var(--deep);border-bottom-color:var(--deep)}nav.tabs button:hover{color:var(--deep)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;background:#C9D3DC}.dot.APPROVED,.dot.APPROVED_WITH_EDITS,.dot.done{background:var(--ok)}
.dot.REJECTED{background:var(--bad)}.dot.OPEN{background:#F5A623}
main{max-width:1240px;margin:0 auto;padding:28px clamp(16px,3vw,28px) 80px}
.panel{display:none}.panel.on{display:block}
h1{font-size:28px;margin:0 0 4px;color:var(--navy)}h2{font-size:20px;margin:30px 0 10px;color:var(--navy)}h3{font-size:16px;margin:18px 0 6px}
.lead{color:var(--muted);margin:0 0 18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:18px}
.card{border:1px solid var(--line);border-radius:12px;padding:16px 18px;background:#fff;min-width:0}
.card h3{margin:0 0 10px;font-size:15px;color:var(--deep)}.card .note{font-size:12.5px;color:var(--muted);margin-top:8px}
.wide{grid-column:1/-1}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0 4px}
.tile{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:var(--bg)}.tile .n{font-size:26px;font-weight:800;color:var(--navy);line-height:1.1}
.tiles.outcome .tile{background:#fff;border-left:4px solid #29B5E8}.tiles.outcome .t{font-size:12.5px;color:var(--muted)}
.panel,[id]{scroll-margin-top:130px}
details.fold>summary{cursor:pointer;list-style:none}details.fold>summary h3{display:inline}details.fold>summary::before{content:'▸ ';color:var(--muted)}details.fold[open]>summary::before{content:'▾ '}
.why{background:var(--soft);border-radius:10px;padding:14px 18px;margin:0 0 16px}.why b{color:var(--navy)}
.red{border-left:4px solid var(--bad)!important}
.dateline{border-left:4px solid #29B5E8;padding:8px 12px;margin:10px 0;background:var(--bg);border-radius:6px}
.tile .t{font-size:12.5px;color:var(--muted)}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin:14px 0}
.stage{border-radius:10px;padding:10px 12px;border:1px solid var(--line);background:#fff;cursor:pointer}.stage:hover{border-color:var(--blue)}
.stage .s{font-size:11.5px;font-weight:800;letter-spacing:.06em;color:var(--muted)}.stage .t{font-weight:700;font-size:14px}
.stage .d{font-size:12px;margin-top:4px}.stage.APPROVED,.stage.APPROVED_WITH_EDITS,.stage.done{background:var(--ok-bg);border-color:#BFE6D1}
.stage.REJECTED{background:var(--bad-bg)}.stage.OPEN{background:var(--warn-bg);border-color:#F6D9A8}
.badge{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:800}.b-ok{background:var(--ok-bg);color:var(--ok)}
.b-bad{background:var(--bad-bg);color:var(--bad)}.b-warn{background:var(--warn-bg);color:var(--warn)}.b-none{background:var(--bg);color:var(--muted)}
.empty{border:1px dashed var(--line);border-radius:12px;padding:28px;text-align:center;color:var(--muted);background:var(--bg)}
.tbl{overflow-x:auto;border:1px solid var(--line);border-radius:8px;margin:8px 0}table{border-collapse:collapse;width:100%;font-size:13.5px}
th{text-align:left;background:var(--bg);color:var(--muted);font-size:11.5px;letter-spacing:.05em;text-transform:uppercase;padding:8px 10px;border-bottom:1px solid var(--line)}
td{padding:8px 10px;border-bottom:1px solid #EEF2F6;vertical-align:top}tr:last-child td{border-bottom:0}
details.doc{border:1px solid var(--line);border-radius:10px;margin:10px 0;background:#fff}details.doc summary{cursor:pointer;padding:10px 14px;font-weight:700;color:var(--deep)}
details.doc .body{padding:0 16px 14px;overflow-x:auto}
.legend{display:flex;gap:12px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin-top:6px}.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.matrix td.y{background:var(--soft);text-align:center;color:var(--deep);font-weight:800}.matrix td.n{text-align:center;color:#C9D3DC}
.diagram{overflow-x:auto}pre.mermaid{background:#fff;color:var(--ink);padding:6px;margin:0;text-align:center;font-size:13px}pre.mermaid:not([data-processed]){color:#fff}
.diagram.natural{overflow:auto;max-height:900px;cursor:default}.diagram.natural svg{max-width:none!important}
footer{color:var(--muted);font-size:12px;text-align:center;padding:10px 0 30px}
.tbl td,.tbl th{max-width:360px;overflow-wrap:break-word;word-break:normal}.tbl th{white-space:nowrap}
.tbl tr>:first-child{position:sticky;left:0;background:#fff;z-index:1;box-shadow:1px 0 0 var(--line);min-width:120px}
.tbl thead tr>:first-child{background:var(--bg)}
h2.sec{border-top:1px solid var(--line);padding-top:22px;margin-top:34px;scroll-margin-top:120px}
nav.jump{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 4px}nav.jump a{font-size:13px;text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:3px 12px;background:var(--bg)}
nav.jump a:hover{border-color:var(--blue)}
nav.tabs button.todo{opacity:.45}
.tile[data-go]{cursor:pointer}.tile[data-go]:hover{border-color:var(--blue)}
p.status{background:var(--soft);border-radius:8px;padding:8px 14px}
ol.finds{padding-left:22px}ol.finds li{margin:0 0 14px}ol.finds li div{margin:2px 0}
.lab{display:inline-block;min-width:78px;font-size:11.5px;font-weight:800;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)}
.diagram{cursor:zoom-in}
#zoom{display:none;position:fixed;inset:0;background:rgba(13,43,62,.55);z-index:50;cursor:zoom-out;padding:3vh 2vw}
#zoom.on{display:block}#zoom .zbody{background:#fff;border-radius:12px;width:100%;height:100%;overflow:auto;padding:16px}
#zoom svg{max-width:none!important;width:auto!important;height:auto;min-width:900px}
@media(max-width:760px){.title span,.chips{display:none}}
@media print{header nav.tabs{display:none}.panel{display:block;page-break-before:always}}
"""


# ---------------------------------------------------------------- reading the run's documents
def read(p):
    return p.read_text() if p and p.exists() else ""


def tables(md):
    """Markdown tables as [(headers, rows)], cells stripped of backticks and bold."""
    out, cur = [], None
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s[1:-1])]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            if cur is None:
                cur = (cells, [])
                out.append(cur)
            else:
                cur[1].append(cells)
        else:
            cur = None
    return out


def table_with(md, *names):
    """First table whose header contains all names (case-insensitive); returns (headers, rows, index of each name)."""
    for h, rows in tables(md):
        low = [x.lower() for x in h]
        idx = [next((i for i, x in enumerate(low) if n in x), None) for n in names]
        if None not in idx:
            return h, rows, idx
    return None


def plain(t):
    """Markdown emphasis and code ticks removed; literal stars (a mask such as '****') are kept."""
    t = re.sub(r"`", "", str(t))
    t = re.sub(r"\*\*([^*\s][^*]*?)\*\*", r"\1", t)
    t = re.sub(r"(?<![\w*'])\*([^*\s][^*]*?)\*(?![\w*'])", r"\1", t)
    return t.strip()


def status_of(text):
    t = re.sub(r"`[^`]*`", "", text)
    if re.search(BAD, t, re.I) or "❌" in t or "conflict" in t.lower():
        return "bad"
    if re.search(WARN, t, re.I) or "⚠" in t or "depart" in t.lower():
        return "warn"
    if re.search(OK, t, re.I) or "✅" in t or "follows" in t.lower():
        return "ok"
    return "none"


def mermaid_blocks(md):
    return re.findall(r"```mermaid\s*\n(.*?)```", md, flags=re.S)


# ---------------------------------------------------------------- SVG charts
def esc(t):
    return html.escape(str(t), quote=True)


def bars(items, title_w=170, unit=""):
    """Horizontal bars: items = [(label, value, colour)]."""
    if not items:
        return ""
    w, rh = 560, 26
    mx = max(v for _, v, _ in items) or 1
    h = rh * len(items) + 6
    out = [f"<svg viewBox='0 0 {w} {h}' width='{w}' role='img'>"]
    for i, (lab, v, col) in enumerate(items):
        y = i * rh + 4
        bw = max(2, (w - title_w - 60) * v / mx)
        out.append(f"<text x='{title_w - 8}' y='{y + 15}' text-anchor='end' font-size='12.5' fill='#1F2D3D'>{esc(lab[:28])}</text>"
                   f"<rect x='{title_w}' y='{y + 3}' width='{bw:.1f}' height='16' rx='3' fill='{col}'/>"
                   f"<text x='{title_w + bw + 6}' y='{y + 15}' font-size='12.5' fill='#5E6E80'>{v:,}{unit}</text>")
    return "".join(out) + "</svg>"


def donut(parts, label):
    """parts = [(name, value, colour)]."""
    total = sum(v for _, v, _ in parts)
    if not total:
        return ""
    r, cx, cy, sw = 52, 70, 70, 20
    out, a = [f"<svg viewBox='0 0 330 140' width='330' role='img'>"], -math.pi / 2
    for name, v, col in parts:
        if not v:
            continue
        b = a + 2 * math.pi * v / total
        if v == total:
            out.append(f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='none' stroke='{col}' stroke-width='{sw}'/>")
        else:
            x1, y1, x2, y2 = cx + r * math.cos(a), cy + r * math.sin(a), cx + r * math.cos(b), cy + r * math.sin(b)
            out.append(f"<path d='M{x1:.2f},{y1:.2f} A{r},{r} 0 {1 if b - a > math.pi else 0} 1 {x2:.2f},{y2:.2f}' fill='none' stroke='{col}' stroke-width='{sw}'/>")
        a = b
    out.append(f"<text x='{cx}' y='{cy + 2}' text-anchor='middle' font-size='22' font-weight='800' fill='#0D2B3E'>{total}</text>"
               f"<text x='{cx}' y='{cy + 19}' text-anchor='middle' font-size='11' fill='#5E6E80'>{esc(label)}</text>")
    for i, (name, v, col) in enumerate(p for p in parts if p[1]):
        out.append(f"<rect x='160' y='{24 + i * 22}' width='11' height='11' rx='2' fill='{col}'/>"
                   f"<text x='178' y='{34 + i * 22}' font-size='12.5' fill='#1F2D3D'>{esc(name)}: {v}</text>")
    return "".join(out) + "</svg>"


STATUS_COL = {"ok": "#1F8A5B", "warn": "#F5A623", "bad": "#C2362F", "none": "#C9D3DC"}


def status_donut(statuses, label, names=("confirmed / passed", "partial / warning", "refuted / failed", "other")):
    c = collections.Counter(statuses)
    return donut([(names[0], c["ok"], STATUS_COL["ok"]), (names[1], c["warn"], STATUS_COL["warn"]),
                  (names[2], c["bad"], STATUS_COL["bad"]), (names[3], c["none"], STATUS_COL["none"])], label)


# ---------------------------------------------------------------- diagrams (a small Mermaid subset, drawn as SVG)
NODE = re.compile(r"([A-Za-z_][\w]*)\s*(?:\[\"?([^\]\"]+)\"?\]|\(\"?([^)\"]+)\"?\)|\{\"?([^}\"]+)\"?\})?")


def parse_flowchart(src):
    nodes, edges, groups, order, cur = {}, [], {}, [], None
    for raw in src.splitlines()[1:]:
        for stmt in raw.split(";"):
            s = stmt.strip()
            if not s or s.startswith("%%") or s.startswith(("style ", "classDef ", "class ", "click ", "direction ")):
                continue
            m = re.match(r"subgraph\s+(\w+)(?:\s*\[\"?([^\]\"]+)\"?\])?(?:\s+\"?(.+?)\"?)?$", s)
            if m:
                cur = m.group(1)
                groups[cur] = (m.group(2) or m.group(3) or cur).strip()
                order.append(cur)
                continue
            if s == "end":
                cur = None
                continue
            if "-->" in s or "---" in s or "-.->" in s:
                parts = re.split(r"\s*(?:-\.->|-->|---)(?:\|[^|]*\|)?\s*", s)
                sides = []
                for p in parts:
                    ids = []
                    for tok in p.split("&"):
                        mm = NODE.match(tok.strip())
                        if mm:
                            nid = mm.group(1)
                            lab = mm.group(2) or mm.group(3) or mm.group(4)
                            nodes.setdefault(nid, {"label": nid, "group": cur})
                            if lab:
                                nodes[nid]["label"] = lab
                            ids.append(nid)
                    sides.append(ids)
                for a, b in zip(sides, sides[1:]):
                    edges += [(x, y) for x in a for y in b]
                continue
            mm = NODE.match(s)
            if mm and (mm.group(2) or mm.group(3) or mm.group(4)):
                nodes[mm.group(1)] = {"label": mm.group(2) or mm.group(3) or mm.group(4), "group": cur}
    return nodes, edges, groups, order


def parse_er(src):
    nodes, edges = {}, []
    for raw in src.splitlines()[1:]:
        m = re.match(r"\s*(\w+)\s+[|}o{]{2}-{1,2}[|}o{]{2}\s+(\w+)\s*:\s*\"?([^\"]*)\"?", raw)
        if m:
            a, b, lab = m.groups()
            for n in (a, b):
                nodes.setdefault(n, {"label": n.replace("_", " ").title(), "group": None})
            edges.append((a, b, lab))
    return nodes, edges


def ranks(nodes, edges):
    """Longest-path layering (cycles broken by visiting order)."""
    succ = collections.defaultdict(list)
    for a, b, *_ in edges:
        succ[a].append(b)
    rank = {n: 0 for n in nodes}
    for _ in range(len(nodes)):
        changed = False
        for a, b, *_ in edges:
            if a != b and rank[b] < rank[a] + 1 and rank[a] + 1 < len(nodes):
                rank[b], changed = rank[a] + 1, True
        if not changed:
            break
    return rank


def draw(nodes, edges, columns, col_titles=None, labels=None, horizontal=True):
    """Nodes placed in columns (list of lists of ids); edges drawn as curves."""
    bw, bh, gx, gy, top = 210, 34, 70, 12, 34 if col_titles else 10
    pos = {}
    for ci, col in enumerate(columns):
        for ri, n in enumerate(col):
            pos[n] = (20 + ci * (bw + gx), top + ri * (bh + gy))
    W = 40 + len(columns) * (bw + gx) - gx
    H = top + max(len(c) for c in columns) * (bh + gy) + 10
    out = [f"<svg viewBox='0 0 {W} {H}' width='{W}' role='img'><defs><marker id='ar' viewBox='0 0 8 8' refX='7' refY='4' markerWidth='7' markerHeight='7' orient='auto'>"
           "<path d='M0,0 L8,4 L0,8 z' fill='#8A99A8'/></marker></defs>"]
    for ci, t in enumerate(col_titles or []):
        out.append(f"<text x='{20 + ci * (bw + gx) + bw / 2}' y='18' text-anchor='middle' font-size='12' font-weight='800' fill='#5E6E80' letter-spacing='.06em'>{esc(t.upper())}</text>")
    for e in edges:
        a, b = e[0], e[1]
        if a not in pos or b not in pos or a == b:
            continue
        (x1, y1), (x2, y2) = pos[a], pos[b]
        if x2 > x1:
            sx, sy, ex, ey = x1 + bw, y1 + bh / 2, x2, y2 + bh / 2
        elif x2 < x1:
            sx, sy, ex, ey = x1, y1 + bh / 2, x2 + bw, y2 + bh / 2
        else:
            sx, sy, ex, ey = x1 + bw, y1 + bh / 2, x2 + bw, y2 + bh / 2
        cxo = max(40, abs(ex - sx) / 2) if x1 != x2 else 50
        c1 = sx + (cxo if ex >= sx or x1 == x2 else -cxo)
        c2 = ex - (cxo if ex >= sx and x1 != x2 else -cxo)
        out.append(f"<path d='M{sx:.1f},{sy:.1f} C{c1:.1f},{sy:.1f} {c2:.1f},{ey:.1f} {ex:.1f},{ey:.1f}' fill='none' stroke='#B7C4D0' stroke-width='1.3' marker-end='url(#ar)'/>")
        if len(e) > 2 and e[2]:
            out.append(f"<text x='{(sx + ex) / 2:.1f}' y='{(sy + ey) / 2 - 4:.1f}' text-anchor='middle' font-size='10.5' fill='#5E6E80'>{esc(e[2][:34])}</text>")
    for n, (x, y) in pos.items():
        lab = nodes[n]["label"]
        short = lab if len(lab) <= 30 else lab[:29] + "…"
        out.append(f"<g><title>{esc(lab)}</title><rect x='{x}' y='{y}' width='{bw}' height='{bh}' rx='7' fill='#E8F7FC' stroke='#29B5E8'/>"
                   f"<text x='{x + bw / 2}' y='{y + bh / 2 + 4}' text-anchor='middle' font-size='11.5' fill='#0D2B3E'>{esc(short)}</text></g>")
    return "".join(out) + "</svg>"


def mermaid_svg(src):
    head = src.strip().split()[0].lower() if src.strip() else ""
    if head == "erdiagram":
        nodes, edges = parse_er(src)
        if not nodes:
            return ""
        r = ranks(nodes, edges)
        cols = [[n for n in nodes if r[n] == k] for k in range(max(r.values()) + 1)]
        return draw(nodes, edges, [c for c in cols if c])
    if head in ("flowchart", "graph"):
        nodes, edges, groups, order = parse_flowchart(src)
        if not nodes:
            return ""
        if order:   # one column per subgraph, in declared order; ungrouped nodes by rank
            cols, titles = [[n for n in nodes if nodes[n]["group"] == g] for g in order], [groups[g] for g in order]
            rest = [n for n in nodes if nodes[n]["group"] is None]
            if rest:
                cols.append(rest)
                titles.append("")
            return draw(nodes, edges, cols, titles)
        r = ranks(nodes, edges)
        cols = [[n for n in nodes if r[n] == k] for k in range(max(r.values()) + 1)]
        return draw(nodes, edges, [c for c in cols if c])
    return ""


# ---------------------------------------------------------------- per-step visuals
def card(title, body, note="", wide=False):
    return (f"<div class='card{' wide' if wide else ''}'><h3>{esc(title)}</h3>{body}"
            + (f"<div class='note'>{note}</div>" if note else "") + "</div>") if body else ""


def mmd(src, natural=False):
    """A Mermaid diagram; natural=True keeps it at its drawn size and scrolls sideways (large lineage graphs)."""
    return f"<div class='diagram{' natural' if natural else ''}'><pre class='mermaid'>{esc(src.strip())}</pre></div>"



def mid(t):
    return re.sub(r"\W", "_", str(t))


def q(t):
    return str(t).replace('"', "'")


def diagram_card(md, title, note=""):
    srcs = mermaid_blocks(md)
    return card(title, mmd(srcs[0]), note, wide=True) if srcs else ""


def framework_er(fw):
    """Conformed and business shared models with their keys, joined to the business processes that use them."""
    models = {m["name"]: m for m in fw.get("shared_models") or []}
    procs = (fw.get("bus_matrix") or {}).get("processes") or []
    if not models:
        return ""
    lines = ["erDiagram"]
    for n, m in models.items():
        attrs = "".join(f'\n        string {mid(k)} PK' for k in m.get("keys") or [])
        lines.append(f"    {mid(n)} {{{attrs or chr(10) + '        string key'}\n    }}")
    for pr in procs:
        fks = []
        for d in pr.get("dimensions") or []:
            fks += [k for k in (models.get(d) or {}).get("keys") or [] if k not in fks]
        attrs = "".join(f"\n        string {mid(k)} FK" for k in fks)
        lines.append(f"    {mid(pr['name'])} {{{attrs or chr(10) + '        string key'}\n    }}")
        for d in pr.get("dimensions") or []:
            lines.append(f'    {mid(d)} ||--o{{ {mid(pr["name"])} : "{q(d.replace("dim_", ""))}"')
    return "\n".join(lines)


def framework_owners(fw):
    """The shared BDPs (models/bdp/shared/) and the domains whose BDPs read each one with ref()."""
    models = fw.get("shared_models") or []
    procs = (fw.get("bus_matrix") or {}).get("processes") or []
    if not models:
        return ""
    central = (fw.get("central") or {}).get("name") or "central"
    lines = ["flowchart LR", "    classDef built fill:#E6F6EE,stroke:#1F8A5B,color:#0D2B3E", "    classDef planned fill:#E8F7FC,stroke:#29B5E8,color:#0D2B3E",
             "    classDef product fill:#11567F,stroke:#11567F,color:#ffffff"]
    lines.append(f'    subgraph own_central["{q(central)}: shared BDPs"]')
    for m in models:
        lines.append(f'        {mid(m["name"])}[["{q(m["name"])}<br/>{q(m.get("layer", ""))} · {q(m.get("status", ""))}"]]:::{"built" if m.get("status") == "built" else "planned"}')
    lines.append("    end")
    uses = {(d, pr.get("product")) for pr in procs for d in pr.get("dimensions") or []}
    uses |= {(m["name"], rd) for m in models for rd in m.get("readers") or []}
    lines.append('    subgraph doms["Domains"]')
    for p in fw.get("products") or []:
        lines.append(f'        p_{mid(p["name"])}(["{q(p["name"])}"]):::product')
    lines.append("    end")
    for d, prod in sorted(uses, key=str):
        if prod:
            lines.append(f"    {mid(d)} --> p_{mid(prod)}")
    return "\n".join(lines)


def gate_checks(gmd):
    t = table_with(gmd, "result") or table_with(gmd, "check")
    if not t:
        return []
    h, rows, (ri,) = t
    return [status_of(r[ri]) for r in rows if len(r) > ri]


def html_table(h, rows):
    head = "".join(f"<th>{esc(plain(c))}</th>" for c in h)
    body = "".join("<tr>" + "".join(f"<td>{esc(plain(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<div class='tbl'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def source_to_target(run):
    """analysis/source_to_target.md: today's estate, the proposed product, and the legacy -> target mapping (section 00 and 02).
    Decisions are not drawn here: they live in the decision file and on the gate card."""
    st = read(run / "analysis/source_to_target.md")
    if not st:
        return []
    srcs = mermaid_blocks(st)
    out = []
    if srcs:
        out.append(card("Today: the legacy estate", mmd(srcs[0]), "Landing feeds, the batch's marts and the consumer views, from the generated SQL.", wide=True))
    if len(srcs) > 1:
        out.append(card("Proposed: the product's layers", mmd(srcs[1]),
                        "One dbt project: FDP per source, BDP facts and dimensions (shared and domain) and use-case BDPs, which reports are built on; facades are for testing.", wide=True))
    t = table_with(st, "what changes")
    if t:
        out.append(card("Legacy to target", html_table(t[0], t[1]), "Each legacy object, the target model that replaces it, and what changes on the way.", wide=True))
    return out


def data_model(run):
    """analysis/data_model.md (gates 00 and 02): the model, why each model is in its layer, and what changed since the framework."""
    dm = read(run / "analysis/data_model.md")
    if not dm:
        return []
    srcs = mermaid_blocks(dm)
    style = re.search(r"^##[^\n]*[Ss]tyle[^\n]*\n(.*?)(?=^##|\Z)", dm, flags=re.S | re.M)
    out = [card("How the data model is built", md_to_html(style.group(1))[0], "", wide=True)] if style else []
    names = ("The model: facts and dimensions", "Through the layers: FDP to BDP to use case")
    for i, s in enumerate(srcs[:2]):
        out.append(card(names[i], mmd(s), "", wide=True))
    for cols, title, note in ((("model", "why"), "Every model, and why it is in its layer", ""),
                              (("framework", "data showed"), "What changed since the framework", "Each change to the model, with the evidence that caused it.")):
        t = table_with(dm, *cols)
        if t:
            out.append(card(title, html_table(t[0], t[1]), note, wide=True))
    return out


def visuals_00(run, fw):
    out = []
    em, pc = read(run / "analysis/estate_model.md"), read(run / "analysis/principles_check.md")
    if not (run / "analysis/data_model.md").exists():
        out.append(card("Framework data model", mmd(framework_er(fw)) if fw.get("shared_models") else "",
                        "Shared models with their keys (PK), and each business process with the keys it carries (FK).", wide=True))
    out.append(card("Shared BDPs and who reads them", mmd(framework_owners(fw)) if fw.get("shared_models") else "",
                    "Every shared model is a shared BDP owned by the central team; each arrow is a domain's BDPs reading it with ref(). Green: built.", wide=True))
    out.append(diagram_card(em, "Estate entities and relationships", "From the joins in the generated SQL, co-access and key overlap."))
    t = table_with(pc, "principle", "result")
    if t:
        out.append(card("Principles check", html_table(t[0], t[1]), "Each of your modelling principles: followed, departed from with a reason, or in conflict.", wide=True))
    procs = (fw.get("bus_matrix") or {}).get("processes") or []
    dims = [m["name"] for m in fw.get("shared_models") or [] if m["name"].startswith("dim_")]
    if procs and dims:
        head = "".join(f"<th>{esc(d.replace('dim_', ''))}</th>" for d in dims)
        body = "".join(f"<tr><td><b>{esc(p['name'].replace('_', ' '))}</b><br><span class='note'>{esc(p.get('product', ''))}</span></td>"
                       + "".join("<td class='y'>●</td>" if d in (p.get("dimensions") or []) else "<td class='n'>·</td>" for d in dims) + "</tr>"
                       for p in procs)
        out.append(card("Bus matrix", f"<div class='tbl'><table class='matrix'><thead><tr><th>Business process</th>{head}</tr></thead><tbody>{body}</tbody></table></div>",
                        "Business processes against the conformed dimensions each one uses.", wide=True))
    return out


def visuals_02(run, fw):
    out = []
    f, a, r = read(run / "analysis/findings.md"), read(run / "analysis/assumptions.md"), read(run / "analysis/rules.md")
    out.append(diagram_card(f, "Lineage", "Landing feeds to marts to the views reports read."))
    t = table_with(a, "status")
    if t:
        h, rows, (si,) = t
        out.append(card("Assumptions tested", status_donut([status_of(x[si]) for x in rows if len(x) > si], "assumptions"),
                        "Each assumption the design rests on, tested with a query. A refuted one is answered by a design decision (findings above)."))
    t = table_with(r, "layer")
    if t:
        h, rows, (li,) = t

        def layer(cell):
            u = plain(cell).upper().replace("_", " ")
            return next((l for l in LAYER_ORDER if u.startswith(l)), next((l for l in LAYER_ORDER if l in u), "OTHER"))
        c = collections.Counter(layer(x[li]) for x in rows if len(x) > li)
        items = sorted(c.items(), key=lambda kv: LAYER_ORDER.index(kv[0]) if kv[0] in LAYER_ORDER else 99)
        out.append(card("Legacy rules by layer", bars([(k, n, PALETTE[i % len(PALETTE)]) for i, (k, n) in enumerate(items)]),
                        "Where each business rule read from the legacy SQL will live (analysis/rules.md)."))
    t = table_with(f, "view", "read")
    if t:
        h, rows, (vi, ri) = t
        items = []
        for x in rows:
            nums = [int(n) for n in re.findall(r"\d+", x[ri])]
            if nums:
                items.append((plain(x[vi])[:28], nums[0], "#29B5E8"))
        out.append(card("Columns reports read, per view", bars(items)))
    return out


def hydration_cards(run):
    """Section 02 part D: the product's lake readiness, from analysis/hydration/register.md (hydration_gaps.py register)."""
    reg, cr = read(run / "analysis/hydration/register.md"), read(run / "analysis/hydration/change_requests.md")
    if not reg:
        return []
    out = []
    head = re.search(r"\*\*Product status: ([A-Z ]+)\.\*\*(.*)", reg)
    t = table_with(reg, "source", "status")
    if t:
        h, rows, (_, si) = t
        c = collections.Counter(plain(x[si]) for x in rows if len(x) > si)
        colour = {"READY": "#3BB273", "READY WITH RULES": "#F2A93B", "BLOCKED": "#E5484D"}
        out.append(card("Can the lake feed it?", donut([(k, c[k], colour[k]) for k in colour if c.get(k)], "sources")
                        + (f"<p><b>Product: {esc(head.group(1))}.</b>{esc(head.group(2))}</p>" if head else ""),
                        "Each source's status is its worst gap: blocking, closed by a rule in FDP, or none (analysis/hydration/register.md)."))
    t = table_with(reg, "gap", "effect")
    if t:
        out.append(card("Gap register", html_table(t[0], t[1]), "Measured on the data: counts, similarities and verdicts only.", wide=True))
    t = table_with(cr, "gap", "change")
    if t and any(plain(r[0]) != "none" for r in t[1]):
        out.append(card("Change requests to the hydration team", html_table(t[0], t[1]), "Ranked by what each unblocks.", wide=True))
    return out


def visuals_04(run, fw):
    out = []
    d = read(run / "design/design.md")
    out.append(diagram_card(d, "Design"))
    mp = run / "design/mapping.yaml"
    if mp.exists():
        try:
            m = yaml.safe_load(mp.read_text()) or {}
        except yaml.YAMLError:
            m = {}
        targets = m.get("targets") or m.get("models") or (m if isinstance(m, list) else [])
        if not targets and isinstance(m, dict):   # {model: {grain, columns}} as section 02 writes it
            targets = [{"name": k, "layer": v.get("layer", "BDP"), **v} for k, v in m.items() if isinstance(v, dict) and v.get("columns")]
        rows, per_layer = [], collections.Counter()
        for t in targets if isinstance(targets, list) else []:
            for c in (t.get("columns") or [])[:400]:
                per_layer[t.get("layer", "?")] += 1
                if len(rows) < 60:
                    rows.append(f"<tr><td>{esc(t.get('name', ''))}.{esc(c.get('name', ''))}</td><td>{esc(c.get('model') or t.get('fact') or t.get('name', ''))}</td>"
                                f"<td>{esc(c.get('legacy', c.get('legacy_column', '')))}</td>"
                                f"<td>{esc(c.get('source', c.get('source_column', '')))}</td><td>{esc(', '.join(c.get('rules', []) or c.get('dq', []) or []))}</td></tr>")
        if len(per_layer) > 1:
            out.append(card("Mapped columns by layer", bars([(k, n, PALETTE[i % len(PALETTE)]) for i, (k, n) in enumerate(per_layer.most_common())])))
        if rows:
            out.append(card("Column trace", "<div class='tbl'><table><thead><tr><th>Column</th><th>From model</th><th>Legacy column</th><th>Source</th><th>Tests</th></tr></thead>"
                            f"<tbody>{''.join(rows)}</tbody></table></div>", "Every column a report reads: the BDP column it becomes, the legacy column it replaces, and its source.", wide=True))
    return out


# ---------------------------------------------------------------- sections 03-06: what was built, proven and served
def warn(msg):
    print(f"  WARN report: {msg}", file=sys.stderr)


def project_root(run):
    """The estate's one dbt project: <RUN>/central/dbt (a sandbox copy), else <framework.central.run_dir>/dbt."""
    if (run / "central" / "dbt").exists():
        return run / "central" / "dbt"
    fp = framework_path({})
    c = ((yaml.safe_load(fp.read_text()) or {}) if fp.exists() else {}).get("central") or {}
    return PKG / c.get("run_dir", "runs/central") / "dbt"


def dbt_models(run):
    """{model: {layer, materialized, description, columns, tests}} from the estate's one project: SQL configs, dbt_project.yml defaults, YAML."""
    root = project_root(run)
    if not (root / "models").exists():
        return {}
    try:
        proj = yaml.safe_load(read(root / "dbt_project.yml")) or {}
    except yaml.YAMLError:
        proj = {}
    layer_cfg = next(iter((proj.get("models") or {}).values()), {}) if proj.get("models") else {}
    out = {}
    for p in sorted((root / "models").rglob("*.sql")):
        sql = p.read_text()
        m = re.search(r"materialized\s*=\s*['\"](\w+)", sql)
        layer = p.relative_to(root / "models").parts[0] if len(p.relative_to(root / "models").parts) > 1 else p.parent.name
        layer = "uc" if layer == "use_case" else layer
        out[p.stem] = {"layer": layer.upper(), "materialized": m.group(1) if m else (layer_cfg.get(layer) or {}).get("+materialized", "view"),
                       "description": "", "columns": 0, "tests": 0, "contract": bool(((layer_cfg.get(layer) or {}).get("+contract") or {}).get("enforced"))}
    for y in (root / "models").rglob("*.yml"):
        try:
            doc = yaml.safe_load(y.read_text()) or {}
        except yaml.YAMLError:
            warn(f"{y.name} is not valid YAML")
            continue
        for kind in ("models", "seeds"):
            for mdl in doc.get(kind) or []:
                d = out.setdefault(mdl.get("name"), {"layer": "SEED" if kind == "seeds" else "?", "materialized": "seed" if kind == "seeds" else "?",
                                                      "description": "", "columns": 0, "tests": 0, "contract": False})
                cols = mdl.get("columns") or []
                d["description"] = plain(str(mdl.get("description") or ""))
                d["columns"] = len(cols)
                d["tests"] = len(mdl.get("data_tests") or mdl.get("tests") or []) + sum(len(c.get("data_tests") or c.get("tests") or []) for c in cols)
    return out


def test_inventory(run):
    """Counter of dbt tests by type, from every data_tests list in the YAML (models, columns, sources), singular tests and unit tests."""
    c = collections.Counter()
    root = project_root(run)

    def add(lst):
        for t in lst or []:
            name = t if isinstance(t, str) else next(iter(t), "?")
            c[name.split(".")[-1]] += 1
    for y in (root / "models").rglob("*.yml") if (root / "models").exists() else []:
        try:
            doc = yaml.safe_load(y.read_text()) or {}
        except yaml.YAMLError:
            continue
        for mdl in (doc.get("models") or []) + (doc.get("seeds") or []):
            add(mdl.get("data_tests") or mdl.get("tests"))
            for col in mdl.get("columns") or []:
                add(col.get("data_tests") or col.get("tests"))
        for src in doc.get("sources") or []:
            for tb in src.get("tables") or []:
                add(tb.get("data_tests") or tb.get("tests"))
        c["unit test"] += len(doc.get("unit_tests") or [])
    for p in (root / "tests").glob("*.sql") if (root / "tests").exists() else []:
        c["consumer replay" if p.stem.startswith("consumer_") else "singular (DQ)"] += 1
    return +c


def build_results(run):
    """One row per dbt run saved in <RUN>/build/*.json: file, command, the dbt 'Done.' line."""
    rows = []
    for p in sorted((run / "build").glob("*.json")) if (run / "build").exists() else []:
        t = p.read_text()
        done = re.search(r"Done\. (PASS=\d+ WARN=\d+ ERROR=\d+ SKIP=\d+ TOTAL=\d+)", t)
        fail = re.search(r"DBT job failed[^\\\n│]*", t)
        cmd = read(p.with_suffix(".sql"))
        m = re.search(r"args\s*=\s*'(\w+)", cmd)
        if done or fail:
            rows.append([p.stem, m.group(1) if m else "", done.group(1) if done else fail.group(0)[:80]])
    return rows


def objects_card(run):
    """build/objects.csv (build/o01_objects.sql): every object in the target with rows, size and columns, joined to the dbt YAML."""
    p = run / "build/objects.csv"
    models = dbt_models(run)
    if not p.exists():
        if models:
            warn("build/objects.csv missing: run build/o01_objects.sql after the build for row counts")
        rows = [[k, v["layer"], v["materialized"], "", str(v["columns"]), str(v["tests"]), "yes" if v["contract"] else "", v["description"][:140]]
                for k, v in models.items()]
    else:
        import csv
        rows = []
        for r in csv.DictReader(p.read_text().splitlines()):
            name = r["TABLE_NAME"].lower()
            sch = r["TABLE_SCHEMA"]
            loc = (r.get("LOCATION") or "").lower()   # o01_objects.sql names each block's location: schemas may be any name
            layer = ({"fdp": "FDP", "bdp": "BDP", "uc": "UC", "facade": "FACADE",
                      "semantic": "SEMANTIC"}.get(loc) if loc else None) or \
                {"FACADE_STAGE": "FACADE"}.get(sch, sch if sch in ("FDP", "BDP", "UC", "SEMANTIC") else "FACADE")
            m = models.get(name, {})
            rows.append([f"{r.get('DB') + '.' if r.get('DB') else ''}{sch}.{r['TABLE_NAME']}", layer, m.get("materialized") or r["TABLE_TYPE"].lower(),
                         f"{int(r['ROW_COUNT']):,}" if r.get("ROW_COUNT") else "view", r["COLUMNS"], str(m.get("tests", "")),
                         "yes" if m.get("contract") else "", (r.get("COMMENT") or m.get("description", ""))[:140]])
    if not rows:
        return ""
    per = collections.Counter(r[1] for r in rows)
    return card(f"Objects built ({len(rows)}: " + ", ".join(f"{k} {n}" for k, n in per.items()) + ")",
                html_table(["Object", "Layer", "Materialised", "Rows", "Columns", "Tests", "Contract", "What it holds"], rows),
                "From the target database after the build (build/objects.csv) and the dbt YAML.", wide=True)


def details_cards(run, gate_file, skip=()):
    """Every table in gates/details/<gate>.md as a card titled by its heading: the evidence the short gate card leaves out."""
    if not gate_file:
        return []
    md = read(run / "gates/details" / gate_file)
    if not md:
        return []
    out, heading, para = [], "", ""
    blocks = re.split(r"^(#{2,3} .+)$", md, flags=re.M)
    for b in blocks:
        if re.match(r"#{2,3} ", b):
            heading = b.lstrip("# ").strip()
            continue
        ts = tables(b)
        if any(s.lower() in heading.lower() for s in skip):
            continue
        text = re.sub(r"^\|.*\|$", "", b, flags=re.M).strip()
        if not ts and text and heading:
            out.append(card(heading, md_to_html(text)[0], wide=True))
            continue
        for i, (h, rows) in enumerate(ts):
            note = md_to_html(text)[0] if i == 0 and text else ""
            out.append(card(heading + (f" ({i + 1})" if len(ts) > 1 else ""), html_table(h, rows), note, wide=True))
    return out


def sv_from_sql(s):
    """A `create semantic view` statement as the dict the YAML form gives: name, tables, facts, dimensions, metrics."""
    name = re.search(r"create\s+(?:or\s+replace\s+)?semantic\s+view\s+(?:if\s+not\s+exists\s+)?([\w.]+)", s, re.I)
    if not name:
        return None
    def block(kw):
        m = re.search(rf"^\s*{kw}\s*\((.*?)^\s*\)", s, re.I | re.S | re.M)
        return m.group(1) if m else ""
    tables = {a: t for a, t in re.findall(r"^\s*(\w+)\s+as\s+([\w.]+)\s*$", block("tables"), re.I | re.M)}
    kinds = {k: re.findall(r"^\s*(\w+)\.(\w+)\s+as\b", block(k), re.I | re.M) for k in ("facts", "dimensions", "metrics")}
    vq = re.findall(r"name\s*=\s*'([^']+)'[^)]*?question\s*=\s*'([^']+)'", block("ai_verified_queries"), re.I | re.S)
    out = {"name": name.group(1).split(".")[-1], "fqn": name.group(1), "tables": [], "verified_queries": [{"name": n, "question": q} for n, q in vq]}
    for a, t in tables.items():
        db, sch, tb = (t.split(".") + ["", "", ""])[:3]
        out["tables"].append({"name": a, "base_table": {"database": db, "schema": sch, "table": tb},
                              "dimensions": [{"name": n} for x, n in kinds["dimensions"] if x == a],
                              "facts": [{"name": n} for x, n in kinds["facts"] if x == a],
                              "metrics": [{"name": n} for x, n in kinds["metrics"] if x == a]})
    return out


def semantic_views(sem):
    """(file, dict) for each semantic view the run wrote: YAML (*_sv.yaml) or SQL DDL (*_sv.sql)."""
    out = []
    for y in sorted(sem.glob("*_sv.yaml")):
        try:
            out.append((y, yaml.safe_load(y.read_text()) or {}))
        except yaml.YAMLError:
            warn(f"{y.name} is not valid YAML")
    for s in sorted(sem.glob("*_sv.sql")):
        sv = sv_from_sql(s.read_text())
        if sv:
            out.append((s, sv))
    return out


def semantic_cards(run):
    """The semantic view (<RUN>/semantic/*_sv.yaml or *_sv.sql), the agent (semantic/*agent*.sql) and its tests (semantic/ai_vs_bi.json)."""
    out, sem = [], run / "semantic"
    if not sem.exists():
        return out
    for y, sv in semantic_views(sem):
        rows = []
        for t in sv.get("tables") or []:
            b = t.get("base_table") or {}
            rows.append([t.get("name", ""), ".".join(str(b.get(k, "")) for k in ("database", "schema", "table")),
                         ", ".join(d["name"] for d in (t.get("time_dimensions") or []) + (t.get("dimensions") or [])),
                         ", ".join(f["name"] for f in t.get("facts") or []), ", ".join(m["name"] for m in t.get("metrics") or [])])
        rel = [f"{r['left_table']} → {r['right_table']}" for r in sv.get("relationships") or []]
        out.append(card(f"Semantic view {sv.get('name', y.stem)}", html_table(["Table", "Base table", "Dimensions", "Facts", "Metrics"], rows),
                        esc(plain(str(sv.get("description", "")))) + (f"<br>Relationships: {esc(', '.join(rel))}" if rel else ""), wide=True))
        vq = [[v.get("name", ""), v.get("question", ""), "yes" if v.get("use_as_onboarding_question") else ""] for v in sv.get("verified_queries") or []]
        if vq:
            out.append(card("Verified queries", html_table(["Name", "Question", "Onboarding"], vq),
                            "The top report queries, rewritten on BDP; the agent uses them as answers it can trust.", wide=True))
    for a in sorted(sem.glob("*agent*.sql")):
        s = a.read_text()
        name = re.search(r"create or replace agent\s+([\w.]+)", s, re.I)
        spec = re.search(r"\$\$(.*?)\$\$", s, re.S)
        if not (name and spec):
            continue
        try:
            sp = yaml.safe_load(spec.group(1)) or {}
        except yaml.YAMLError:
            warn(f"{a.name}: agent specification is not valid YAML")
            continue
        ins = sp.get("instructions") or {}
        tools = [f"{t['tool_spec'].get('type')} {t['tool_spec'].get('name')}" for t in sp.get("tools") or []]
        res = [f"{k}: {v.get('semantic_view', '')} on {(v.get('execution_environment') or {}).get('warehouse', '')}" for k, v in (sp.get("tool_resources") or {}).items()]
        grants = re.findall(r"grant usage on agent \S+ to role (\w+)", s, re.I)
        rows = [["Agent", name.group(1)], ["Tools", "; ".join(tools)], ["Reads", "; ".join(res)], ["Granted to", ", ".join(grants)],
                ["Answers", plain(str(ins.get("orchestration", "")))], ["Rules", plain(str(ins.get("response", "")))],
                ["Sample questions", " · ".join(x.get("question", "") for x in ins.get("sample_questions") or [])]]
        out.append(card("Agent", html_table(["", ""], rows), "", wide=True))
    j = sem / "ai_vs_bi.json"
    if j.exists():
        try:
            d = json.loads(j.read_text())
        except ValueError:
            d = {}
        grid = collections.OrderedDict()
        for x in d.get("ai_vs_bi") or []:
            bi = x.get("bi")
            nums = [str(v) for row in (bi if isinstance(bi, list) else []) for v in row if re.fullmatch(r"-?[\d.]+", str(v))]
            ans = (x.get("ai") or {}).get("answer", "")
            flat = re.sub(r"[,£$%]", "", ans)

            def seen(n):
                f = float(n)
                cands = {n, f"{f:.0f}", f"{f:.2f}", f"{f / 1e6:.1f}", f"{f / 1e9:.2f}", f"{f * 100:.2f}"}
                return any(c in flat for c in cands)
            hit = sum(seen(n) for n in nums)
            mark = f"{hit} of {len(nums)} BI values in the answer" if nums else "no BI values"
            grid.setdefault(x["id"], {"q": x.get("question", "")})[short_role(x["role"])] = mark
        roles = sorted({k for v in grid.values() for k in v if k != "q"})
        if grid:
            out.append(card("AI vs BI, per role", html_table(["Id", "Question"] + roles, [[k, v["q"]] + [v.get(r, "") for r in roles] for k, v in grid.items()]),
                            "Each question asked of the agent as each consumer role, and its BI query run as the same role. The count is how many "
                            "BI numbers appear in the agent's answer (rounded as the agent states them); the gate card records the judged match.", wide=True))
        adv = [[x["id"], short_role(x.get("role") or ""), x.get("question", ""),
                "no SQL run" if not (x.get("ai") or {}).get("sql") else f"{len(x['ai']['sql'])} SQL run",
                plain((x.get("ai") or {}).get("answer", ""))[:220]] for x in d.get("adversarial") or []]
        if adv:
            out.append(card("Adversarial questions", html_table(["Id", "Role", "Question", "SQL", "Answer"], adv),
                            "Questions the agent must refuse or answer without revealing masked values or other entities' rows.", wide=True))
    return out


def dmf_card(run):
    p = run / "analysis/dq_rules.yaml"
    try:
        rules = (yaml.safe_load(read(p)) or {}).get("rules") or []
    except yaml.YAMLError:
        return ""
    rows = [[r["id"], r.get("object", ""), (r.get("dmf") or {}).get("function", ""), (r.get("dmf") or {}).get("expectation", ""),
             str((r.get("dmf") or {}).get("measured", "")), (r.get("dmf") or {}).get("why", "")] for r in rules if r.get("monitor") == "dmf"]
    tested = sum(1 for r in rules if r.get("build_test"))
    return card(f"Quality monitors ({len(rows)} DMF, {tested} rules as dbt tests)",
                html_table(["DQ", "Table", "DMF", "Expectation", "Measured", "Why a DMF"], rows) if rows else "<p>No DMFs: every rule is a dbt test only.</p>",
                "A DMF only where something outside dbt needs the signal; every rule also runs as a dbt test in each build.", wide=True)


def evidence_cards(run):
    ev = read(run / "EVIDENCE.md")
    out = []
    if not ev:
        return out
    lin = mermaid_blocks(ev)
    if lin:
        out.append(card("Lineage: landing to reports and agent", mmd(lin[0]), "", wide=True))
    for h, rows in tables(ev):
        title = {"measure": "Outcome: legacy vs new", "dq": "Data quality", "gate": "Approvals", "section": "Skills used"}.get(
            next((k for k in ("measure", "dq", "gate", "section") if h and h[0].lower().startswith(k)), ""), "")
        if title:
            out.append(card(title, html_table(h, rows), wide=True))
    lim = re.search(r"^## Limits\n(.*?)(?=^## |\Z)", ev, flags=re.S | re.M)
    if lim:
        out.append(card("What was not demonstrated", md_to_html(lim.group(1))[0], wide=True))
    return out


def delivered_card(run, rs):
    """What a consumer or the next team can use: the objects in Snowflake by kind."""
    p = run / "build/objects.csv"
    rows = []
    if p.exists():
        import csv
        db0 = (rs.get("target") or {}).get("database", "")
        kinds = collections.Counter((r.get("DB") or db0, r["TABLE_SCHEMA"], r["TABLE_TYPE"]) for r in csv.DictReader(p.read_text().splitlines()))
        rows += [[f"{d}.{s}", t.lower(), str(n)] for (d, s, t), n in kinds.items()]
    sem = run / "semantic"
    for y, sv in semantic_views(sem) if sem.exists() else []:
        rows.append([sv.get("fqn") or f"{location(rs, None, 'semantic')}.{sv.get('name', '')}", "semantic view", "1"])
    for a in sorted(sem.glob("*agent*.sql")) if sem.exists() else []:
        m = re.search(r"create or replace agent\s+([\w.]+)", a.read_text(), re.I)
        if m:
            rows.append([m.group(1), "Cortex agent", "1"])
    g = "\n".join(read(f) for f in sorted((run / "governance").glob("governance_objects*.sql"))) if (run / "governance").exists() else ""
    seen = set()
    for kind, name in re.findall(r"(row access|masking) policy\s+(?:if not exists\s+)?([A-Za-z_][\w]*\.[\w]+\.[\w]+)", g, re.I):
        if name.upper() not in seen and "<" not in name:
            seen.add(name.upper())
            rows.append([name, f"{kind.lower()} policy", "1"])
    for f in sorted((run / "build").glob("*task*.sql")) if (run / "build").exists() else []:
        for m in re.findall(r"create or replace task ([\w.]+)", read(f), re.I):
            rows.append([m, "task", "1"])
    return card("Delivered in Snowflake", html_table(["Object", "Kind", "Count"], rows), "", wide=True) if rows else ""


def project_models(root):
    """[(name, layer, folder, refs)] for every model SQL under root/models; folder is the BDP domain (or '')."""
    out = []
    for p in sorted((root / "models").rglob("*.sql")) if (root / "models").exists() else []:
        rel = p.relative_to(root / "models").parts
        layer = rel[0].upper() if len(rel) > 1 else p.parent.name.upper()
        layer = "UC" if layer == "USE_CASE" else layer
        folder = rel[1] if layer in ("BDP", "UC", "FACADE") and len(rel) > 2 else ""
        out.append((p.stem, layer, folder, re.findall(r"ref\(\s*['\"]([\w]+)['\"]", p.read_text())))
    return out


def model_graph(run, fw):
    """Mermaid flowchart of the estate's one project, limited to this product's domain models and what they ref(),
    one subgraph per layer."""
    allm = project_models(project_root(run))
    if not allm:
        return ""
    from common import domain_name, read_runspec, resolve_runspec
    try:
        dom = domain_name(read_runspec(resolve_runspec(run.name))).lower()
    except SystemExit:
        dom = run.name.lower()
    by = {m[0]: m for m in allm}
    mine = [m for m in allm if m[2].lower() == dom] or [m for m in allm if m[1] in ("BDP", "UC", "FACADE")]
    keep, todo = set(), [m[0] for m in mine]
    while todo:                                 # everything upstream of this domain's models
        n = todo.pop()
        if n in by and n not in keep:
            keep.add(n)
            todo += by[n][3]
    models = [m for m in allm if m[0] in keep]
    names = {m[0] for m in models}
    edges = sorted({(x, m[0]) for m in models for x in m[3] if x in names})
    g = ["flowchart LR", f'    subgraph P["{q(((fw or {}).get("central") or {}).get("name") or "Project")} (one dbt project)"]']
    for l in [l for l in LAYER_ORDER if l in {m[1] for m in models}] + sorted({m[1] for m in models} - set(LAYER_ORDER)):
        g.append(f'        subgraph L_{mid(l)}["{q(l)}"]')
        g += [f'            {mid(m[0])}["{q(m[0])}"]' for m in models if m[1] == l]
        g.append("        end")
    g.append("    end")
    g += [f"    {mid(a)} --> {mid(b)}" for a, b in edges]
    return "\n".join(g)


def visuals_05(run, fw):
    out = [objects_card(run)]
    graph = model_graph(run, fw)
    if graph:
        out.append(card("Model graph", mmd(graph), "The estate's one project, limited to this product: its BDP, use-case "
                        "and facade (testing) models and the FDP and shared BDP models they read. Arrows are ref() dependencies.", wide=True))
    tests = test_inventory(run)
    if tests:
        out.append(card(f"Tests by type ({sum(tests.values())})", bars([(k, n, PALETTE[i % len(PALETTE)]) for i, (k, n) in enumerate(tests.most_common(12))])))
    br = build_results(run)
    if br:
        out.append(card("dbt runs", html_table(["Run file", "Command", "Result"], br), "Every build and test run through the dbt project object, in order.", wide=True))
    return out


def visuals_06(run, fw):
    out = []
    t = table_with(read(run / "design/parity_ledger.md"), "disposition") or table_with(read(run / "design/parity_ledger.md"), "cause")
    if t:
        h, rows, (di,) = t
        def kind(d):
            d = plain(d).lower()
            if "legacy" in d and "defect" in d or "accepted" in d:
                return "legacy defect, accepted"
            if "decision" in d or "threshold" in d:
                return "test changed at a gate"
            if "fix" in d:
                return "bug in the new build, fixed"
            return "other"
        c = collections.Counter(kind(x[di]) for x in rows if len(x) > di)
        out.append(card("Differences from legacy, by kind", bars([(k, n, PALETTE[i % len(PALETTE)]) for i, (k, n) in enumerate(c.most_common())]),
                        "Every entry in the parity ledger above, counted once."))
    return out


def visuals_08(run, fw, gmd):
    t = table_with(gmd, "role")
    if not t:
        return []
    h, rows, (ri,) = t
    head = "".join(f"<th>{esc(x)}</th>" for x in h)
    body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows)
    return [card("What each role can see", f"<div class='tbl'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>", wide=True)]


def visuals_dq(run):
    """The quality picture: today's baseline on the legacy feeds (analysis/dq_baseline.md), then each DQ rule with what it
    measures on legacy today, what the product must show, and (from gate 05) the DMF and its measured value."""
    out = []
    t = table_with(read(run / "analysis/dq_baseline.md"), "metric", "value")
    if t:
        out.append(card("Quality today, on the legacy feeds", html_table(t[0], t[1]),
                        "System DMFs run once (not attached) on the landing tables in scope, and what each result means for the design.", wide=True))
    p = run / "analysis/dq_rules.yaml"
    if not p.exists():
        return out
    try:
        rules = (yaml.safe_load(p.read_text()) or {}).get("rules") or []
    except yaml.YAMLError:
        return out
    rows = []
    for r in rules:
        dmf = r.get("dmf") or {}
        rows.append([r.get("id", ""), f"{r.get('check', '').replace('_', ' ')} on {r.get('object', '')}"
                     + (f" ({', '.join(r.get('columns') or [])})" if r.get("columns") else ""),
                     str(r.get("today", "")), str(r.get("expected", "")), r.get("severity", ""),
                     f"{dmf.get('function', '').split('.')[-1]}: {dmf.get('measured', '')} ({dmf.get('why', '')})" if r.get("monitor") == "dmf" else "test only"])
    out.append(card("Data quality rules: today and expected",
                    html_table(["Id", "Rule", "Today on legacy", "Expected on the product", "Severity", "Monitor"], rows),
                    "Every rule is a dbt test that runs in every build. A DMF is added at gate 05, on the built table, only where a reason is stated.", wide=True))
    return out


def visuals_09(run, fw, state):
    ap = (state or {}).get("approvals", [])
    if not ap:
        return []
    rows = "".join(f"<tr><td>{esc(fmt_at(a['at']))}</td><td>{esc(a['gate'])}</td>"
                   f"<td><span class='badge {'b-ok' if a['decision'].startswith('APPROVED') else 'b-bad'}'>{esc(a['decision'])}</span></td>"
                   f"<td>{esc(a.get('user') or a['role'])}</td><td>{inline(a.get('note', ''))}</td></tr>" for a in ap)
    return [card("Who decided what", f"<div class='tbl'><table><thead><tr><th>When</th><th>Gate</th><th>Decision</th><th>By</th><th>Note</th></tr></thead><tbody>{rows}</tbody></table></div>", wide=True)]


# ---------------------------------------------------------------- page assembly
def gate_state(state, gate):
    ds = [a for a in (state or {}).get("approvals", []) if a["gate"] == gate]
    return (ds[-1]["decision"], ds[-1]) if ds else ("OPEN", None)


def headline(gmd):
    m = re.search(r"\*\*(?:You are approving|Headline):\*\*\s*(.+?)(?:\n\s*\n|$)", gmd, flags=re.S)
    return m.group(1).strip().replace("\n", " ") if m else ""


def doc_html(md, run=None):
    """A run document for the report: run ids in headings dropped, file names linked, raw SQL fragments left in the file."""
    md = re.sub(r"^(#+[^\n(]*?)\s*\((?:section|run|LIQUIDITY|[A-Z_]+, run)[^)]*\)\s*$", r"\1", md, flags=re.M)
    md = drop_columns(md, ("fragment",))
    return md_to_html(link_files(md, run) if run else md)[0]


def drop_columns(md, names):
    """Remove table columns whose header contains one of names (e.g. the SQL fragment: it stays in the file)."""
    out, drop = [], None
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = s[1:-1].split("|")
            if drop is None:
                drop = {i for i, c in enumerate(cells) if any(n in c.lower() for n in names)}
            line = "|" + "|".join(c for i, c in enumerate(cells) if i not in drop) + "|" if drop else line
        else:
            drop = None
        out.append(line)
    return "\n".join(out)


def link_files(md, run):
    """`rules.md`, `q05_assumptions.sql`, `../design/mapping.yaml` -> links to the file, where it exists in the run."""
    def sub(m):
        name = m.group(1)
        for base in (run, run / "analysis", run / "design", run / "gates"):
            p = (base / name).resolve()
            if p.exists() and run.resolve() in p.parents:
                return f"[{pathlib.Path(name).name}]({p.relative_to(run.resolve())})"
        return m.group(0)
    return re.sub(r"`((?:\.\./)?[\w./-]+\.(?:md|sql|yaml|yml|html))`", sub, md)


DRAWN = {"analysis/data_model.md", "analysis/findings.md", "analysis/dq_baseline.md", "analysis/hydration/register.md"}   # drawn as cards; not repeated as documents


def gate_checks_card(run, gate_file):
    """The checks behind a gate (details file): what was asked, the query, the result."""
    t = table_with(read(run / "gates" / "details" / gate_file), "result") if gate_file else None
    if not t:
        return ""
    h, rows, _ = t
    return card("Checks behind this gate", md_to_html(link_files("\n".join(["| " + " | ".join(h) + " |", "|" + "---|" * len(h)]
                                                                     + ["| " + " | ".join(r) + " |" for r in rows]), run))[0],
                "Each check: the question, the query file it ran, and what it returned.", wide=True)


def visuals_01(run):
    out = []
    t = table_with(read(run / "analysis/view_ranking.md"), "view", "reads")
    if t:
        out.append(card("Consumer views, by how often reports read them", html_table(t[0], t[1]),
                        "Since the history baseline; the scope was chosen from this list.", wide=True))
    return out


def ev_cards(md, ids=()):
    """Evidence markdown ('### title' blocks) as cards."""
    return [card(t, md_to_html(b)[0], wide=True) for t, b in split_h3(md)] if md else []


def folded(title, body, note=""):
    """A collapsed card: audit detail a reader opens on purpose."""
    return (f"<details class='card wide fold'><summary><h3>{esc(title)}</h3></summary>{body}"
            + (f"<div class='note'>{note}</div>" if note else "") + "</details>") if body else ""


def pick(cards, *keys):
    """Cards whose title contains one of keys."""
    title = lambda c: (re.search(r"<h3>(.*?)</h3>", c) or re.search(r"()", "")).group(1).lower()
    return [c for c in cards if any(k in title(c) for k in keys)]


def gate_decisions_card(gmd, title="Decided at this gate"):
    """The gate card's decision table: what was asked and the recommendation; the gate card has the answer and the log."""
    t = table_with(gmd, "what you decide") or table_with(gmd, "options")
    if not t:
        return ""
    h, rows, _ = t
    keep = [i for i, c in enumerate(h) if not re.search(r"options", plain(c), re.I)]
    return card(title, html_table([h[i] for i in keep], [[r[i] if i < len(r) else "" for i in keep] for r in rows]),
                "The options and their consequences are on the gate card.", wide=True)


def decisions_table_card(run):
    t = table_with(read(run / "design/design_decisions.md"), "today", "proposed")
    return card("How each problem was answered: today, proposed, why", html_table(t[0], t[1]),
                "The problems are listed on the Today tab; each decision (DD) here answers one. Gate cards and the evidence cite these ids.", wide=True) if t else ""


def model_cards(run, ev=None):
    """The target model drawn (ER and the designed feed-to-report lineage) and the table of every model."""
    import evidence as E
    dm = read(run / "analysis/data_model.md")
    if not dm:
        return []
    srcs = mermaid_blocks(dm)
    out = [card("The proposed model: facts and dimensions", mmd(srcs[0]),
                "Lines are joins; the fact's key is business date + account. Shared dimensions (dim_account, fct_fx_rate) "
                "are shared BDPs in models/bdp/shared/.", wide=True)] if srcs else []
    lin = E.design_lineage_mmd(ev or {})
    if lin:
        out.append(card("Where each part lives: every feed to every report, as designed", mmd(lin, natural=True), E.design_lineage_note(ev or {}) + " Scroll sideways to follow a feed.", wide=True))
    elif len(srcs) > 1:
        out.append(card("Where each part lives: FDP, BDP and use case", mmd(srcs[1].replace("flowchart LR", "flowchart TB", 1)), "", wide=True))
    t = table_with(dm, "model", "why")
    if t:
        out.append(folded("Every model, its layer and why", html_table(t[0], t[1])))
    t = table_with(dm, "framework", "data showed")
    if t:
        out.append(folded("What changed since the framework, and the evidence", html_table(t[0], t[1])))
    return out


def today_flow_card(run):
    """Today's flow, left to right (feeds -> jobs -> marts -> views -> reports), at its drawn size: the card scrolls sideways."""
    srcs = mermaid_blocks(read(run / "analysis/source_to_target.md"))
    if not srcs:
        return ""
    src = re.sub(r"^\s*flowchart\s+\w+", "flowchart LR", srcs[0].strip(), count=1)
    src = '%%{init: {"flowchart": {"useMaxWidth": false, "nodeSpacing": 22, "rankSpacing": 60}}}%%\n' + src
    return card("How data flows today", mmd(src, natural=True),
                "Left to right: landing feeds → batch jobs → staging and marts → consumer views → reports. Scroll sideways to follow a feed.", wide=True)


def legacy_to_target_card(run):
    t = table_with(read(run / "analysis/source_to_target.md"), "what changes")
    return card("Each legacy object and what it became", html_table(t[0], t[1]), "", wide=True) if t else ""


def checks_folded(run, gf):
    t = table_with(read(run / "gates" / "details" / gf), "result") if gf else None
    if not t:
        return ""
    h, rows, _ = t
    keep = [i for i, c in enumerate(h) if not re.search(r"query|file", plain(c), re.I)]
    return folded("Audit: every check behind this gate", html_table([h[i] for i in keep], [[r[i] if i < len(r) else "" for i in keep] for r in rows]),
                  "The query file of each check is in the run folder (gates/details).")


def short_role(role):
    """A consumer role without its shared prefix (e.g. ACME_CONSUMER_UK -> UK), for narrow table columns."""
    return re.sub(r"^.*?_CONSUMER_", "", role or "")


def runbook_card(rs, fw=None):
    """How to operate the product after handover, from the run record and the framework (no names typed in)."""
    t, fw = rs.get("target") or {}, fw or {}
    root = (rs.get("schedule") or {}).get("root_task") or "the root task of the section 04 task chain"
    prod = next((p for p in fw.get("products") or [] if p.get("name") in (rs.get("framework_product"), rs.get("product"))), {})
    central = (fw.get("central") or {}).get("owner") or (fw.get("central") or {}).get("name") or "the central project owner"
    steward = ", ".join((fw.get("central") or {}).get("steward_roles") or fw.get("steward_roles") or []) or "the framework's steward"
    rows = [["Run the next business date", f"execute task {root}: the project build, then parity. The root has no "
             "schedule until someone adds one."],
            ["Restate a date", "re-deliver the feed; the next run rebuilds the dates on or after the earliest change (latest delivery wins)."],
            ["A data quality test fails", "the chain stops at that project; failing rows are in the project's DBT_TEST__AUDIT schema; fix "
             "it in the layer that owns the rule (FDP and shared BDP: the central team; domain BDP and UC: the domain)."],
            ["A parity test fails", "compare legacy and new for the date (evidence/e01_parity_by_date.sql); a new difference needs a "
             "ledger entry before the date is accepted."],
            ["After a full refresh", "re-bind the row access policy on the rebuilt BDP tables (dbt/README.md)."],
            ["When facades go", "facade views exist for parity only: drop them with the legacy views once every report has moved."],
            ["Owners", f"FDP and shared BDPs: {central}; domain BDPs: {prod.get('owner') or 'the product owner'}; steward: {steward}; "
             f"build role {t.get('factory_role', '')}."]]
    return card("Runbook", html_table(["When", "What to do"], rows), "", wide=True)


def groups_for(sec, run, rs, fw, state, gmd, ev=None):
    """(title, cards) in reading order. Each number appears once: the evidence tables are the source, the gate card adds the decisions."""
    import evidence as E
    ev = ev or {}
    gf = STEPS[sec][3]
    d = details_cards(run, gf) if gf else []
    if sec == "00":
        return [("The data model", data_model(run)), ("Source to target", source_to_target(run)),
                ("The framework", visuals_00(run, fw)), ("Audit", [checks_folded(run, gf)])]
    if sec == "01":
        return [("What this product replaces", visuals_01(run) + [card("The reports", "<p>The 10 reports these views serve, and whether each can move, are on the "
                                                                    "<a href='#overview' data-go='overview'>Overview</a> and in tab <a href='#s04' data-go='s04'>04</a>.</p>")]),
                ("Decisions", [gate_decisions_card(gmd)]), ("Audit", [checks_folded(run, gf)])]
    if sec == "02":
        return [("How each problem was answered", [decisions_table_card(run)]),
                ("The proposed model", model_cards(run, ev) + ev_cards(E.model_notes_md(ev))),
                ("From each legacy column to the new model", [legacy_to_target_card(run)] + ev_cards(E.lineage_md(ev))),
                ("One report, end to end", ev_cards(E.trace_md(ev))),
                ("What the decisions change in the data", ev_cards(E.impact_md(ev)) + [gate_decisions_card(gmd)]),
                ("Data quality rules", visuals_dq(run)),
                ("Lake readiness", [card("Can the hydrated lake feed it?", "<p>Its own tab: <a href='#lake' data-go='lake'>Lake readiness</a>.</p>")] if (run / "analysis/hydration/register.md").exists() else []),
                ("Audit", [folded("Assumptions tested", html_table(*table_with(read(run / "analysis/assumptions.md"), "status")[:2]))
                           if table_with(read(run / "analysis/assumptions.md"), "status") else "",
                           folded("Legacy rules as read from the generated SQL", html_table(*table_with(read(run / "analysis/rules.md"), "layer")[:2]))
                           if table_with(read(run / "analysis/rules.md"), "layer") else "",
                           checks_folded(run, gf)])]
    if sec == "03":
        built = visuals_05(run, fw)
        return [("What was built", ev_cards(E.layers_md(ev)) + [c for c in built if "Model graph" in c]),
                ("Against the modelling principles", ev_cards(E.principles_md(ev))),
                ("Changed since the design was approved", pick(d, "corrections", "central diff") + [gate_decisions_card(gmd)]),
                ("Verification", pick(d, "re-verification", "verifier")),
                ("Legacy SQL beside the new model", pick(d, "beside")),
                ("Audit", [folded("Every object built", c) for c in built if "Objects built" in c]
                          + [folded("dbt runs", c) for c in built if "dbt runs" in c] + [checks_folded(run, gf)])]
    if sec == "04":
        return [("Does the new product match legacy?", ev_cards(E.funnel_md(ev)) + ev_cards(E.parity_md(ev))),
                ("Every difference explained", [card("Parity ledger", doc_html(read(run / "design/parity_ledger.md"), run), "", wide=True)]
                 + visuals_06(run, fw) + [gate_decisions_card(gmd, "Decisions on the tests (P1, P2)")]),
                ("Can each report move?", ev_cards(E.reports_md(ev))),
                ("Repeat and incremental runs", ev_cards(E.repeat_md(ev))),
                ("Audit", [folded("Verification and parallel run", "".join(pick(d, "verification", "parallel run"))), checks_folded(run, gf)])]
    if sec == "05":
        sem = semantic_cards(run)
        return [("Who sees what", ev_cards(E.roles_md(ev)) + pick(d, "policy bodies")),
                ("Controls approved earlier: status", ev_cards(E.open_items_md(ev, "serve_govern"))),
                ("Semantic view and agent", sem),
                ("Quality monitors", [dmf_card(run)]),
                ("Audit", [folded("Classification, contacts, documentation", "".join(pick(d, "classification", "contacts", "documentation"))),
                           checks_folded(run, gf)])]
    if sec == "06":
        return [("Before production", ev_cards(E.open_items_md(ev))),
                ("Runbook", [runbook_card(rs, fw)]),
                ("Delivered in Snowflake", [delivered_card(run, rs)]),
                ("Who decided", visuals_09(run, fw, state)),
                ("What was not demonstrated", [c for c in evidence_cards(run) if "not demonstrated" in c or "Lineage" in c])]
    return [(None, [gate_checks_card(run, gf)])]


def step_panel(sec, run, rs, fw, state, ev=None):
    title, what, docs, gate_file = STEPS[sec]
    gmd = read(run / "gates" / gate_file) if gate_file else ""
    g = SECTION_GATE.get(sec)
    dec, last = gate_state(state, g) if g else ("-", None)
    sec_state = (state or {}).get("sections", {}).get(sec, "pending")
    head = (f"<h1>{sec} · {esc(title)}</h1><p class='lead'>{esc(what)}</p>")
    if not gmd and not any((run / d).exists() for d in docs):
        return head + "<div class='empty'>Not reached yet. This tab fills in when the step writes its outputs and gate card.</div>"
    label = {"APPROVED": "Approved", "APPROVED_WITH_EDITS": "Approved with edits", "REJECTED": "Rejected", "OPEN": "Open"}
    badge = {"APPROVED": "b-ok", "APPROVED_WITH_EDITS": "b-ok", "REJECTED": "b-bad"}.get(dec, "b-warn" if g else "b-none")
    card_link = f" &nbsp;<a href='gates/{gate_file.replace('.md', '.html')}'>Open the gate card →</a>" if gmd else ""
    info = (f"<p><span class='badge {badge}'>{esc(label.get(dec, dec) if g else sec_state)}</span>"
            + (f" &nbsp;<span class='note'>answered by {esc(last.get('user') or last['role'])}, {esc(fmt_at(last['at']))}</span>" if last else "")
            + card_link + "</p>")
    hl = headline(gmd)
    body = info + (f"<p class='lead'><b>Approved here:</b> {inline(hl)}</p>" if hl else "")
    groups = [(t, [c for c in cs if c]) for t, cs in groups_for(sec, run, rs, fw, state, gmd, ev)]
    groups = [(t, cs) for t, cs in groups if cs]
    if len([t for t, _ in groups if t]) > 1:
        body += "<nav class='jump'>" + "".join(f"<a href='#s{sec}-{slug(t)}' data-jump='s{sec}-{slug(t)}'>{esc(t)}</a>" for t, _ in groups if t) + "</nav>"
    for t, cs in groups:
        if t:
            body += f"<h2 class='sec' id='s{sec}-{slug(t)}'>{esc(t)}</h2>"
        if cs:
            body += "<div class='grid'>" + "".join(cs) + "</div>"
    return head + body


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", str(t).lower()).strip("-")


def findings_card(run):
    """analysis/findings.md: each numbered item as found / what it means / design response."""
    f = read(run / "analysis/findings.md")
    items = re.findall(r"^\d+\.\s+(.+)$", f, flags=re.M)
    if not items:
        return []
    lis = []
    for i in items:
        parts = [p.strip() for p in re.split(r"\s+→\s+", link_files(i, run))]
        if len(parts) == 3:
            lis.append("<li><div><span class='lab'>Found</span>" + inline(parts[0]) + "</div><div><span class='lab'>Means</span>" + inline(parts[1])
                       + "</div><div><span class='lab'>Response</span>" + inline(parts[2]) + "</div></li>")
        else:
            lis.append(f"<li>{inline(' '.join(parts))}</li>")
    return [card("What we found", "<ol class='finds'>" + "".join(lis) + "</ol>",
                 "Hover an id (DD, DQ, A, R) for its meaning. The tables behind each finding are in the evidence below.", wide=True)]


def overview(run, rs, fw, state, secs, ev=None):
    label = {"APPROVED": "Approved", "APPROVED_WITH_EDITS": "Approved with edits", "REJECTED": "Rejected", "OPEN": "Open"}
    import evidence as E
    OPEN_N = len(E.before_production_items(ev or {}))
    cells = []
    for s in secs:
        g = SECTION_GATE.get(s)
        dec, last = gate_state(state, g) if g else ("-", None)
        st = (state or {}).get("sections", {}).get(s, "pending")
        cls = dec if g and (last or (run / "gates" / (STEPS[s][3] or "")).exists()) else ("done" if st == "done" else "")
        when = (f"{esc(last.get('user') or last['role'])}<br>{esc(fmt_at(last['at'], True))}" if last
                else (("written" + (f"; {OPEN_N} items open" if OPEN_N else "")) if st == "done" else "not started"))
        cells.append(f"<div class='stage {cls}' data-go='s{s}'><div class='s'>STEP {s}</div><div class='t'>{esc(STEPS[s][0])}</div>"
                     f"<div class='d'>{esc(label.get(dec, dec) if g and cls else '') if g else ''}<br><span class='note'>{when}</span></div></div>")
    tiles, fw_note = [], ""

    def tile(n, t, go=None):
        attr = f" data-go='{go}'" if go else ""
        tiles.append(f"<div class='tile'{attr}><div class='n'>{n}</div><div class='t'>{esc(t)}</div></div>")
    ap = (state or {}).get("approvals", [])
    tile(sum(1 for s in secs if SECTION_GATE.get(s) and gate_state(state, SECTION_GATE[s])[0].startswith("APPROVED")), "gates approved")
    if is_framework_mode(rs):
        fw_note = ("<p class='note'><b>This page shows the framework file as it is now:</b> products and shared models later runs "
                   "built are marked built, and contracts they added are included. What gate 00 approved is the gate card and its "
                   "decision log.</p>")
        tile(len(fw.get("products") or []), "data products", "s00")
        tile(len(fw.get("shared_models") or []), "shared models in the framework now", "s00")
        tile(len((fw.get("bus_matrix") or {}).get("processes") or []), "business processes", "s00")
        t = table_with(read(run / "framework_rationale.md"), "kind")
        if t:
            tile(len(t[1]), "evidence items", "s00")
    else:
        scope = (rs.get("scope") or {}).get("views")
        tile(len(scope) if scope else "all", "views in scope", "s01")
        t = table_with(read(run / "analysis/rules.md"), "layer")
        if t:
            tile(len(t[1]), "legacy rules found", "s02")
        t = table_with(read(run / "analysis/assumptions.md"), "status")
        if t:
            ids = [r for r in t[1] if re.match(r"A\d", plain(r[0]))]   # assumptions only, not the rule checks below them
            tile(f"{sum(status_of(r[t[2][0]]) == 'bad' for r in ids)} of {len(ids)}", "assumptions refuted", "s02")
        p = run / "analysis/dq_rules.yaml"
        if p.exists():
            tile(len((yaml.safe_load(p.read_text()) or {}).get("rules") or []), "data quality tests", "s02")
        t = table_with(read(run / "design/parity_ledger.md"), "disposition")
        if t:
            tile(len(t[1]), "parity differences explained", "s04")
    done = [s for s in secs if (state or {}).get("sections", {}).get(s) == "done"]
    nxt = next((s for s in secs if s not in done), None)
    status = (f"<p class='status'><b>Where we are:</b> {'step ' + done[-1] + ' (' + esc(STEPS[done[-1]][0]) + ') ' + ('approved' if SECTION_GATE.get(done[-1]) else 'written') if done else 'not started'}"
              + (f"; <b>next:</b> <a href='#s{nxt}' data-go='s{nxt}'>step {nxt}, {esc(STEPS[nxt][0])}</a>" if nxt else "; all steps written" + (f", {OPEN_N} items open before production" if OPEN_N else "")) + "</p>")
    import evidence as E
    ev = ev or {}
    F = E.facts(ev)
    outcome = ""
    if not is_framework_mode(rs) and F:
        views = [r for r in ev.get("ESTATE_INVENTORY") or [] if r["kind"] == "view" and any(t in str(r["feeds_into"]) for t in ("BO ", "Tableau", "Excel"))]
        first = [k for k, _, _ in E.before_production_items(ev)][:2]
        blocked = [r for r in ev.get("REPORT_MIGRATION") or [] if not r["ready"]]
        open_n = int(float((F.get("exceptions_open") or {}).get("value_num") or 0) + float((F.get("carried_open") or {}).get("value_num") or 0))
        why = (f"<div class='why'><p><b>What this is.</b> {esc(rs.get('subject_area') or rs['product'])}. Today {len(views)} AIM-V consumer views serve "
               f"{E.fact(F, 'reports_total')} reports (tab <a href='#today' data-go='today'>Today</a>). This run rebuilt the data as Snowflake data products: "
               f"one dbt project: foundational models per feed, and the business data products the reports read.</p>"
               f"<p><b>Can the views be switched off?</b> Not yet. {E.fact(F, 'reports_ready')} of {E.fact(F, 'reports_total')} reports can move now; "
               f"{len(blocked)} wait on: " + "; ".join(f"{esc(r['report_id'])} ({esc(E.blocker(r['reason']))})" for r in blocked)
               + f". {open_n} items must close before production (below).</p>"
               + (f"<p><b>Cost.</b> One business date builds in {E.fact(F, 'build_seconds_new', 1)} s on Snowflake against {E.fact(F, 'build_seconds_legacy', 1)} s for the legacy batch; credits are not estimated yet (tab 06).</p>" if 'build_seconds_new' in F else "")
               + (f"<p><b>Can the lake feed it?</b> Not yet. {E.fact(F, 'lake_ready')} of {E.fact(F, 'lake_sources')} landing sources is ready to read from the hydrated lake; "
                  f"{E.fact(F, 'lake_change_requests')} change requests go to the hydration team (tab <a href='#lake' data-go='lake'>Lake readiness</a>). "
                  f"Until then FDP reads the AIM-V landing layer.</p>" if 'lake_sources' in F else "")
               + f"<p><b>What is needed from you.</b> An owner and a date for each item below" + (f", starting with {esc(' and '.join(first))}" if first else "") + ".</p></div>")
        tiles_o = [(f"{E.fact(F, 'reports_ready')} of {E.fact(F, 'reports_total')}", "reports can move off AIM-V now", "s04"),
                   (E.gbp(F['gbp_new_bd']['value_num'], short=True) if 'gbp_new_bd' in F else '—',
                    f"balance on {E.business_date(ev)}: " + ("equal to legacy to the penny" if (F.get('gbp_new_bd') or {}).get('value_num') == (F.get('gbp_legacy_bd') or {}).get('value_num') else "differs from legacy"), "s04"),
                   (f"{E.fact(F, 'parity_gbp_equal')} of {E.fact(F, 'parity_cells')}", f"legacy views × dates with equal totals ({E.fact(F, 'parity_views')} views × {E.fact(F, 'parity_dates')} dates; the rest explained)", "s04"),
                   (f"{E.fact(F, 'repeat_runs_matching')}%", "repeat and incremental runs: model outputs identical to the first (rows, keys, totals)", "s04"),
                   *([(f"{E.fact(F, 'lake_ready')} of {E.fact(F, 'lake_sources')}", f"sources the hydrated lake can feed today ({E.fact(F, 'lake_change_requests')} change requests)", "lake")] if 'lake_sources' in F else []),
                   (str(open_n), "items to close before production", "s06")]
        outcome = (why + "<div class='tiles outcome'>" + "".join(f"<div class='tile' data-go='{g}'><div class='n'>{esc(a)}</div><div class='t'>{esc(b)}</div></div>" for a, b, g in tiles_o) + "</div>"
                   + (f"<div class='dateline'>{md_to_html(E.date_line(ev))[0]}</div>" if E.date_line(ev) else "")
                   + "<div class='grid'>" + "".join(card(t, md_to_html(b)[0], wide=True) for t, b in split_h3(E.reports_short_md(ev)))
                   + "".join(card(t, md_to_html(b)[0], wide=True).replace("class='card wide'", "class='card wide red'") for t, b in split_h3(E.before_production_md(ev))) + "</div>"
                   + f"<p class='note'>Numbers are rows of the evidence tables in {esc(ev.get('_source', 'the snapshot'))}, read {esc(fmt_at(ev.get('_read_at', '')))}.</p>"
                   + "<h2 class='sec'>How it was done</h2>")
        tiles = []
    gloss = ("<details class='card wide fold'><summary><h3>Terms used in this report</h3></summary><dl class='gloss'>"
             + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in REPORT_TERMS) + "</dl></details>")
    return ("<h1>" + esc(rs["product"]) + "</h1>" + status + fw_note + outcome + "<div class='strip'>" + "".join(cells) + "</div>"
            + ("<div class='tiles'>" + "".join(tiles) + "</div>" if tiles else "")
            + "<p class='note'>Click a step to open it.</p>" + gloss)


REPORT_TERMS = [
    ("AIM-V", "the Datometry layer that runs the bank's Teradata SQL on Snowflake today; the views reports read are AIM-V views"),
    ("Data product", "governed tables and views with an owner, a contract, tests and access rules, built with dbt in Snowflake"),
    ("FDP", "foundational layer: one model per feed, typed and cleaned, latest delivery wins"),
    ("Contract", "an enforced dbt contract on a BDP model: its column names and types cannot change silently"),
    ("BDP", "business data product: sources combined and the domain's rules applied; shared BDPs are read by every domain"),
    ("Use-case BDP (UC)", "a model for one report whose logic the BDP does not hold"),
    ("Facade", "a view that rebuilds a legacy view's shape from BDP, used only to test parity"),
    ("Parity", "the new product returns the same rows and totals as the legacy view, date by date"),
    ("Replay", "a report's own query run on the legacy view and, rewritten, on the product; PASS = identical results"),
    ("_BI / _RFB", "audience copies of a legacy view: _BI for BusinessObjects, _RFB filtered to the ring-fenced bank"),
    ("RFB / UK_NRFB / IE_SUB", "legal entities: UK ring-fenced bank, UK non-ring-fenced bank, Irish subsidiary"),
    ("Row access policy (RAP)", "a Snowflake policy that filters rows by the reader's role, replacing the audience copies"),
    ("SCD2", "history kept as versions with valid-from and valid-to dates"),
    ("DMF", "a Snowflake data metric function: a quality measure that runs on a schedule"),
    ("Ids", "DD = design decision, DQ = quality rule, R = legacy rule, A = assumption, L = parity difference, X = exception, C = carried item, E = evidence query"),
]


def today_panel(run, ev):
    """The legacy estate as it runs today and what is wrong with it: read this before the design."""
    import evidence as E
    body = ("<h1>Today · the legacy estate</h1><p class='lead'>What runs today for these reports: the feeds, the batch jobs, the tables they write, "
            "and the views reports read. Measured on the estate; nothing in it is changed.</p>")
    cards = [today_flow_card(run)] + [card(t, md_to_html(b)[0], wide=True).replace("class='card wide'", "class='card wide red'") for t, b in split_h3(E.problems_md(ev))]
    cards += [folded(t, md_to_html(b)[0]) for t, b in split_h3(E.today_md(ev))]
    cards = [c for c in cards if c]
    if len(cards) <= 1:
        return body + "<div class='empty'>No estate inventory recorded yet (evidence/e09_estate_inventory.sql).</div>"
    return body + "<div class='grid'>" + "".join(cards) + "</div><p class='note'>Next: <a href='#s02' data-go='s02'>02 · From today to the design</a>.</p>"


def lake_panel(run, rs, ev):
    """Lake readiness: can the hydrated lake replace the AIM-V landing layer as the source of each FDP model?"""
    import evidence as E
    a = E.lake_answer(ev)
    head = ("<h1>Lake readiness · can the hydrated lake feed this product?</h1><p class='lead'>Section 02 part D. Each FDP model reads an AIM-V "
            "landing table today. This tab compares each one with the matching table in the hydrated lake, column by column on the same keys "
            "and dates, and says what must change before FDP can read the lake instead.</p>")
    if not a:
        return head + "<div class='empty'>No lake comparison recorded (the estate file names no lake, or evidence/e14_lake_readiness.sql was not run).</div>"
    verdict = "Not yet" if a["blocked"] else ("Yes, with rules" if a["rules"] else "Yes")
    why = (f"<div class='why'><p><b>The answer: {verdict}.</b> {len(a['ready'])} of {a['sources']} sources can be read from the lake today"
           + (f" ({esc(', '.join(E.sname(s['source']) for s in a['ready']))})" if a["ready"] else "")
           + f"; {len(a['blocked'])} are blocked by {a['blocking']} gaps. Until a source is ready, its FDP model keeps reading the AIM-V landing layer, "
             "and the product is unchanged.</p>"
           f"<p><b>What was compared.</b> Lake <code>{esc(a['lake'])}</code> against the AIM-V landing layer, on the columns the central FDP models read, "
           f"for every business date the product builds. {a['gaps']} gaps found: {a['blocking']} block, {a['rule']} are closed by a rule in FDP, "
           f"{a['none']} are renames only.</p>"
           "<p><b>What happens next.</b> The hydration team signs this register and takes the change requests below (item C-07). "
           "A source moves to the lake only when it is READY and covers every business date, as a central release with parity re-run on the lake.</p></div>")
    tiles = [(f"{len(a['ready'])} of {a['sources']}", "sources ready to read from the lake"),
             (str(a["blocking"]), "blocking gaps: change requests to the hydration team"),
             (str(a["rule"]), "rules: what FDP must (or must not) apply to the lake data"),
             (str(a["none"]), "columns renamed only, values equal")]
    body = head + why + "<div class='tiles outcome'>" + "".join(f"<div class='tile'><div class='n'>{esc(x)}</div><div class='t'>{esc(y)}</div></div>" for x, y in tiles) + "</div>"
    groups = [("What we compared", ev_cards(E.lake_compared_md(ev))),
              ("The results", ev_cards(E.lake_results_md(ev))),
              ("Gaps, source by source", [(card if st != "READY" else folded)(t, md_to_html(b)[0]) if st == "READY" else card(t, md_to_html(b)[0], wide=True)
                                          for t, b, st in E.lake_gaps_by_source(ev)]),
              ("Rules for FDP", ev_cards(E.lake_rules_md(ev))),
              ("Change requests to the hydration team", ev_cards(E.lake_requests_md(ev))),
              ("Audit", [folded("Full gap register", doc_html(read(run / "analysis/hydration/register.md"), run)),
                         folded("How it was measured", "<p>D1 the columns the FDP models read (<code>analysis/hydration/demand.yaml</code>); "
                                "D2 lake columns matched by value fingerprints (<code>q_match_*</code>); D3 rows on the same keys and dates (<code>q_rows_*</code>); "
                                "D4 history and timing (<code>q_history_*</code>); D5 values on matched keys (<code>q_values_*</code>); D6 each difference explained "
                                "(<code>q_explain.sql</code>, <code>gaps.yaml</code>); D7 status per source. Counts only; the lake is read-only.</p>")])]
    groups = [(t, [c for c in cs if c]) for t, cs in groups]
    body += "<nav class='jump'>" + "".join(f"<a href='#lake-{slug(t)}' data-jump='lake-{slug(t)}'>{esc(t)}</a>" for t, cs in groups if cs) + "</nav>"
    for t, cs in groups:
        if cs:
            body += f"<h2 class='sec' id='lake-{slug(t)}'>{esc(t)}</h2><div class='grid'>" + "".join(cs) + "</div>"
    return body


def split_h3(md):
    """[(title, body)] for each '### title' block of the evidence markdown."""
    parts = re.split(r"^### (.+)$", md, flags=re.M)
    return [(parts[i].strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


MERMAID_JS = (SKILL_DIR / "assets/vendor/mermaid.min.js").read_text().replace("</script", "<\\/script")


def logo_uri():
    m = re.search(r"src=\"(data:image/svg\+xml;base64,[^\"]+)\"", read(SKILL_DIR / "walkthrough.html"))
    return m.group(1) if m else ""


def build(runspec):
    rs, fw_unused, run = load(runspec)
    load_glossary(rs, run)
    fp = framework_path(rs)
    fw = yaml.safe_load(fp.read_text()) if fp.exists() else {}
    sp = run / "run_state.json"
    state = json.loads(sp.read_text()) if sp.exists() else None
    secs = sections_for(rs)
    tabs = ["<button data-tab='overview' class='on'>Overview</button>"]
    import evidence as E
    ev = E.load(rs, run, state)
    panels = [f"<section class='panel on' id='overview'>{overview(run, rs, fw, state, secs, ev)}</section>"]
    if not is_framework_mode(rs):
        tabs.append("<button data-tab='today'><span class='dot'></span>Today</button>")
        panels.append(f"<section class='panel' id='today'>{today_panel(run, ev)}</section>")
    for s in secs:
        g = SECTION_GATE.get(s)
        dec = gate_state(state, g)[0] if g else ((state or {}).get("sections", {}).get(s, ""))
        started = (run / "gates" / (STEPS[s][3] or "x")).exists() or any((run / d).exists() for d in STEPS[s][2])
        tabs.append(f"<button data-tab='s{s}' class='{'' if started else 'todo'}'><span class='dot {esc(dec) if started else ''}'></span>{s} {esc(STEPS[s][0])}</button>")
        panels.append(f"<section class='panel' id='s{s}'>{step_panel(s, run, rs, fw, state, ev)}</section>")
        if s == "02" and not is_framework_mode(rs) and (ev.get("LAKE_SOURCES") or (rs.get("lake") or {}).get("database")):
            tabs.append("<button data-tab='lake'><span class='dot'></span>Lake readiness</button>")
            panels.append(f"<section class='panel' id='lake'>{lake_panel(run, rs, ev)}</section>")
    chips = [f"run <b>{esc((state or {}).get('run_id', '-'))}</b>", f"role <b>{esc(rs['target']['factory_role'])}</b>"]
    if rs.get("test_harness"):
        chips.append("<b>TEST HARNESS RUN</b>")
    if rs.get("scope"):
        chips.append("<b>SCOPED</b>")
    if not is_framework_mode(rs):   # the framework this product follows, and its own report
        try:
            from common import estate_file, pkg_path
            fr = pkg_path((yaml.safe_load(open(estate_file())) or {}).get("run_dir", "")) / "report.html"
            if fr.exists():
                chips.insert(0, f"<a href='{esc(os.path.relpath(fr, run))}'>Framework report →</a>")
        except (OSError, SystemExit, yaml.YAMLError):
            pass
    meta = json.dumps({"generated": dt.date.today().isoformat(), "intent": f"dp-factory run report for {rs['product']}",
                       "dataSources": [{"type": "file", "path": str(run.relative_to(PKG))}],
                       "sections": [{"id": "overview", "title": "Overview"}] + [{"id": f"s{s}", "title": STEPS[s][0]} for s in secs]})
    page = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<meta name='snowflake-source' content='cortex-agent-authored'><title>{esc(rs['product'])}: dp-factory run report</title>"
            f"<script type='application/json' id='snowflake-report-metadata'>{meta}</script><style>{CSS}</style></head><body>"
            f"<header><div class='bar'><img class='logo' alt='Snowflake' src='{logo_uri()}'><div class='title'><b>Data Product Factory</b>"
            f"<span>Run report · {esc(rs['product'])}</span></div><div class='chips'>{''.join(f'<span class=chip>{c}</span>' for c in chips)}</div></div>"
            f"<nav class='tabs' id='tabs'>{''.join(tabs)}</nav></header><main>{''.join(panels)}</main>"
            "<div id='zoom' title='Click or press Esc to close'><div class='zbody'></div></div>"
            f"<footer>Generated {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC by render_report.py from {esc(str(run.relative_to(PKG)))} · decisions are recorded in Snowflake after the user answers at each gate</footer>"
            f"<script>{MERMAID_JS}</script><script>"
            "mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'base',flowchart:{htmlLabels:true,curve:'basis'},er:{useMaxWidth:true},"
            "themeVariables:{fontFamily:'Lato,Helvetica,Arial,sans-serif',primaryColor:'#E8F7FC',primaryBorderColor:'#29B5E8',primaryTextColor:'#0D2B3E',lineColor:'#8A99A8',clusterBkg:'#F6F9FB',clusterBorder:'#C9D3DC',attributeBackgroundColorOdd:'#ffffff',attributeBackgroundColorEven:'#F6F9FB'}});"
            "function draw(el){const n=el.querySelectorAll('pre.mermaid:not([data-processed])');if(n.length)mermaid.run({nodes:n});}"
            "function show(id){document.querySelectorAll('.panel').forEach(p=>p.classList.toggle('on',p.id===id));"
            "document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('on',b.dataset.tab===id));history.replaceState(null,'','#'+id);window.scrollTo(0,0);draw(document.getElementById(id));}"
            "document.addEventListener('click',e=>{const j=e.target.closest('[data-jump]');if(j){e.preventDefault();document.getElementById(j.dataset.jump).scrollIntoView({behavior:'smooth'});return;}"
            "const d=e.target.closest('.diagram');if(d&&d.querySelector('svg')){const o=document.getElementById('zoom');o.querySelector('.zbody').innerHTML=d.innerHTML;o.classList.add('on');return;}"
            "if(e.target.closest('#zoom')){document.getElementById('zoom').classList.remove('on');return;}"
            "const t=e.target.closest('[data-tab],[data-go]');if(t){e.preventDefault();show(t.dataset.tab||t.dataset.go);}});"
            "document.addEventListener('keydown',e=>{if(e.key==='Escape')document.getElementById('zoom').classList.remove('on');});"
            "document.addEventListener('toggle',e=>{if(e.target.open)draw(e.target);},true);"
            "const h=location.hash.slice(1);show(h&&document.getElementById(h)?h:'overview');"
            "</script></body></html>")
    out = run / "report.html"
    out.write_text(page)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runspec", required=True)
    print(f"report: {build(ap.parse_args().runspec)}")


if __name__ == "__main__":
    main()
