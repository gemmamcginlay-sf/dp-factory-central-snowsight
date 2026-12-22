# Rule placement decision tree

Apply to every harvested rule, in order. The first "yes" wins. Record in the rule catalogue the layer, the **folder** (`fdp/<source>`, `bdp/shared`, `bdp/<domain>`, `use_case/<domain>/<use case>`, `facade/<domain>`), the **owner** (central team, domain owner or use-case owner) and the answer path (`placement_reason`). Layers, owners and change control: `references/projects_and_change_control.md`.

0. **Does a shared BDP already implement it?** (the framework's `shared_models` with `status: built`)
   → **REUSE**: `ref()` the shared BDP; do not re-implement it. If the legacy rule differs from the shared BDP's, record it as a parity finding and keep one implementation.

1. **Does it fix how one source delivers?** (type cast, trim/case, date format, Y/N → 1/0 decode within one source, percent → decimal, a source's blank/NULL meaning, dedupe of duplicate deliveries, rejecting malformed rows, SCD2 close-off)
   → **FDP**, `models/fdp/<source>/`, central team.
2. **Does it combine sources, define an enterprise key or code list, hold true whoever asks (or is regulated or audited), or is it used by more than one domain?** (union of account sources, customer key across systems, which source wins for an attribute, one currency list, sign of a balance from a CR/DR flag, trading entity per account, regulatory flags such as CASS / safeguarding, FX rate at a date, the calendar)
   → **shared BDP**, `models/bdp/shared/`, central team; a regulated definition names its steward in `meta.steward`, who signs it off at the design gate.
3. **Is it a domain definition two reports must agree on?** (record-type routing, pool/limit semantics, defaulting rules, source-conditional rules, code-list exclusions, point-in-time joins to shared BDPs, FX conversion to the domain's reporting currency, hierarchy flattening, a domain-only entity such as a netting structure as of a date, the column row access uses)
   → **domain BDP**, `models/bdp/<domain>/`, domain owner, in the fact or the dimension it describes. Code lists become reference seeds with an owner, never literals.
4. **Does only one report or use case need it?** (a filter or threshold one report applies, a report's aggregation or layout, "shown until month end" for one report)
   → **UC**, `models/use_case/<domain>/<use case>/`, use-case owner. With no UC model in scope, a report-only aggregation or ratio is a **SEMANTIC** metric.
5. **Is it only there to match legacy output?** (report-code column names, legacy key concatenations, CHAR padding, legacy retention or purge, a known legacy defect)
   → **FACADE** (for testing), `models/facade/<domain>/`: rebuilt in a facade or in the parity test's `where` and column map, so the comparison is like for like. Soft rule: keep it out of the models reports read. A report that needs one wide row gets a use-case BDP.

Then: **is the object or column never used** (no reads in a full reporting cycle) or superseded? → **RETIRE** (evidence: usage KB).

**Rules that split.** A legacy rule that mixes concerns is split, and every part is placed on its own. Record the split in the rule catalogue (`R7a`, `R7b`) and on the design card. Typical splits:
- a scope filter: "open on the business date" → domain BDP (or shared BDP if every domain uses it); "still shown until month end" → UC;
- row access: the attribute (trading entity per account) → shared BDP; which attribute is the audience column → domain BDP; the policy → platform (section 05);
- a legacy defect: the corrected rule → BDP; the defect, for comparison → FACADE, with the difference recorded as a correction in the ledger.

**Promotion.** UC → domain BDP → shared BDP. If question 4 finds the same logic in a second use case, place it in the domain BDP. If question 3 finds a definition another domain already implements (rules catalogue or framework `bus_matrix`), place it in the shared BDP and add it to the project part of the design gate.

**Conflicts:** if the same rule has different implementations (e.g. an audience copy diverged), do not pick one. Record both with their consumers and raise them at the design gate with a proposed disposition (`preserve_legacy` per audience or `correct`).
