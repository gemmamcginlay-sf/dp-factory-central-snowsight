# Gate protocol (human in the loop)

Every 🛑 gate is the same four steps. One role (the factory role) records the decision; the user's answer is the check.

## 1. Write the card: at most about 300 words

The card is for someone who knows the business but not the skill's working files. It says what they decide, in plain words, and why the evidence supports it. Everything else goes in the details file.

`<RUN>/gates/<NN>_<gate>.md`:

```
# Gate <NN>: <name>    run <run_id> · business dates <first>–<latest> (<n> closed) · scope <views or "all">

**You are approving:** <two sentences in plain words: what is being agreed, and what the next section will do with it.
  e.g. "The data model for LIQUIDITY (3 facts, 5 dimensions) and 15 data quality tests. Next, the build writes them as dbt models.">

**Where it comes from:** [data model](../analysis/data_model.md) · [source to target](../analysis/source_to_target.md)   <- gates 00 and 02

## Decisions
| # | What you decide | Today | Proposed | Options | Recommended |
   <- # is the DD (or D, S) id; Options as "a) <choice>: <what happens>; b) ...": every option says its consequence

## Key evidence
| What we checked | Result | Why it matters |      <- at most 6 rows; "Why it matters" names the decision it supports

## Risks
- <one line each: what could go wrong, and what would show it. Omit the section when there are none>

Details: [gates/details/<NN>_<gate>.md](details/<NN>_<gate>.md)
```

- **Details file** (`gates/details/<NN>_<gate>.md`): every check (question, query file, result, actor: `Snowflake`, `dbt`, `agent`, `AI` or `human`), inputs and outputs. Not read unless wanted.
- **The proof block is not written on the card.** Before rendering, run the gate's evidence files (`references/evidence.md`): the renderer puts the proof block, the date line, the open exceptions and carried items, and a glossary of the ids used on the card under the headline, from the evidence tables. The card's own text says what is decided and why; it cites the proof ("the funnel below") rather than retyping numbers. `run_state.py approve` refuses the gate while its evidence is missing, a parity difference is unexplained, a repeat run differs from R1, or a role's rows differ from its legacy copy.
- **A claim with a number** either is in the proof block or names its evidence id or query file. A count the evidence also holds (DQ rules, contracts, reports, parity dates) must match `RUN_FACTS`: the renderer warns when it does not.
- **A value-changing decision** (a rule that changes what a report shows) states what it changes in rows and money, from `DECISION_IMPACT`, before it is approved.
- **Record what happened as it happens:** a step skipped, an approval out of order, a grant lost or a skill not loaded goes in `EXCEPTIONS`; anything a gate defers goes in `CARRIED_ITEMS` with the gate it is due at, and that gate's card shows it until it is closed.
- **Who answered is recorded as it was.** When one person answers for several parts (project, steward, domain owner), record it with `--approved-for` and add an `EXCEPTIONS` row: segregation of duties is not shown until each named role confirms its part. Never write "signed by <role>" in EVIDENCE for a part that role did not answer.
- **Never close a carried item by reinterpreting the decision.** If what was built meets the intent another way (a role kept off a table instead of a column masked), leave the item open and put the choice on the next card.
- The TEST HARNESS and SCOPED banners appear on gate 01 only; the renderer shows them as chips on every card.

## Style rules (the renderer warns on each)

