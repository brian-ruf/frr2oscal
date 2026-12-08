# FedRAMP CR26.v33 Schema Changes — Handoff for frr2oscal

Prepared 2026-12-04. Scope: changes to `fedramp-consolidated-rules.schema.json` and the data contract it implies. OSCAL output decisions are out of scope here.

## Versions compared

| Label | `info.version` | Source |
|---|---|---|
| Nov 2 release | `2026.11.02.01` | tag `2026.11.02.01` |
| Nov 14 draft | `2026.11.14.01` | branch `pwx-59-refactor-class-a` (commit ad95bbe) |
| Latest (v33) | `33` | `main`, commit 43e916b, tag `CR26.v33`, last_updated 2026-12-03 |

Release name is now `info.meta.baseline` + `.v` + `info.version` = `CR26.v33`.

## Compatibility (verified by running validation)

- v33 data fails the Nov 2 schema (2,229 errors; `meta` is unexpected).
- Nov 2 data fails the v33 schema (359 errors; `meta` is required).
- Each version validates cleanly against its own schema.
- Nov 14 draft to v33 schema differences are small (see last section). Most structural change landed in the Nov 14 draft.
- Action: pin the schema version your loader expects, and fail loudly on mismatch rather than coercing.

## Breaking vs. additive: required parser changes

Classification of each schema change by effect on a parser written for the Nov 2 schema. "Breaking" means the old code either rejects v33 data or silently produces wrong results. The code-impact column is an inference from the schema diffs, not from reading frr2oscal's source, so check it against the actual code.

### A. Breaking (code must change)

| # | Change | Failure mode in Nov 2 code | Required code change |
|---|---|---|---|
| 1 | `varies_by_class` entries are partial overrides; `oneOf` became `anyOf` | Silent wrong output. Old code likely reads `force`/`statement` only from a class entry, or only from the top level, and assumes one or the other. | Build an effective-rule resolver. For each rule and class: start from top-level fields, then replace each field present in `varies_by_class[c]` (whole-field replace, no merge). Use the resolved values everywhere. Never read `varies_by_class[c].force` directly. |
| 2 | A missing class entry now means "inherits" | Old code may treat a missing `b`/`c` as invalid, as "class not supported", or may raise a KeyError. | Replace `vbc[c]` with `vbc.get(c, {})`. Do not infer exclusion from absence. |
| 3 | Class membership now has three sources | Old code likely uses subset `applicability.classes` only. | Apply the order `varies_by_class[c].applicable` > subset `classes` > unspecified. Treat unspecified as a flagged "no class tag" state, not as all or none. |
| 4 | `info.version` is now a two-digit integer string (`"33"`), not `2026.11.02.01` | Old code that parses it as a date, splits on dots, sorts, or builds a release label breaks or mislabels. | Validate against `^[0-9]{2}$`. Build the release label as `info.meta.baseline + ".v" + info.version`. Stop deriving dates from the version. Use `info.last_updated` for dating (confirm the field name in your loader). |
| 5 | `info.meta` is required; `profiles` lists classes per path | Old code that hardcodes class lists per path (for example Class A is 20x-only) drifts out of sync. | Read `info.meta.profiles` (20x: a, b, c; rev5: b, c, d). Fail with a clear error if `meta` is missing, rather than defaulting. |
| 6 | CTL entries restructured: `classData.force` required; `varies_by_class` (b, c, d) and `assess_yearly_by_class` (b, c, d) required | Nov 2 CTL entries do not meet the v33 shape, and old code has no place to read baseline force or annual-assessment flags. | Add readers for per-class CTL force and the annual-assessment boolean. Normalize keys (`AC-02 (01)` to `AC-02-01`). The same code cannot read Nov 2 CTL data. |
| 7 | KSI class entries use `class_content`; `ksi_indicator_level` removed; KSI top-level `force` allowed; each class a–d must resolve | Old code that references the removed def or reads only per-class fields breaks. | Route KSIs through the same resolver as FRRs (items 1–2). Do not look for `applicable` on KSIs. Require that all of a–d resolve, and error if not. |
| 8 | Rule inventory changed (3 added, 5 removed vs Nov 2) | Hardcoded ID lists, such as the old `FRC-CLA-MFR/RFR/OFR/IVV` handling, or lookups of `CDS-UTC-AAD`, fail or emit stale output. | Remove special-casing for the removed IDs. Drive Class A requirements from the resolved data. `FRC-CLA-KSI` replaces the 7-KSI Class A list; its "3 required plus any 5 optional" selection is prose-only, so it still needs explicit handling. |
| 9 | Class labels stripped from statement prose (~30 rules) | Any code that infers class from prose, such as a regex on "Class B", loses its signal. | Use tags only. Remove prose-based class inference. |

