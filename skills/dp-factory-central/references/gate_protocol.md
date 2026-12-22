# Gate protocol (human in the loop)

Every 🛑 gate is the same four steps. One role (the factory role) records the decision; the user's answer is the check.

## The four gates

One gate per estate, then one at the end of each of a product's three stages. Each gate has parts; each part has its approver (`references/projects_and_change_control.md`, "Who signs which gate"). The **central** part covers what the central team owns in the one project: FDP and the central BDPs in `models/bdp/shared/`.

| Gate id | Ends | Covers (sections) | Card | Parts and approvers |
|---|---|---|---|---|
| `conventions` | Estate conventions (once per estate) | setup, 00 | `gates/00_conventions.md` | **central** (central lead: layers, project block, shared BDPs); **domain** (each domain owner: their product's boundary) |
| `design` | 1. Understand and design | 01 scope, 02 analyse and design | `gates/02_design.md` | **central** (FDP and shared BDPs added or changed, with impact lists); **domain** (domain BDP, semantic, parity approach); each **use case** (its UC models); **hydration** (with a lake) |
| `proof` | 2. Build and prove | 03 build, 04 deploy and test | `gates/04_proof.md` | **central** (FDP and shared BDP diff, central-owned ledger entries); **domain** (the domain's folders, the rest of the ledger) |
| `release` | 3. Release | 05 serve and govern (06 is the handover page after it, no gate) | `gates/05_release.md` | **domain** (the domain data owner) |

Scope (01) has no gate of its own: the user picks and confirms the views in the conversation, the choice is recorded in the run record, and the design gate approves it. Build (03) and deploy and test (04) share the proof gate: the structural and full verifier and the repeat runs must pass before it. Old gate ids (`framework`, `scope`, `design`, `build`, `parity`, `serve_govern`) are still accepted for runs started before; `run_state.py` takes `--stage design|proof|release` as well as `--gate`.

## 1. Write the card: at most about 300 words

The card is for someone who knows the business but not the skill's working files. It states the decision and the evidence for it. Everything else goes in the details file.

`<RUN>/gates/<card file>` (table above):

```
# <Stage>: <gate> gate    run <run_id> · business dates <first>–<latest> (<n> closed) · scope <views or "all">

**You are approving:** <two sentences in plain words: what is being agreed, and what the next section will do with it.
  e.g. "The data model for LIQUIDITY ({{R:model_counts.FACTS}} facts, {{R:model_counts.DIMENSIONS}} dimensions) and its data quality tests. Next, the build writes them as dbt models.">

**Where it comes from:** [data model](../analysis/data_model.md) · [source to target](../analysis/source_to_target.md)   <- conventions and design gates

## Parts
| Part | Approver | What this part approves |      <- one row per part (table above); each part is asked as its own question

## Decisions
| # | What you decide | Today | Proposed | Options | Recommended |
   <- # is the conclusion id (DD-nn, D-n, A.., DQ-nn, HG-nn, L-nn) with a current RUN.CONCLUSIONS row; Options as "a) <choice>: <what happens>; b) ...": every option says its consequence

## Key evidence
| What we checked | Result | Why it matters |      <- at most 6 rows; "Why it matters" names the decision it supports

## Risks
- <one line each: what could go wrong, and what would show it. Omit the section when there are none>

Details: [gates/details/<card file>](details/<card file>)
```

- **Details file** (`gates/details/<card file>`): every check (question, query file, result, actor: `Snowflake`, `dbt`, `agent`, `AI` or `human`), inputs and outputs. Not read unless wanted.
- **The proof block is not written on the card.** Before rendering, run the gate's evidence files (`references/evidence.md`): the renderer puts the proof block, the date line, the open exceptions and carried items, and a glossary of the ids used on the card under the headline, from the evidence tables. The card's own text says what is decided and why; it cites the proof ("the funnel below") rather than retyping numbers. `run_state.py approve` refuses the gate while its evidence is missing, a parity difference is unexplained, a repeat run differs from R1, or a role's rows differ from its legacy copy.
- **A claim with a number** is a result reference; a decision, assumption, rule, gap or ledger entry is a conclusion id. Both rules live in `references/evidence.md` ("Result references", "Conclusions"). The renderer links every id to its conclusion and the results it rests on.
- **A value-changing decision** (a rule that changes what a report shows) states what it changes in rows and money, from `DECISION_IMPACT`, before it is approved.
- **Record what happened as it happens:** a step skipped, an approval out of order, a grant lost or a skill not loaded goes in `EXCEPTIONS`; anything a gate defers goes in `CARRIED_ITEMS` with the gate it is due at, and that gate's card shows it until it is closed.
- **Who answered is recorded as it was.** When one person answers for several parts (project, steward, domain owner), record it with `--approved-for` and add an `EXCEPTIONS` row: segregation of duties is not shown until each named role confirms its part. Never write "signed by <role>" in EVIDENCE for a part that role did not answer.
- **Never close a carried item by reinterpreting the decision.** If what was built meets the intent another way (a role kept off a table instead of a column masked), leave the item open and put the choice on the next card.
- The TEST HARNESS and SCOPED banners appear on the design card only; the renderer shows them as chips on every card.

## Style rules (the renderer warns on each)

- **Word budget:** about 300 words per card. More goes in the details file.
- **Plain words first.** "You are approving" says it without ids. Every id on a card (DD-07, DQ-10, R22, A5b, E09, L-01, P09) must be defined in the run's documents; the renderer shows its meaning on hover and warns on any it cannot find. Never use an id as the only description of a choice.
- **Say it once.** A decision is written out in `design/design_decisions.md` (DD-nn; at the conventions gate, `framework_rationale.md` D-n), a parity difference in `design/parity_ledger.md` (L-nn), a quality rule in `analysis/dq_rules.yaml` (DQ-nn). The card's decision row is the short form; `source_to_target.md`, `data_model.md`, the report and EVIDENCE cite the id and never restate the decision or an earlier card.
- **Today, then proposed.** Every decision row says what the estate does today (by name) and what the target does instead (by name). A decision the user cannot place in the estate is not ready for the gate.
- **Every option has its consequence.** "a) one view: BI and RFB reports change their connection; b) one per schema: no report changes, three views to maintain".
- **Numbers, not adjectives,** and each number once: "{{R:parity.LEGACY_ROWS}} = {{R:parity.NEW_ROWS}}", not "exact match".
- **Numbers are references, not typed**, in tables and prose (`references/evidence.md`, "Result references").
- **Each decision names its conclusion.** The decision row's id is the `conclusion_id` in `RUN.CONCLUSIONS`; an agent judgement behind it (rule reading, placement, classification, a difference explained, a column match) has its `reasoning` there, not on the card.
- **Only evidence a decision rests on** goes on the card, with why it matters. Object-exists and YAML-valid checks go in the details file.
- **Risks are real or absent:** something that could go wrong, and what would show it. Not a restatement of scope.
- **No claim about access** (who sees which rows) before the live per-role proof in the release stage.

## 2. Render and show it

```
<PY> <SKILL>/scripts/render_gate.py --runspec <runspec> --gate-file <RUN>/gates/<card file>
```

Open the HTML card (`open_browser`, `file://<RUN>/gates/<card file>.html`). In chat, write what is being approved and the decisions in 3–5 plain lines (no bare ids); do not paste the card. Fix every WARN the renderer prints before asking.

## 3. Ask

`ask_user_question` with **Approve** / **Approve with edits** / **Reject**, the recommended option pre-selected. Where the card has decisions, ask them in the same call (at most 4 questions), each with its options. With more than 4 (parts plus decisions), split into calls by approver: first the central part with its decisions, then each domain and use-case part with theirs. Say in chat which call covers which part.

**Parts** (table above): the card shows each part under its approver, and the call asks one approval question per part. The gate is approved only when every part is; record one decision whose note names each part and its answer (`--note "central: approved; domain: approved with edits DD-04; uc lq05: approved"`). A rejected part sends you back to that part only.

## 4. Record and continue

Only after the user answers:

```
<PY> <SKILL>/scripts/run_state.py approve --runspec <runspec> --gate <conventions|design|proof|release> \
  --decision APPROVED|APPROVED_WITH_EDITS|REJECTED --approved-for <role per part, e.g. CENTRAL_LEAD_ROLE,DOMAIN_OWNER_ROLE> \
  --note "<the user's words and decision ids>"
<PY> <SKILL>/scripts/run_state.py done --runspec <runspec> --section <NN>   # the last section of the stage: 00, 02, 04 or 05
<PY> <SKILL>/scripts/render_gate.py --runspec <runspec> --all
```

- **Approve:** go straight on to the next stage in the same turn (after the release gate, the handover page, section 06). Don't ask "continue?" and don't end the turn at a stage boundary.
- **What approval stores:** `evidence_hash`, `card_hash` and `result_query_ids` on the `APPROVALS` row (`references/evidence.md`, "Approval and verification"). After the user answers, record the gate's human conclusions (`decided_by: human`, the user's words in `reasoning`) and supersede any conclusion the answer changed.
- **Verify:** `run_state.py verify --runspec <runspec>` lists approved gates whose evidence or card changed since approval. Run it before the proof and release cards, before the handover page (06) and before the final report. A change that alters what a gate approved means reopening that gate.
- **Never approve while a verifier result is NOT VERIFIED.** If a gate edit fixes the verifier's error, re-run the verifier (or the check it failed) before `run_state.py approve`.
- **Record calls run in order:** `approve`, then `done`, then `render_gate.py --all`, as three sequential calls; `done` refuses a gate that is not yet approved.
- **Approve with edits:** apply the edits, update the card, record, continue.
- **Reject:** go back to the step the reason points to. After 3 rejections of the same gate, stop and ask how to proceed.
- **Choices that change a record** (an audience column, contacts, a framework correction, a shared model's status): `run_state.py set --runspec <runspec> --key <a.b> --value <v> [--file framework] --note "gate <NN> <id>"`, never ad-hoc Python or a hand edit. Items in a named list are addressed by name: `--key shared_models.dim_account.status`. It logs the change in `<RUN>/record_changes.md`.
- **A later finding contradicts an approved gate** (e.g. a framework finding is wrong, or a build cannot implement an approved decision): say so plainly, put the correction on the next card as a decision, and apply it only after that gate. If it changes what an earlier approved gate agreed (a DD outcome, a shared BDP list), reopen that gate (`run_state.py reopen --runspec <runspec> --gate <gate> --note "<why>"`), revise its outputs, and take it again; a note on a later card is not enough. Reopening supersedes every approval recorded after that gate (`superseded_at` on their `APPROVALS` rows), so those gates are taken again in order.
