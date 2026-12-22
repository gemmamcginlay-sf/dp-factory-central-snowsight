"""Render dp-factory gate cards to HTML (deterministic: markdown card + run state in, one self-contained HTML page out).

  render_gate.py --runspec R --gate-file <RUN>/gates/02_design.md    # one card -> .html next to it, refreshes index.html
  render_gate.py --runspec R --all                                   # every card in <RUN>/gates/, plus index.html

Also prints WARN lines for a card over the word budget, or a sentence restated from another card.

The card's markdown follows references/gate_protocol.md. Only a markdown subset is rendered (headings, tables, lists, code
blocks, **bold**, `code`). Layout for reading at a glance:
  - the **Headline:** paragraph becomes a callout, with a summary strip (checks / decisions / risks / status counts);
  - each `##` section becomes its own card; reference sections (inputs, connection, outputs) start collapsed;
  - actors (Snowflake / dbt / agent / AI / human), statuses (PASS, REFUTED, ...) and confidence become pills;
  - query columns are de-emphasised, so the question and the result stand out.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # shipped yaml and common, even under python -I
import argparse
import datetime as dt
import html
import json
import os
import pathlib
import re

from common import PKG, SKILL_DIR, approvals_table, fmt_at, approver_role, load

try:
    from common import GATE_ALIASES, STAGES
except ImportError:   # a common.py without stages: the same constants
    STAGES = [("estate", "Estate conventions", ["setup", "00"], "conventions"), ("design", "Understand and design", ["01", "02"], "design"),
              ("proof", "Build and prove", ["03", "04"], "proof"), ("release", "Release", ["05", "06"], "release")]
    GATE_ALIASES = {"framework": "conventions", "scope": "design", "design": "design", "build": "proof", "parity": "proof",
                    "serve_govern": "release"}
CARD_SECTION = {"conventions": "00", "design": "02", "proof": "04", "release": "05"}   # new gate -> the section whose card it is


def canon_gate(g):
    """The gate name a run file or approval uses, old (scope, build, parity, ...) or new (conventions, design, proof, release)."""
    return GATE_ALIASES.get(g, g)


def stage_for(section=None, gate=None):
    """(key, name) of the stage a section or a gate belongs to; ('', '') when none."""
    for key, name, secs, g in STAGES:
        if (section and section in secs) or (gate and canon_gate(gate) == g):
            return key, name
    return "", ""


def gate_approvals(state, gate):
    """Approvals recorded for a gate: exact name first; for a new gate name, also those recorded under its old names."""
    ap = (state or {}).get("approvals", [])
    ds = [a for a in ap if a["gate"] == gate]
    if not ds and gate in CARD_SECTION:
        ds = [a for a in ap if canon_gate(a["gate"]) == gate]
    return ds


def section_card(run_dir, sec):
    """(card file name, gate) for a section: the card in gates/ (old or new name), else the new name it will have, else (None, None)."""
    found = sorted((run_dir / "gates").glob(f"{sec}_*.md")) if (run_dir / "gates").exists() else []
    if found:
        return found[0].name, gate_name(found[0])[1]
    g = next((g for g, s in CARD_SECTION.items() if s == sec), None)
    return (f"{sec}_{g}.md", g) if g else (None, None)

WORD_BUDGET = 300          # references/gate_protocol.md: a card fits on one screen; the full check list goes in gates/details/
REPEAT_MIN_WORDS = 10      # a sentence this long appearing in two cards is restated, not referenced

CSS = """
:root{--ink:#1d2733;--soft:#3d4a57;--muted:#6b7a88;--blue:#11567F;--sky:#29B5E8;--line:#e6ebf0;--bg:#f4f7fa;--card:#fff;
--zebra:#fafbfd;--codebg:#eef2f6;--ok:#16794a;--okbg:#e3f4ea;--bad:#b42318;--badbg:#fde7e5;--warn:#9a5b00;--warnbg:#fff3d6;
--neu:#55636f;--neubg:#edf1f4;--purple:#6941c6}
@media (prefers-color-scheme:dark){:root{--ink:#e4e9ee;--soft:#c3ccd5;--muted:#8d9aa7;--blue:#6cc4ee;--line:#2b3744;--bg:#141b22;
--card:#1b242d;--zebra:#1f2933;--codebg:#26323e;--okbg:#173a28;--ok:#6fd49c;--badbg:#45201d;--bad:#ff9b90;--warnbg:#41321a;
--warn:#f5c66b;--neubg:#2a3540;--neu:#b6c1cb;--purple:#b69cff}}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;color:var(--ink);margin:0;background:var(--bg);
font-size:15px;line-height:1.6;-webkit-font-smoothing:antialiased}
header{background:linear-gradient(120deg,#0d3f5e,#11567F 60%,#1a7bb0);color:#fff;padding:26px 0 22px}
.wrap{max-width:1120px;margin:0 auto;padding:0 28px}
.hrow{display:flex;justify-content:space-between;align-items:flex-start;gap:24px}
.hrow>div:first-child{flex:1;min-width:0}
@media (max-width:820px){.hrow{flex-wrap:wrap}}
.eyebrow{font-size:12px;letter-spacing:.08em;text-transform:uppercase;opacity:.75;font-weight:600}
header h1{margin:4px 0 12px;font-size:28px;font-weight:700;letter-spacing:-.01em}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.22);border-radius:999px;padding:3px 12px;font-size:12.5px}
.chip b{font-weight:600}
.status{flex:none;background:var(--card);color:var(--ink);border-radius:12px;padding:12px 16px;min-width:230px;box-shadow:0 4px 14px rgba(0,0,0,.15)}
.status .lbl{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);font-weight:600}
.status .role{font-size:13px;margin-top:6px;color:var(--soft)}
.status a{font-size:12.5px}
main{padding:24px 0 64px}
.jump{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 18px}
.jump a{font-size:12.5px;text-decoration:none;color:var(--blue);background:var(--card);border:1px solid var(--line);border-radius:999px;padding:3px 12px}
.jump a:hover{border-color:var(--sky)}
.headline{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--sky);border-radius:12px;padding:18px 22px;
font-size:17.5px;line-height:1.55;margin:0 0 16px;max-width:none}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:0 0 22px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px}
.stat .n{font-size:26px;font-weight:700;line-height:1.1}
.stat .t{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;font-weight:600}
.stat.ok .n{color:var(--ok)}.stat.bad .n{color:var(--bad)}.stat.warn .n{color:var(--warn)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:6px 24px 18px;margin:0 0 18px;scroll-margin-top:16px}
.card.k-checked{border-top:4px solid var(--sky)}.card.k-decisions{border-top:4px solid var(--purple)}
.card.k-risks{border-top:4px solid var(--warn)}.card.k-ref{padding-bottom:6px}
.card>h2,.card summary h2{font-size:19px;font-weight:700;margin:14px 0 10px;color:var(--ink);display:flex;align-items:center;gap:10px}
.card h2 .count{font-size:12px;font-weight:600;color:var(--muted);background:var(--neubg);border-radius:999px;padding:1px 9px}
details>summary{list-style:none;cursor:pointer}details>summary::-webkit-details-marker{display:none}
details>summary h2::after{content:"Show";margin-left:auto;font-size:12px;font-weight:600;color:var(--blue)}
details[open]>summary h2::after{content:"Hide"}
h3{font-size:15.5px;margin:22px 0 8px;color:var(--soft)}
p{margin:8px 0 12px;max-width:80ch}
.tbl{overflow-x:auto;margin:6px -6px 14px;padding:0 6px}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:14px}
th{text-align:left;font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700;
padding:9px 12px;border-bottom:2px solid var(--line);white-space:nowrap;background:var(--card);position:sticky;top:0}
td{padding:11px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:nth-child(even) td{background:var(--zebra)}
tbody tr:hover td{background:var(--codebg)}
td.c-num{color:var(--muted);font-weight:600;width:1%;white-space:nowrap}
td.c-q{font-weight:600;min-width:200px}
td.c-query{color:var(--muted);font-size:12.5px;max-width:300px}
td.c-query code{background:none;padding:0;font-size:12px;color:var(--muted)}
td.c-result{min-width:220px}
td.c-actor,td.c-conf{white-space:nowrap;width:1%}
td.c-decision{min-width:320px}
td.nowrap{white-space:nowrap}
td code{word-break:normal;overflow-wrap:normal;white-space:nowrap}
td.c-decision code,td.c-result code,td.c-query code,td.long code{white-space:normal;overflow-wrap:anywhere}
code{font-family:"SF Mono",Menlo,Consolas,monospace;background:var(--codebg);border-radius:5px;padding:1px 6px;font-size:.86em;
word-break:break-word}
pre{background:#0f2233;color:#e6eef5;border-radius:10px;padding:14px 16px;overflow:auto;font-size:12.5px;line-height:1.5}
pre code{background:none;color:inherit;padding:0}
ul,ol{margin:8px 0 14px;padding-left:22px}li{margin:6px 0;max-width:85ch}
ul.bul li::marker{color:var(--sky)}
ol.risks{list-style:none;padding:0;counter-reset:r}
ol.risks li{counter-increment:r;position:relative;background:var(--warnbg);border-radius:10px;padding:12px 16px 12px 52px;margin:10px 0;max-width:none}
ol.risks li::before{content:counter(r);position:absolute;left:16px;top:12px;width:24px;height:24px;border-radius:50%;
background:var(--warn);color:var(--card);font-size:12.5px;font-weight:700;display:flex;align-items:center;justify-content:center}
.pill{display:inline-block;border-radius:999px;padding:1px 10px;font-size:12px;font-weight:600;white-space:nowrap;line-height:1.7;margin:1px 2px 1px 0}
.a-snowflake{background:#e1f3fc;color:#0b5c84}.a-dbt{background:#fde8df;color:#a2401c}.a-agent{background:#efe7fb;color:#5b2a9e}
.a-ai{background:#fbe7f1;color:#9e2a63}.a-human{background:#e6f5ea;color:#1d6b33}.a-other{background:var(--neubg);color:var(--neu)}
.s-ok{background:var(--okbg);color:var(--ok)}.s-bad{background:var(--badbg);color:var(--bad)}.s-warn{background:var(--warnbg);color:var(--warn)}
.s-ok,.s-bad,.s-warn{display:inline-block;border-radius:6px;padding:0 7px;font-weight:700;font-size:.88em;line-height:1.6}
.decision{display:inline-block;border-radius:8px;padding:5px 14px;font-weight:700;font-size:14px;letter-spacing:.02em}
.d-APPROVED{background:var(--okbg);color:var(--ok)}.d-APPROVED_WITH_EDITS{background:var(--warnbg);color:var(--warn)}
.d-REJECTED{background:var(--badbg);color:var(--bad)}.d-OPEN,.d-REOPENED{background:var(--neubg);color:var(--neu)}
.small{color:var(--muted);font-size:13px}a{color:var(--blue)}
abbr[title]{text-decoration:underline dotted var(--muted);text-underline-offset:3px;cursor:help}
abbr.id{font-weight:600;white-space:nowrap}
.status .help{display:block;margin-top:4px}
.dateline{background:var(--card);border-left:4px solid var(--sky,#29B5E8);border-radius:8px;padding:10px 14px;margin:0 0 16px;font-size:14px}
.gloss{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;font-size:13px}.gloss dt{font-weight:700}.gloss dd{margin:0;color:var(--soft)}
footer{color:var(--muted);font-size:12.5px;text-align:center;padding:10px 0 30px}
@media print{body{background:#fff}details{display:block}details>summary h2::after{content:""}.jump{display:none}
.card{break-inside:avoid}header{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""
ACTORS = {"snowflake": "a-snowflake", "dbt": "a-dbt", "agent": "a-agent", "ai": "a-ai", "cortex ai": "a-ai", "human": "a-human",
          "steward": "a-human", "owner": "a-human", "governance": "a-human"}
OK = r"\b(PASS|PASSED|CONFIRMED|MATCH|APPROVED|OK|FOUND)\b"
BAD = r"\b(FAIL|FAILED|REFUTED|ERROR|BREACH|NOT FOUND|REJECTED)\b"
WARN = r"\b(WARN|PARTIAL|UNTESTABLE|OPEN|RISK|RETIRE CANDIDATE)\b"
EMOJI = {"✅": '<span class="s-ok">✓</span>', "❌": '<span class="s-bad">✗</span>', "⚠️": '<span class="s-warn">!</span>',
         "⚠": '<span class="s-warn">!</span>'}
REF_SECTIONS = ("inputs", "connection", "outputs")
CONF = {"high": "s-ok", "medium": "s-warn", "low": "s-bad"}
# Hover definitions for the terms a gate card uses; the user guide is skill/walkthrough.html
TERMS = {
    "run record": "What this product run was asked to build (views, dates, target), written by the skill at section 01; everything else comes from the estate file.",
    "framework": "The house rules every data product follows: layers, naming, history, default tests, approvers.",
    "history baseline": "Query and access history before this moment belongs to an earlier build of the estate and is ignored.",
    "baseline": "Query and access history before this moment belongs to an earlier build of the estate and is ignored.",
    "business date": "The day the data is about (from the batch control table), not today's date.",
    "retire candidate": "A legacy view with no consumer reads and nothing depending on it: proposed for switch-off, confirmed by the owner.",
    "facade": "A view that rebuilds the legacy shape from the new product so the parity tests compare like with like; used for testing, not as a base for BI.",
    "audience copies": "The same view duplicated per audience; replaced by one product plus row access.",
    "MDSTORE": "The virtualisation layer's store of the original Teradata SQL and its Snowflake translation.",
    "input contract": "The landing tables the new product is built from.",
    "dq rule": "A data quality rule from section 02 (analysis/dq_rules.yaml): it becomes a dbt test and, where monitored, a DMF expectation of the same id.",
    "FDP": "Foundational layer (central project): one model per source that fixes the delivery (types, trims, duplicates, history). No business logic.",
    "BDP": "Business data product: sources combined, domain rules applied; shared BDPs (models/bdp/shared/) are read by every domain. What consumers read, with an enforced dbt contract and row access.",
    "UC": "Use-case layer: data shaped for one report or use case, from BDP; owned by that use case.",
    "contract": "An enforced dbt model contract on a BDP model: its column names and types cannot change silently.",
    "central project": "The estate's one dbt project: FDP, shared and domain BDPs, use-case BDPs, facades.",
    "gap register": "The hydrated data gap analysis result: every gap between the AIM-V landing layer and the lake, with its evidence and effect.",
    "ready with rules": "A lake source the product can read once FDP applies the rules its gaps need.",
    "SCD2": "History kept as versions: each row has valid-from and valid-to dates, and one current version per key.",
    "DMF": "Data metric function: a Snowflake quality measure attached to a table, run on a schedule, with an expectation (e.g. value = 0).",
    "grain": "What one row means, e.g. one row per account per business date.",
    "parity": "The new product gives the same answers as the legacy views, or every difference is explained.",
    "opening position": "The estate has been synced but its batch has not run yet, so the run logs are empty; the history comes from an earlier build.",
    "consumer_signal": "Why a rule gets a DMF: consumers and governance see its quality status on the table in Snowflake.",
    "row access": "A Snowflake policy that filters the rows each role sees, from an entitlement table; it replaces audience copies of a view.",
    "star": "Facts with keys to dimensions; the attributes live in the dimensions, not repeated in every fact row.",
}
# Ids the run's documents define; inline() shows their meaning on hover. Filled by load_glossary() from the run's files.
GLOSSARY = {}
ID_RE = re.compile(r"(?<![\w-])(DD-\d{2}|DQ-\d{2,3}|HG-\d{2,3}|L-\d{2}|R\d{2}|A\d{1,2}[a-z]?|E\d{2}|P\d{2}|D\d{1,2}|S\d{1,2})(?![\w-])")
KNOWN_ID_KINDS = re.compile(r"(?<![\w-])(DD-\d{2}|DQ-\d{2,3}|L-\d{2}|R\d{2}|E\d{2}|P\d{2})(?![\w-])")   # warn when undefined
TERM_RE = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, TERMS), key=len, reverse=True)) + r")(?![\w-])", re.I)


QID_MARK = re.compile("\x01([^\x02\x03]*)(?:\x03([^\x02\x03]*)\x03([^\x02]*))?\x02")
QID_CSS = (".qid{color:#29B5E8;font-size:10px;margin-left:1px;text-decoration:none;vertical-align:super}"
           "@media print{.qid::after{content:' (query ' attr(data-qid) ')'}}")


def res_anchor(result_id):
    """The Results-tab anchor of a saved result (lake results: 'L-<source>-<kind>')."""
    return "res-" + re.sub(r"\W", "-", str(result_id))


def qid_mark(m, base=""):
    qid, rid, f = (html.escape(x or "", quote=True) for x in m.groups())
    if m.group(2):
        return f"<a class='qid' data-qid='{qid}' href='{base}#{res_anchor(m.group(2))}' title='query {qid} · {f}'>ⓠ</a>"
    return f"<a class='qid' data-qid='{qid}' href='{base}#results' title='saved result, query {qid}'>ⓠ</a>"


def qid_marks(page, base=""):
    """The saved-result marks left by evidence.fill_refs (\\x01qid\\x02, or \\x01qid\\x03result_id\\x03sql_file\\x02) as links to the
    result on the report's Results tab: base '' in the report, '../report.html' on a gate card. Done once on the page."""
    return QID_MARK.sub(lambda m: qid_mark(m, base), page)


def safe_href(h):
    """Only http(s), '#' and relative links are rendered as links (no javascript:, data:, ...)."""
    h = html.unescape(h).strip()
    return bool(re.match(r"https?://", h, re.I) or h.startswith("#") or not re.match(r"^[A-Za-z][\w+.-]*:|^//", h))


def inline(t):
    """Escape, then render code / bold / italic / links / statuses. Code spans are protected from status highlighting."""
    codes = []

    def keep(m):
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    def mark(m):   # query-id marks are kept as they are: qid_marks() renders them on the page
        codes.append(m.group(0))
        return f"\x00{len(codes) - 1}\x00"

    t = QID_MARK.sub(mark, str(t))
    t = re.sub(r"`([^`]+)`", keep, html.escape(t))
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*([^*]+)\*(?![\w*])", r"<i>\1</i>", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>' if safe_href(m.group(2)) else m.group(1), t)
    t = re.sub(BAD, lambda m: f'<span class="s-bad">{m.group(0)}</span>', t)
    t = re.sub(OK, lambda m: f'<span class="s-ok">{m.group(0)}</span>', t)
    t = re.sub(WARN, lambda m: f'<span class="s-warn">{m.group(0)}</span>', t)
    t = re.sub(r"(<[^>]+>)|" + TERM_RE.pattern,
               lambda m: m.group(1) or f'<abbr title="{html.escape(TERMS.get(m.group(2), TERMS.get(m.group(2).lower(), TERMS.get(m.group(2).upper(), ""))))}">{m.group(2)}</abbr>',
               t, flags=re.I)
    if GLOSSARY:
        t = re.sub(r"(<[^>]+>)|" + ID_RE.pattern,
                   lambda m: m.group(1) or (f'<abbr class="id" title="{html.escape(GLOSSARY[m.group(2)])}">{m.group(2)}</abbr>'
                                            if m.group(2) in GLOSSARY else m.group(2)), t)
    for k, v in EMOJI.items():
        t = t.replace(k, v)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], t)


def actor_pills(t):
    parts = [p.strip() for p in re.split(r"\s*(?:\+|,|/| and )\s*", t.strip()) if p.strip()]
    if not parts:
        return ""
    return "".join(f'<span class="pill {ACTORS.get(p.lower(), "a-other")}">{html.escape(p)}</span>' for p in parts)


def col_kind(h):
    h = h.strip().lower()
    if h in ("#", "no", "id"):
        return "num"
    if h.startswith("query"):
        return "query"
    if h in ("actor", "proposed by", "who"):
        return "actor"
    if h.startswith("confidence"):
        return "conf"
    if h in ("question", "check"):
        return "q"
    if h == "result":
        return "result"
    if h == "decision":
        return "decision"
    return ""


def td(text, kind):
    t = text.strip().replace("\\|", "|")
    if kind == "actor":
        return f'<td class="c-actor">{actor_pills(t)}</td>'
    if kind == "conf":
        word = t.split()[0].strip("(;,").lower() if t else ""
        if word in CONF:
            rest = t[len(t.split()[0]):].strip()
            extra = f'<div class="small">{inline(rest.strip("() "))}</div>' if rest else ""
            return f'<td class="c-conf"><span class="{CONF[word]}">{html.escape(t.split()[0])}</span>{extra}</td>'
    cls = [f"c-{kind}"] if kind else []
    if len(t) <= 14:
        cls.append("nowrap")       # dates, counts, short codes: keep on one line
    elif len(t) > 80:
        cls.append("long")         # prose cells: let identifiers inside wrap
    cls = f' class="{" ".join(cls)}"' if cls else ""
    return f"<td{cls}>{inline(t)}</td>"


def table(rows):
    body = [r for r in rows if not all(re.fullmatch(r"\s*:?-{2,}:?\s*", c) for c in r)]
    if not body:
        return "", 0
    head, data = body[0], body[1:]
    kinds = [col_kind(h) for h in head]
    out = ["<div class='tbl'><table><thead><tr>", "".join(f"<th>{inline(h.strip().replace(chr(92) + '|', '|'))}</th>" for h in head), "</tr></thead><tbody>"]
    for r in data:
        out.append("<tr>" + "".join(td(c, kinds[i] if i < len(kinds) else "") for i, c in enumerate(r)) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out), len(data)


def md_to_html(md, kind=""):
    """Render a markdown chunk. Returns (html, stats) where stats counts table rows and list items."""
    out, lines, i = [], md.splitlines(), 0
    stats = {"rows": 0, "items": 0, "first_table_rows": None}
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre><code>" + html.escape("\n".join(lines[i + 1:j])) + "</code></pre>")
            i = j + 1
            continue
        if l.strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                s = lines[i].strip()
                s = s[1:] if s.startswith("|") else s
                s = s[:-1] if s.endswith("|") and not s.endswith("\\|") else s
                rows.append(re.split(r"(?<!\\)\|", s))   # an escaped pipe stays in its cell
                i += 1
            h, n = table(rows)
            stats["rows"] += n
            if stats["first_table_rows"] is None:
                stats["first_table_rows"] = n
            out.append(h)
            continue
        m = re.match(r"^(#{1,3})\s+(.*)", l)
        if m:
            out.append(f"<h3>{inline(m.group(2))}</h3>")
            i += 1
            continue
        if re.match(r"^\s*([-*]|\d+\.)\s+", l):
            ordered = bool(re.match(r"^\s*\d+\.", l))
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append("<li>" + inline(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i])) + "</li>")
                i += 1
            stats["items"] += len(items)
            if kind == "risks":
                out.append(f"<ol class='risks'>{''.join(items)}</ol>")
            else:
                tag = "ol" if ordered else "ul class='bul'"
                out.append(f"<{tag}>{''.join(items)}</{tag.split()[0]}>")
            continue
        if l.strip():
            para = [l.strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||```|\s*([-*]|\d+\.)\s)", lines[i]):
                para.append(lines[i].strip())
                i += 1
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            continue
        i += 1
    return "\n".join(out), stats


def section_kind(title):
    t = title.lower()
    if t.startswith("what was checked") or t.startswith("key evidence"):
        return "checked"
    if t.startswith("proposed decisions") or t.startswith("decisions"):
        return "decisions"
    if t.startswith("risk"):
        return "risks"
    if t.startswith(REF_SECTIONS):
        return "ref"
    return ""


def split_sections(md):
    """Split the card body into (preamble, [(title, body)]) on `## ` headings."""
    parts = re.split(r"^##\s+(.+)$", md, flags=re.M)
    return parts[0], [(parts[k].strip(), parts[k + 1]) for k in range(1, len(parts), 2)]


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def page(title, eyebrow, chips, status_html, body, rs=None):
    chip_html = "".join(f"<span class='chip'>{c}</span>" for c in chips)
    where = approvals_table(rs) if rs else "the factory approvals table"
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>{QID_CSS}{CSS}</style></head><body>"
            f"<header><div class='wrap hrow'><div><div class='eyebrow'>{eyebrow}</div><h1>{html.escape(title)}</h1>"
            f"<div class='chips'>{chip_html}</div></div>{status_html}</div></header>"
            f"<main><div class='wrap'>{body}</div></main>"
            f"<footer>Rendered {dt.datetime.now():%Y-%m-%d %H:%M} by render_gate.py · decisions are recorded in {html.escape(where)}</footer>"
            "<script>addEventListener('beforeprint',()=>document.querySelectorAll('details').forEach(d=>d.open=true));</script>"
            f"</body></html>")


def harness_chips(rs):
    """Visible badges when the run spec marks the estate as a test replica, or narrows the run (scope)."""
    chips = ["<b>TEST HARNESS RUN</b>"] if rs.get("test_harness") else []
    if rs.get("scope"):
        chips.append(f"<b>SCOPED</b>: {html.escape(', '.join(rs['scope'].get('views', [])))}")
    return chips


def gate_name(path):
    m = re.match(r"(\d{2})_([a-z_]+)", path.stem)
    return (m.group(1), m.group(2)) if m else ("", path.stem)


def decisions(state, gate):
    return gate_approvals(state, gate)


def count_status(md, pattern):
    return len(re.findall(pattern, re.sub(r"`[^`]*`", "", md)))


def _short(t, n=160):
    t = re.sub(r"[`*]", "", t).strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def id_rows(md):
    """{id: meaning} from markdown tables whose first cell is an id: the next one or two cells give the meaning."""
    out = {}
    for line in md.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else []
        if len(cells) >= 2 and ID_RE.fullmatch(re.sub(r"[`*]", "", cells[0])):
            i = re.sub(r"[`*]", "", cells[0])
            out.setdefault(i, _short(" → ".join(c for c in cells[1:3] if c)))
    return out


def load_glossary(rs, run_dir):
    """Every id a card or the report may cite, with its meaning, from the run's own documents and the framework run's."""
    import yaml
    from common import estate_file, pkg_path
    g = {}
    docs = ["design/design_decisions.md", "analysis/rules.md", "analysis/assumptions.md", "design/parity_ledger.md",
            "framework_rationale.md", "analysis/findings.md"]
    dirs = [run_dir]
    try:
        est = yaml.safe_load(open(estate_file())) or {}
        if est.get("run_dir"):
            dirs.append(pkg_path(est["run_dir"]))
        pr = yaml.safe_load(open(pkg_path(est["principles"]))) if est.get("principles") else {}
        for p in (pr or {}).get("principles") or []:
            g.setdefault(p["id"], _short(p.get("statement", "")))
    except (OSError, SystemExit, KeyError, yaml.YAMLError):
        pass
    for d in dirs:
        for f in docs:
            p = d / f
            if p.exists():
                for k, v in id_rows(p.read_text()).items():
                    g.setdefault(k, v)
        hg = d / "analysis/hydration/gaps.yaml"
        if hg.exists():
            try:
                for x in (yaml.safe_load(hg.read_text()) or {}).get("gaps") or []:
                    g.setdefault(x["id"], _short(f"{x.get('type', '').replace('_', ' ')}: {x.get('landing', '')}; "
                                                 f"{x.get('effect', '')}: {x.get('evidence', '')}"))
            except (yaml.YAMLError, KeyError, TypeError):
                pass
        q = d / "analysis/dq_rules.yaml"
        if q.exists():
            try:
                for r in (yaml.safe_load(q.read_text()) or {}).get("rules") or []:
                    g.setdefault(r["id"], _short(f"{r.get('check', '').replace('_', ' ')} on {r.get('object', '')}"
                                                 + (f" ({', '.join(r.get('columns') or [])})" if r.get("columns") else "")
                                                 + (f"; today: {r['today']}" if r.get("today") else "")))
            except yaml.YAMLError:
                pass
    GLOSSARY.clear()
    GLOSSARY.update(g)
    return g


def glossary_md(md):
    """One line per id or term the card uses, from the run's documents (GLOSSARY) and the fixed TERMS: read without hovering."""
    seen, rows = set(), []
    for m in ID_RE.finditer(md):
        k = m.group(1)
        if k in GLOSSARY and k not in seen:
            seen.add(k)
            rows.append((k, GLOSSARY[k]))
    for m in TERM_RE.finditer(md):
        k = m.group(1)
        v = TERMS.get(k, TERMS.get(k.lower(), TERMS.get(k.upper(), "")))
        if v and k.upper() not in {s.upper() for s in seen}:
            seen.add(k)
            rows.append((k, v))
    if not rows:
        return ""
    return "<dl class='gloss'>" + "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in rows) + "</dl>"


def render(rs, run_dir, card, state, ev=None):
    nn, gate = gate_name(card)
    import evidence as E
    problems = []
    md = E.fill_refs(card.read_text(), ev or {}, problems)
    for x in dict.fromkeys(problems):
        print(f"  WARN {card.name}: {x}")
    lines = md.splitlines()
    first = re.sub(r"^#\s*", "", lines[0]) if lines else f"Gate {nn}: {gate}"
    # "Gate 01: Scope    run X · business date d · section f"
    head = re.split(r"\s{2,}", first, maxsplit=1)
    title = head[0].strip()
    meta_bits = [b.strip() for b in head[1].split("·")] if len(head) > 1 else []
    pre, sections = split_sections("\n".join(lines[1:]))

    hl = re.search(r"\*\*(?:You are approving|Headline):\*\*\s*(.+?)(?:\n\s*\n|$)", pre, flags=re.S)
    headline = hl.group(1).strip().replace("\n", " ") if hl else ""
    pre_rest = pre.replace(hl.group(0), "") if hl else pre

    ds = decisions(state, gate)
    last = ds[-1]["decision"] if ds else "OPEN"
    need = approver_role(rs)

    cards, jumps, counts = [], [], {}
    for t, body in sections:
        kind = section_kind(t)
        h, st = md_to_html(body, kind)
        # checks / decisions = rows of the section's main (first) table; sub-tables are supporting detail
        n = st["items"] if kind == "risks" else (st["first_table_rows"] or 0)
        counts[kind] = counts.get(kind, 0) + n
        sid = slug(t)
        jumps.append(f"<a href='#{sid}'>{html.escape(t)}</a>")
        badge = f"<span class='count'>{n}</span>" if n and kind in ("checked", "decisions", "risks") else ""
        if kind == "ref":
            cards.append(f"<details class='card k-ref' id='{sid}'><summary><h2>{inline(t)}</h2></summary>{h}</details>")
        else:
            cards.append(f"<section class='card k-{kind or 'plain'}' id='{sid}'><h2>{inline(t)}{badge}</h2>{h}</section>")

    dec_rows = "".join(f"<tr><td>{html.escape(fmt_at(a['at']))}</td><td><span class='decision d-{a['decision']}'>{a['decision']}</span></td>"
                       f"<td class='c-actor'><span class='pill a-human'>{html.escape(a.get('user') or a['role'])}</span></td><td>{inline(a.get('note', ''))}</td></tr>"
                       for a in ds)
    log = ("<section class='card' id='decision-log'><h2>Decision log</h2>" +
           (f"<div class='tbl'><table><thead><tr><th>At</th><th>Decision</th><th>By</th><th>Note</th></tr></thead><tbody>{dec_rows}</tbody></table></div>"
            if ds else "<p class='small'>No decision recorded yet. The approver records it with <code>run_state.py approve</code>.</p>") + "</section>")
    jumps.append("<a href='#decision-log'>Decision log</a>")

    intro, _ = md_to_html(pre_rest)
    import evidence as E
    ev = ev or {}
    dline = md_to_html(E.date_line(ev))[0] if ev else ""
    proof = E.proof_md(gate, ev)
    items = E.open_items_md(ev, gate)
    proof_card = (f"<section class='card k-checked' id='proof'><h2>The proof, from Snowflake</h2>{md_to_html(proof, 'checked')[0]}"
                  f"<p class='small'>Every number in this block is a row of an evidence table, recorded by the query named under it.</p></section>") if proof else ""
    items_card = f"<section class='card k-risks' id='open-items'><h2>Exceptions and carried items <span class='small'>(status now, not at approval)</span></h2>{md_to_html(items)[0]}</section>" if items else ""
    if proof_card:
        jumps.insert(0, "<a href='#proof'>The proof</a>")
    if items_card:
        jumps.insert(1 if proof_card else 0, "<a href='#open-items'>Exceptions and carried items</a>")
    gl = glossary_md(md + proof + items)
    gloss_card = f"<details class='card k-ref' id='glossary'><summary><h2>Terms and ids on this card</h2></summary>{gl}</details>" if gl else ""
    strip = ("<div class='strip'>" + "".join(f"<div class='stat'><div class='n'>{counts.get(k, 0)}</div><div class='t'>{lab}</div></div>"
                                          for k, lab in (("decisions", "decisions"), ("checked", "checks"), ("risks", "risks")))
             + f"<div class='stat {'ok' if last.startswith('APPROVED') else 'warn'}'><div class='n'>{html.escape(last.replace('_', ' '))}</div><div class='t'>status</div></div></div>")
    body = ((f"<div class='headline'><div class='small'><b>YOU ARE APPROVING</b></div>{inline(headline)}</div>" if headline else "") +
            strip + (f"<div class='dateline'>{dline}</div>" if dline else "") +
            f"<nav class='jump'>{''.join(jumps)}</nav>" +
            (f"<section class='card k-plain'>{intro}</section>" if intro.strip() else "") +
            items_card + proof_card + "".join(cards) + gloss_card + log)
    guide = os.path.relpath(SKILL_DIR / "walkthrough.html", card.parent)
    status = (f"<div class='status'><div class='lbl'>Gate decision</div><span class='decision d-{last}'>{last}</span>"
              f"<div class='role'>Approver: <b>{html.escape(need)}</b></div><a href='index.html'>All gates →</a><a href='../report.html'>Run report →</a>"
              f"<a class='help' href='{guide}#gates'>How gates work →</a></div>")
    chips = [f"{'framework' if rs.get('mode') == 'framework' else 'product'} <b>{html.escape(rs['product'])}</b>"] + [inline(b) for b in meta_bits] + \
            [f"role <b>{html.escape(rs['target']['factory_role'])}</b>"] + harness_chips(rs)
    out = card.with_suffix(".html")
    out.write_text(qid_marks(page(title, f"dp-factory · gate {nn}" + (f" · {html.escape(stage_for(nn, gate)[1])}" if stage_for(nn, gate)[1] else ""),
                                  chips, status, body, rs), "../report.html"))
    return out, nn, gate, last, title


def index(rs, run_dir, state, rendered):
    """gates/index.html: every gate card, listed by stage."""
    from common import sections_for
    rows = []
    have = {n: (p, g, last, title) for p, n, g, last, title in rendered}
    secs = sections_for(rs)
    for key, name, stage_secs, sg in STAGES:
        mine = [s for s in secs if s in stage_secs]
        if not mine:
            continue
        rows.append(f"<tr><td colspan='5'><b>{html.escape(name)}</b> <span class='small'>gate: {html.escape(sg)}</span></td></tr>")
        for s in mine:
            sec = (state or {}).get("sections", {}).get(s, "pending")
            if s in have:
                p, g, last, title = have[s]
                link = f"<a href='{p.name}'><b>{html.escape(title)}</b></a>"
            else:
                g = next((x for x, n in CARD_SECTION.items() if n == s), None)
                last, link = ("OPEN" if g else "-"), (f"<span class='small'>Gate {s}: {g} (no card yet)</span>" if g else "<span class='small'>No gate: evidence and handover</span>")
            d = last if last in ("APPROVED", "APPROVED_WITH_EDITS", "REJECTED") else "OPEN"
            need = approver_role(rs) if g else "-"
            rows.append(f"<tr><td class='c-num'>{s}</td><td>{link}</td><td class='c-actor'>{actor_pills('human') if g else ''} "
                        f"<span class='small'>{html.escape(need)}</span></td><td><span class='decision d-{d}'>{last}</span></td>"
                        f"<td>{html.escape(sec)}</td></tr>")
    body = ("<section class='card'><h2>Gates</h2><div class='tbl'><table><thead><tr><th>#</th><th>Gate card</th><th>Approver</th>"
            "<th>Decision</th><th>Section</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
            f"<p class='small'>Decisions are recorded in {html.escape(approvals_table(rs))} by {html.escape(approver_role(rs))}, after the user answers at the gate (run_state.py approve).</p></section>")
    chips = [f"product <b>{html.escape(rs['product'])}</b>", f"run <b>{html.escape((state or {}).get('run_id', '-'))}</b>"] + harness_chips(rs)
    (run_dir / "gates/index.html").write_text(page(f"Gates: {rs['product']}", "dp-factory", chips, "", body, rs))


def card_words(md):
    """Words a reader has to get through: the card without its decision log, code blocks and table rules."""
    md = re.sub(r"```.*?```", " ", md, flags=re.S)
    md = re.sub(r"^\|?\s*:?-{2,}.*$", " ", md, flags=re.M)
    return len(re.findall(r"[A-Za-z0-9][\w.,'%/-]*", md))


def sentences(md):
    text = re.sub(r"```.*?```|^#.*$|\|", " ", md, flags=re.S | re.M)
    return {s.strip().lower() for s in re.split(r"(?<=[.;])\s+|\n", text) if len(s.split()) >= REPEAT_MIN_WORDS}


def style_warnings(cards, decided=()):
    """Readability (gate_protocol.md, style rules): over budget, a sentence restated in another card, no plain-English
    'You are approving', evidence without why it matters, options without their consequence, ids nobody defines.
    Cards already decided (`decided`: card file names) are the approval record: they get no style warnings."""
    w, seen = [], {}
    for c in cards:
        md = c.read_text()
        if c.name in decided:
            seen.update({s: c.name for s in sentences(md) if s not in seen})
            continue
        n = card_words(md)
        if n > WORD_BUDGET:
            w.append(f"{c.name}: {n} words (budget {WORD_BUDGET}); move the full check list to gates/details/{c.name}")
        for s in sentences(md):
            if s in seen and seen[s] != c.name:
                w.append(f"{c.name}: restates a sentence from {seen[s]} (cite the DD / DQ / L id instead): \"{s[:70]}...\"")
            seen.setdefault(s, c.name)
        if "**You are approving:**" not in md:
            w.append(f"{c.name}: no '**You are approving:**' paragraph: say in plain words what the user approves and what happens next")
        _, secs = split_sections(md)
        for title, body in secs:
            rows = [l for l in body.splitlines() if l.strip().startswith("|")]
            if not rows:
                continue
            head = [h.strip().lower() for h in rows[0].strip().strip("|").split("|")]
            if title.lower().startswith("key evidence") and not any("why" in h or "means" in h for h in head):
                w.append(f"{c.name}: Key evidence has no 'Why it matters' column: each check must say which decision it supports")
            if title.lower().startswith("decisions") and any(h.startswith("options") for h in head):
                oi = next(i for i, h in enumerate(head) if h.startswith("options"))
                for r in rows[2:]:
                    cells = r.strip().strip("|").split("|")
                    if len(cells) > oi:
                        opts = [o for o in re.split(r"(?:^|;)\s*[a-e]\)\s*", cells[oi]) if o.strip()]
                        if any(not re.search(r":|→|->", o) for o in opts):
                            w.append(f"{c.name}: decision {cells[0].strip()}: each option needs its consequence ('a) keep: reports change nothing')")
                            break
        if GLOSSARY:
            undefined = sorted({i for i in KNOWN_ID_KINDS.findall(re.sub(r"`[^`]*`", "", md)) if i not in GLOSSARY})
            if undefined:
                w.append(f"{c.name}: ids with no definition in the run's documents: {', '.join(undefined)}")
    return w


CONSISTENCY = (   # (pattern on a card, fact key): a count typed on a card that the evidence counts differently
    (r"\b(\d+)\s+(?:data quality (?:tests|rules)|DQ rules)\b", "dq_rules"),
    (r"\b(\d+)\s+contracts?\b", "contracts"),
    (r"\b(\d+)\s+(?:consumer )?reports\b", "reports_total"),
    (r"\b(\d+)\s+legacy dates\b", "parity_dates"),
)


def consistency_warnings(cards, ev):
    """A number typed on a card that disagrees with RUN_FACTS: the card should cite the evidence, or be corrected."""
    import evidence as E
    F = E.facts(ev or {})
    w = []
    for c in cards:
        md = c.read_text()
        for rx, key in CONSISTENCY:
            if key not in F or F[key].get("value_num") is None:
                continue
            want = int(float(F[key]["value_num"]))
            got = sorted({int(m) for m in re.findall(rx, md, flags=re.I)} - {want})
            if got:
                w.append(f"{c.name}: says {', '.join(map(str, got))} for '{key}', the evidence counts {want} ({F[key]['label'][:60]})")
    return w


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runspec", required=True)
    ap.add_argument("--gate-file")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    rs, fw, run_dir = load(a.runspec)
    load_glossary(rs, run_dir)
    cards = sorted((run_dir / "gates").glob("[0-9][0-9]_*.md"))
    sp = run_dir / "run_state.json"
    state = json.loads(sp.read_text()) if sp.exists() else None
    if a.gate_file and not a.all:
        target = pathlib.Path(a.gate_file)
        others = [c for c in cards if c.resolve() != target.resolve()]
        cards = [target] + others   # re-render all so the index is complete; the named card first
    import evidence as E
    ev = E.load(rs, run_dir, state)
    rendered = [render(rs, run_dir, c, state, ev) for c in cards]
    index(rs, run_dir, state, rendered)
    for p, n, g, last, _ in rendered:
        print(f"  {p}  [{last}]")
    decided = {pathlib.Path(p).with_suffix(".md").name for p, n, g, last, _ in rendered
               if last in ("APPROVED", "APPROVED_WITH_EDITS", "REJECTED")}
    for w in style_warnings(sorted((run_dir / "gates").glob("[0-9][0-9]_*.md")), decided):
        print(f"  WARN {w}")
    for w in consistency_warnings(sorted((run_dir / "gates").glob("[0-9][0-9]_*.md")), ev):
        print(f"  WARN {w}")
    for f, xs in E.untraced_files(run_dir).items():
        print(f"  WARN {f}: {len(xs)} typed number(s) with no saved result, e.g. {xs[0]} (write {{{{R:<result_id>.<COLUMN>}}}})")
    print(f"index: {run_dir / 'gates/index.html'}")
    from render_report import build   # the visual run report is rebuilt with every gate card
    print(f"report: {build(a.runspec)}")


if __name__ == "__main__":
    main()