### B. Loosened requirements (old data still valid, but old assumptions fail)

- `varies_by_class` no longer requires `b` and `c` (now `minProperties: 1`).
- Per-class entries no longer require `force` or `statement` (`minProperties: 1`).
- Code consequence: delete any assumption that every class entry is complete. This is the same fix as A1–A2.

### C. Additive (code can ignore, but should log rather than drop silently)

- Optional fields: `pain_timeframes`, `rev5_controls_list`, `notification[].note`, `timeframe_num_min`, `timeframe_num_max`, `following_information_bullets`, `schema`.
- KSI-level optional fields: `effective_date`, `following_information`, `note(s)`.
- `applicable` on FRR class entries is new, but its use is covered in A3.
- Ruleset tag value changes (FRC and MKT "other" to "core", REC "other" to "recognition") affect any code that switches on tag values.

### D. Cosmetic or residue

- `default_artifacts` is removed from data but still declared in the schema as optional. No code change needed, but do not require it.
- `class_key` enum is unchanged (`a, b, c, d, g`). Do not assume `g` appears in `info.meta.profiles`.

### Minimal change set (in order)

1. Add `resolve_rule(rule, cls)` implementing A1–A3. Replace all direct `varies_by_class` and top-level reads with it.
2. Add `load_info(data)` that enforces `meta` and the version pattern, and exposes `release_label` and `profiles` (A4–A5).
3. Branch CTL parsing on schema shape (A6). If you must also read Nov 2 files, select the reader by presence of `info.meta`.
4. Route KSIs through the resolver (A7).
5. Remove hardcoded rule IDs and prose-derived class logic (A8–A9).
6. Add the regression tests listed under "Suggested frr2oscal work items" below.

## Summary of schema changes (Nov 2 to v33)

Schema nodes grew from about 316 to 415. `$defs` went from 53 to 55.

- Removed def: `ksi_indicator_level`
- Added defs: `class_content`, `effective_rule_content`, `profile_classes`

### 1. `info`

| Item | Nov 2 | v33 |
|---|---|---|
| `info.required` | no `meta` | adds `meta` |
| `info.version` | free string (e.g. `2026.11.02.01`) | pattern `^[0-9]{2}$`, minLength 2 (e.g. `33`) |
| `info.meta` | absent | object; required: `baseline`, `generated`, `profiles`, `source` |
| `info.meta.profiles` | n/a | `{ "20x": ["a","b","c"], "rev5": ["b","c","d"] }` (arrays of `class_key`) |
| `default_artifacts` | in data | removed from data; still declared as optional in the schema's `info.properties` (residue) |

`info.meta.profiles` is the first machine-readable statement of which classes exist on which path. Use it instead of hardcoding "Class A is 20x-only".

Observed `info.meta` values: `generated: false`, `baseline: "CR26"`, `source: "https://github.com/FedRAMP/rules/blob/main/fedramp-consolidated-rules.json"`.

### 2. Inheritance model for `varies_by_class` (the change that most affects the resolver)