- **Word budget:** about 300 words per card. More goes in the details file.
- **Plain words first.** "You are approving" says it without ids. Every id on a card (DD-07, DQ-10, R22, A5b, E09, L-01, P09) must be defined in the run's documents; the renderer shows its meaning on hover and warns on any it cannot find. Never use an id as the only description of a choice.
- **Say it once.** A decision is written out in `design/design_decisions.md` (DD-nn; at gate 00, `framework_rationale.md` D-n), a parity difference in `design/parity_ledger.md` (L-nn), a quality rule in `analysis/dq_rules.yaml` (DQ-nn). The card's decision row is the short form; `source_to_target.md`, `data_model.md`, the report and EVIDENCE cite the id and never restate the decision or an earlier card.
- **Today, then proposed.** Every decision row says what the estate does today (by name) and what the target does instead (by name). A decision the user cannot place in the estate is not ready for the gate.
- **Every option has its consequence.** "a) one view: BI and RFB reports change their connection; b) one per schema: no report changes, three views to maintain".
- **Numbers, not adjectives,** and each number once: "1,434 = 1,434", not "exact match".
- **Only evidence a decision rests on** goes on the card, with why it matters. Object-exists and YAML-valid checks go in the details file.
- **Risks are real or absent:** something that could go wrong, and what would show it. Not a restatement of scope.
- **No claim about access** (who sees which rows) before the live per-role proof in section 05.

## 2. Render and show it

```
<PY> <SKILL>/scripts/render_gate.py --runspec <runspec> --gate-file <RUN>/gates/<NN>_<gate>.md
```

Open the HTML card (`open_browser`, `file://<RUN>/gates/<NN>_<gate>.html`). In chat, write what is being approved and the decisions in 3–5 plain lines (no bare ids); do not paste the card. Fix every WARN the renderer prints before asking.

## 3. Ask

`ask_user_question` with **Approve** / **Approve with edits** / **Reject**, the recommended option pre-selected. Where the card has decisions, ask them in the same call (at most 4 questions), each with its options. With more than 4 (parts plus decisions), split into calls by approver: first the project part with its decisions, then each domain and use-case part with theirs. Say in chat which call covers which part.

**Gates with parts** (00, 02, 03, 04: project, domain, use case; gate 02 also hydration when the estate file names a lake; `references/projects_and_change_control.md`, "Who signs which gate"): the card shows each part under its approver, and the call asks one approval question per part. The gate is approved only when every part is; record one decision whose note names each part and its answer (`--note "project: approved; domain: approved with edits DD-04; uc lq05: approved"`). A rejected part sends you back to that part only.

## 4. Record and continue

Only after the user answers:

```
<PY> <SKILL>/scripts/run_state.py approve --runspec <runspec> --gate <gate> \
  --decision APPROVED|APPROVED_WITH_EDITS|REJECTED --approved-for <role per part, e.g. CENTRAL_LEAD_ROLE,DOMAIN_OWNER_ROLE> \
  --note "<the user's words and decision ids>"
<PY> <SKILL>/scripts/run_state.py done --runspec <runspec> --section <NN>
<PY> <SKILL>/scripts/render_gate.py --runspec <runspec> --all
```

- **Approve:** go straight on to the next section in the same turn. Don't ask "continue?" and don't end the turn at a section boundary.
- **Never approve while a verifier result is NOT VERIFIED.** If a gate edit fixes the verifier's error, re-run the verifier (or the check it failed) before `run_state.py approve`.
- **Record calls run in order:** `approve`, then `done`, then `render_gate.py --all`, as three sequential calls; `done` refuses a gate that is not yet approved.
- **Approve with edits:** apply the edits, update the card, record, continue.
- **Reject:** go back to the step the reason points to. After 3 rejections of the same gate, stop and ask how to proceed.
- **Choices that change a record** (an audience column, contacts, a framework correction, a shared model's status): `run_state.py set --runspec <runspec> --key <a.b> --value <v> [--file framework] --note "gate <NN> <id>"`, never ad-hoc Python or a hand edit. Items in a named list are addressed by name: `--key shared_models.dim_account.status`. It logs the change in `<RUN>/record_changes.md`.
- **A later finding contradicts an approved gate** (e.g. a framework finding is wrong, or a build cannot implement an approved decision): say so plainly, put the correction on the next card as a decision, and apply it only after that gate. If it changes what an earlier approved gate agreed (a DD outcome, a shared BDP list), reopen that gate (`run_state.py reopen --runspec <runspec> --gate <gate> --note "<why>"`), revise its outputs, and take it again; a note on a later card is not enough.