- `frr_requirement` and `ksi_indicator` changed from `oneOf` to `anyOf`. A rule may now carry a top-level `statement`/`force` and also a `varies_by_class` block. Previously these were mutually exclusive.
- `varies_by_class` no longer requires `b` and `c`. It now needs at least one entry (`minProperties: 1`).
- `frr_requirement_level` (per-class entry) no longer requires `force` and `statement` (`minProperties: 1`).
- Per the repo README/AGENTS/CHANGELOG (documented contract, not enforceable by JSON Schema alone):
  - Class entries are partial overrides.
  - A field you supply replaces the whole field. Arrays and objects are not merged.
  - A field you omit inherits from the top level.
  - A missing class entry means "inherits", not "excluded".
  - `force` is the primary force. A secondary force written inside a statement is conditional on the primary.
  - Rule-level type/path/actor adjustments are unsupported.
- Completeness is enforced by schema allOf/anyOf: every applicable FRR class and every KSI class A–D must resolve to an effective `statement` and `force`.

Resolver algorithm to implement for each rule and class `c`:

1. Start from the top-level fields (`statement`, `force`, `following_information`, `timeframe_*`, `artifacts`, and so on).
2. If `varies_by_class[c]` exists, replace each field it supplies, whole-field.
3. Decide class membership with the order: `varies_by_class[c].applicable` (if present) > subset `applicability.classes` > unspecified.
4. Treat an unspecified class as "no class tag", not as "all classes" and not as "excluded". Flag it.

### 3. `applicable` (new, FRR only)

- `frr_requirement_level.applicable` is a boolean in `varies_by_class.<c>`.
- `true` includes the class even if the subset's class list omits it. `false` excludes it even if the subset lists it.
- KSIs and CTLs do not accept `applicable`.
- v33 data has 23 `applicable` entries:
  - true: `CCM-OCR-AVL`, `CCM-OCR-NRD`, `CCM-OCR-LSI`, `CCM-OCR-RPS`, `CMU-CSO-UVM`, `CPO-CSO-OVR`, `CPO-CSO-MTD`, `IVV-CSX-AIA`, `MAS-CSO-IIR`
  - false: `CDS-CSO-PSM`, `FRC-APP-FIA`, `FRC-APP-USA`, `FRC-CCL-DCC`, `FRC-CCL-DNP`, `FRC-CSX-VVK`, `FRC-CSX-VVR`, `FRC-CSX-MAS`, `IEC-CSO-AIR`, `VDR-CSO-DFR`, `VDR-CSO-ADT`, `VDR-CSO-DAC`, `VDR-TFR-NMV`, `VDR-TFR-MVF`

### 4. New or moved fields

- `frr_requirement` (top level): `pain_timeframes`, `rev5_controls_list`, `notification[].note`
- `frr_requirement_level` (per class): `applicable`, `following_information_bullets`, `schema`, `timeframe_num_min`, `timeframe_num_max`
- `ksi_indicator` (top level): `force`, `effective_date`, `following_information`, `following_information_bullets`, `note`, `notes`, `pain_timeframes`, `rev5_controls_list`, `schema`, `timeframe_num_min`, `timeframe_num_max`
- KSI class entries now use the shared `class_content` def (replaces `ksi_indicator_level`).

### 5. CTL (`classData`)

- `classData` now requires `force` (enum MUST or MAY).
- Each CTL entry now requires `varies_by_class` with `b`, `c`, `d`, and `assess_yearly_by_class` with `b`, `c`, `d` booleans.
- Per changelog: `force` is MUST if the control is in the `FRC-CSF-BSL` list for that class, else MAY. `assess_yearly_by_class` is true if the control is in the `IVV-CSF-AIA` list. I did not verify the data against those lists.
- Source control `AC-02 (01)` maps to CTL key `AC-02-01`. Normalize keys accordingly.
- Changelog says CTL entries grew from 79 to 409. Unverified. My raw leaf count of the CTL section went from 83 to 2,537 (identical in Nov 14 and v33).

### 6. Class vocabulary

- `class_key` enum is `["a","b","c","d","g"]` in all three versions. The changelog's "added G" is not visible as a schema change.
- Do not assume `g` appears in profiles. `info.meta.profiles` lists only a–c (20x) and b–d (rev5).

## Nov 14 draft to v33 (schema only)

Four additions:

1. `info.meta` object, now required
2. `info.version` pattern `^[0-9]{2}$`
3. `profile_classes` def
4. `frr_requirement.notification[].note`

## Data-contract changes that follow from the schema (for tests)

These come from content diffs. They are included because they change what a tag-driven resolver produces.

- FRR count: 245 (Nov 2), 244 (Nov 14), 243 (v33).
- Added: `CDS-TRC-NAA`, `CDS-TRC-NDA`, `FRC-CLA-KSI`.
- Removed: `FRC-CLA-MFR`, `FRC-CLA-RFR`, `FRC-CLA-OFR`, `FRC-CLA-IVV`, `CDS-UTC-AAD`. Expect these IDs to disappear from any catalog or profile built from Nov 2.
- Ruleset tags: FRC and MKT changed "other" to "core". REC changed "other" to "recognition".
- Subsets with Class A added to `applicability.classes`: `AFC.CSO`, `AFC.FRP`, `CDS.CSO`, `CDS.UTC`, `IEC.CSO`, `IEC.FRP`, `SDR.CSO`, `VDR.CSO`, `VDR.TFR`. `FRC.CCL` is now types [Rev5, 20x], paths [Program, Agency], classes A–D. `MKT.IIP` went from classes [] to A–D.
- Rules with no class tag (neither subset class list nor `applicable`): 42 (Nov 14) to 36 (v33). Newly tagged: `FRC-CSX-MAS`, `FRC-CSX-VVK`, `FRC-CSX-VVR`, `MKT-IIP-AGU`, `MKT-IIP-DCP`, `MKT-IIP-DLA`.
- Effective class result changes, Nov 2 workbook to v33: 67 rules (all Class A except `VDR-TFR-MVX` Class D). Nov 14 draft to v33: 15 rules, all Class A.
- Class A effective force counts, resolver, any path: Nov 14 = MUST 90 / SHOULD 30 / MAY 13 / MUST NOT 9 / SHOULD NOT 3 / not applicable 99. v33 = MUST 90 / SHOULD 23 / MAY 8 / MUST NOT 9 / SHOULD NOT 3 / not applicable 110.
- Class-label wording was stripped from about 30 statements (for example, "Providers with Class B Certifications SHOULD..." became "Providers SHOULD..."). Do not parse class from prose.

## Suggested frr2oscal work items

1. Load `info.meta` and `info.version`. Reject unknown formats. Derive profile classes per path from `info.meta.profiles`.
2. Implement the partial-override resolver above. Replace any code that assumes `varies_by_class` entries are complete, or that `oneOf` makes top-level and per-class mutually exclusive.
3. Apply the membership order: `applicable` flag > subset classes > unspecified. Emit a warning for unspecified.
4. Handle the new fields (`pain_timeframes`, `rev5_controls_list`, `timeframe_num_min/max`, `following_information_bullets`, `schema`, `notification[].note`) or ignore them explicitly with a logged skip. Do not drop silently.
5. Read KSI top-level `force` and the class-level overrides through the same resolver. Do not look for `applicable` on KSIs or CTLs.
6. Read CTL `varies_by_class` and `assess_yearly_by_class` for b, c and d. Normalize `AC-02 (01)` to `AC-02-01`.
7. Remove references to `ksi_indicator_level` and `default_artifacts`.
8. Add regression tests: v33 effective Class A force counts above; the 23 `applicable` entries; removed rule IDs absent; added rule IDs present.

## Known gaps and caveats

- Not re-verified in this pass: v33 per-class KSI forces, CTL data against `FRC-CSF-BSL` and `IVV-CSF-AIA`, FRD glossary changes (the changelog says `FRD-MAS` was redefined), and the FRC and SDR `info.20x.effective` diffs.
- Tag-reliability scoring (P1, P2, C3, X, R1, K1, K2) has not been re-run on v33. Expected: C3 falls from 42 to 36 and the `MKT-IIP-*` rules improve. P2 (no path tag) and X (Class A on a rule also on the Rev5 path) are probably unchanged.
- KSI selection ("3 required plus any 5 optional" in `FRC-CLA-KSI`) is still prose-only, and KSIs still have no `affects` tag.
- `default_artifacts` is removed from the data but still declared in the schema, so a strict consumer may treat it as optional-and-absent.
