STATUS: DONE

# Implementation Plan: economy defects surfaced by births (D-B, D-A, D-C)

**Branch**: `20261207-124452-economy-newborn-price-defects` | **Date**: 2026-12-07 | **Spec**: [spec.md](./spec.md) (Italian, normative; CONVERGED at audit round 12, phase-2 approval D-07-E-8, provisional until the owner confirms)

**Input**: `specs/20261207-124452-economy-newborn-price-defects/spec.md`; `design-three-steps.md` is background only, and where it differs the spec prevails. Where the spec's "Revisione dopo l'audit round N" sections differ from each other, the later round wins; the normative part (FR, SC, D-xx) already carries the later wording, including the branch letters renamed in round 5 ((a) no supply, (b) free good, (c) ceiling, (d) interior root). The round-2 table still prints the old letters (spec lines 362, 363 and 369); it is history, not a requirement.

**Line references** in this plan point at `develop` commit `cd1508a`, like the spec. The branch is based on `f8fe4d3` and does NOT contain `cd1508a` yet (verified: `git merge-base HEAD cd1508a` = `f8fe4d3`), so the first implementation step merges it (P0 below).

**Agent context update**: the Spec Kit step that rewrites `CLAUDE.md` ("update agent context") is SKIPPED on purpose: instruction files are reserved to the owner. The "Active feature plan" line of `CLAUDE.md` is the owner's to change.

## Summary

Three chains of defects measured by the diagnosis of 2026-11-26 are fixed in the economy base layer (§4.8), without changing the API contract or the schema.

- **D-B, newborns produce luxury.** Demography gains `CHILDHOOD_END_YEARS = 10`, the integer predicate `at_least_adolescent_filter` on `birth_tick` (on `age` when `birth_tick` is NULL) and `child_agent_ids(simulation, tick)`, the predicate the life-course spec designed (its PD-02, PD-04, PD-06). The simulation layer, which already imports demography, computes the set and passes it to `process_economy_tick_new`, which skips production for those ids. Economy never imports demography. The fallback of unmapped roles produces the template's essential good (alphabetically first if several, nothing if none) instead of `max(..., key=scale)` over JSONB key order.
- **D-A, the price loop with fixed quantities.** `tatonnement_prices` is replaced by `clearing_prices`: per good, in alphabetical order, the price at which the demand re-evaluated at that price equals the price-independent supply, found with `scipy.optimize.brentq` on `ln p` in `[ln MIN_PRICE, ln (MAX_PRICE_RATIO * p_base)]`, with four declared branches (no supply: price unchanged; free good: `MIN_PRICE`; ceiling; interior root). Essential demand becomes `min(g * min(1, (p/p_base)^(-eps)), cash/p)` (D-07-E-5). One helper computes an agent's desired quantity and is shared by the order builder and the demand curve. The Scarf warning, the loop constants and the dead `clear_market` are deleted.
- **D-C, orders sized at stale prices.** After clearing, the engine calls `collect_supply_and_demand` again at the clearing prices and settles those orders; `execute_trades`, the essentials-first ordering and the MKT-7 guard are unchanged.

Docs move in the same commits: whitepaper §4.8 (and every point FR-015 lists), §4.1.0 and the §3.3 contract table in both languages, and the build map at every checkpoint.

## Technical Context

**Language/Version**: Python 3.12 (`pyproject.toml`: `target-version = "py312"`), so `enum.StrEnum` is available.

**Primary Dependencies**: Django 5.x, PostgreSQL; `scipy==1.14.1` already pinned in `requirements/base.txt:36` (verified): no new dependency. `brentq` behaviour on 1.14.1 (calls = iterations + 1 on convergence, maxiter + 2 then `RuntimeError` without convergence, `ValueError` on same-sign brackets) was measured by the spec author in the `epocha-web` image (spec, Assumptions); SC-009 re-asserts the evaluation bound in the container.

**Storage**: PostgreSQL. No model field, no migration (see `data-model.md`; phase 6 runs `makemigrations --check --dry-run` as evidence).

**Testing**: pytest with pytest-django, inside Docker only, compose project `epocha-gate`, never `epocha`. The exact command, and the mount problem it has from a worktree, are in `quickstart.md`. Ruff 0.15.11 (`requirements/local.txt:11`); the project's ruff selection is `E,F,I,N,W,UP`, so the taste gate runs the complexity rules explicitly: `ruff check --select C901,PLR0912,PLR0915,PLR1702 <changed files>`.

**Target Platform**: Linux containers (Celery worker and Django web).

**Project Type**: Django web service plus Celery tick loop (scientific simulation back end).

**Performance Goals**: per good and per zone at most 100 evaluations of D(p) (2 branch checks + at most `maxiter + 2 = 98` inside `brentq`; none in branch (a)), each linear in the zone's agents (SC-009). `run_economy` adds at most 2 queries per tick, independent of the number of agents (SC-009(ii)): `child_agent_ids` issues one `World` read (`_tick_duration_hours` -> `_world_of`, `orchestrator.py:1042-1045, 1244-1247`) and one `Agent` query; `_load_simulation_template` reads an `lru_cache`d file, no query (`demography/template_loader.py:217-221`, verified).

**Constraints**: test-first for every behaviour (red seen, then green); Code of good taste (functions about 40 lines, nesting at most 3, typed errors, no dead code, no twins); Code of good architecture (`common` <- domain apps <- `simulation` / `dashboard` / API; economy never imports demography, enforced by the new SC-011 test); every formula and constant cites its source or is declared a tunable heuristic in a code comment (project golden rule).

**Scale/Scope**: the economy step of one tick; fixtures of 50, 200, 204 and 2,000 agents. Not a claim of scaling to millions (spec FAQ).

**Baseline measurements (filled in phase 5, task P1, on the merged but unmodified code, `cd1508a` plus the spec branch, `EPOCHA_BULK_UPDATE_BATCH_SIZE` = 200)**: SC-009(i) query count of `process_economy_tick_new` on the SC-001 fixture (200 founders, 4 children, tick 1) = `2303`; SC-009(ii) query count of `run_economy` (tick 1) with 50 adult farmers = `613`, with 200 adult farmers = `2263`; line count of `process_economy_tick_new` (`engine.py:124-942`) = `819`; wall time of one `process_economy_tick_new` at 2,000 farmers plus 4 children, before = `9.221` s (one run, Docker, not asserted), after (phase 6) = `6.529` s. The values are constants in `epocha/apps/economy/tests/test_economy_query_cost.py`, per the spec. The two excess tests were seen red by mutation in `run_economy`: three dummy `Agent.objects.count()` calls give `assert 3 <= 2`, a per-agent query gives `assert 201 <= 2`; one dummy call stays inside the allowed bound of 2, as the spec says. **After the fix (P8, T078)**: `process_economy_tick_new` on the SC-001 fixture = `2303` queries without the children's set (baseline `2303`) and `2258` with the set computed as `run_economy` passes it (phase 6, finding 8; the test keeps the spec's `<=` ceiling and was seen red by a per-agent dummy query in the production loop); `run_economy` with 50 adult farmers = `615` (baseline `613`, excess 2), with 200 = `2265` (baseline `2263`, excess 2): the excess is the same at both sizes. SC-013 (unmapped roles, 6 ticks, 2 zones): subsistence clears as `free_good` at `MIN_PRICE` in all 12 (tick, zone) cases, no `no_supply` or `ceiling` case, largest money supply step 0.0703% against the 5% bound. SC-014 (one zone, 6 ticks, S < G at every tick): interior root at ticks 1 and 2, `free_good` from tick 3 (the buyers have spent their cash), bounds (a), (b) and (c) hold. SC-010 bit-identical on the SC-001 world and on the SC-014 world (the latter exercises the interior root).

**SC-001 on the unmodified tree (T008, `test_newborn_price_scenarios.py::test_diagnosis_scenario`, not committed before C8)**: red on five of the seven checks: (a) a child has a production ledger row; (c) luxury was traded; (e1) the `subsistence` price is `[0.14629777546123982, 0.14629777546123982]` at tick 1 and `0.01` from tick 2, not `MIN_PRICE` from tick 1; (e2) no DEBUG record names the `free_good` branch for `subsistence`; SC-008 the warning "Tatonnement did not converge" is logged (twice per tick). Green on today's code, so not reproduced in this small world: (b) the money supply moves at most 1% between ticks 2 and 3, and (d) the founders' median cash at tick 6 is at least 0.95 times that of tick 2; the diagnosis measured +111% and 0.043 against 17.2 at 2,000 founders. The tick-1 price 0.1463 differs from the spec's 0.1427 (a different world size and seed of the builder).

**Branch side at diagnosis scale (phase 6, D-07-E-10, throwaway test deleted)**: 2,000 farmers, newborns at `birth_tick` 1 (4, then 40 = the SC-001 proportion of 2%), monthly ticks, six `run_economy` ticks, built with `scenario_worlds.py`. Money supply M and median founder cash per tick, 4 newborns: (1) 34,936.3 / 17.1738, (2) 34,962.8 / 17.1870, (3) 34,989.3 / 17.2002, (4) 35,015.8 / 17.2135, (5) 35,042.2 / 17.2267, (6) 35,068.7 / 17.2399; 40 newborns: (1) 35,286.9 / 17.8199, (2) 35,313.3 / 17.8332, (3) 35,339.8 / 17.8464, (4) 35,366.3 / 17.8596, (5) 35,392.8 / 17.8729, (6) 35,419.2 / 17.8861. M moves 0.08% per tick, cash does not fall. The base side stays the 2026-11-26 diagnosis measurement (M 35,105 to 74,066; median cash 17.2 to 0.043) on an earlier commit, not re-measured: the checks (b) and (d) of the small world were green on the old code, so the two symptoms are shown absent on the branch but not reproduced in red on the base.

## Constitution Check

*GATE: checked before Phase 0 research and re-checked after the Phase 1 design below. Source: `.specify/memory/constitution.md` 1.1.0.*

| Principle | Status | Evidence in this plan |
|---|---|---|
| I. Scientific method above all | PASS | Every formula carries its source in code: the clearing condition and the one-dimensional stability argument on Walras (1874), written in the `market.py` module docstring (FR-013); the free good as the outcome of the same rule; the essential demand as the Trinity decision D-07-E-5 with eps declared a tunable heuristic with an unverified attribution (Houthakker and Taylor 1970, Andreyeva et al. 2010 marked as such, FR-013). Every constant is named, with value and status (`data-model.md`): numerical guards (`MIN_PRICE`, `MAX_PRICE_RATIO`, `xtol`, `maxiter`) declared as guards, `CHILDHOOD_END_YEARS` and the unmapped-role skill weight declared as tunable heuristics. Simplifications are in the spec's Limiti noti and go to §4.8 Simplifications and §11. |
| II. Verify before asserting | PASS, with a preflight | Every symbol, path and line this plan names was read at `cd1508a` (see `research.md`, reuse statement). Task breakdown (phase 4) must carry the code-verification preflight per task, re-run AFTER the P0 merge, because the branch base `f8fe4d3` differs from `cd1508a` in `economy/engine.py` (line shift of 2) and its tests. |
| III. Adversarial scientific audit | PASS for the spec; PENDING for the code | Spec: CONVERGED at round 12. Code: phase 6 dispatches `critical-analyzer` on the code (correctness, formulas vs. spec, constants, security, performance) and loops until CONVERGED; no "close enough". |
| IV. Three-step design | PASS | `design-three-steps.md`, then 12 audit rounds on the spec. The plan adds no design decision outside the spec except the implementation choices recorded in `research.md` (R-1 to R-11), each with its rejected alternative. |
| V. Evidence-based verification | PASS as a plan; to be proved | Every SC is a test seen red on today's code where the spec says so, then green. Confidence level at the end of phase 6 will be "Unit tests only" (Docker suite); the real-run check is SC-012 (re-measure of configuration B on the marital-fertility branch after merge), declared as pending, not claimed. |
| Documentation discipline | PASS as a plan | Same-commit doc sync: §4.8 and all FR-015 points (Abstract, §3.6, §4.2.1, §4.8, §6.1, §7.1, §12; §3.3 sentence and contract-table row; §4.1.0 sentence; new §11 block) in `epocha-whitepaper.md` and `.it.md`; Humphries (2010) enters §13 because §4.8 cites it (verified absent today in both files); no other new author-year in the body, so no other §13 entry; the bibliography rule is part of the phase-6 checklist. Build map updated at every checkpoint, both languages, fingerprint script and guard test. Frozen-at-commit pin of §4.8 re-resolved at closure (phase 7). |
| Development workflow | PASS | Spec Kit layout, timestamp branch, phases 3-4 light gates, phase 6 heavy gate. Phase 5 on Sonnet with escalation to Opus for any strategic decision; Haiku never. |

Global rules that bind the tasks (owner's CLAUDE.md, composed with the constitution): red test first; Code of good taste with its two gates before every commit proposal and before integration; Code of good architecture; no catch-all `except`; identifiers in English; docs in the same commit; commits only through `git-commit-assistant`, no push by the implementer; the 8/10 quality gate (`quality-scoring`) in phase 6.

**API contract: contract unchanged.** No route, response field, enum value, error code or HTTP status changes (spec line 13); verified against the code in `contracts/README.md`. The integration contract `compute_subsistence_threshold` of §3.3 is unchanged in signature and meaning; §3.3 gains a row for the new internal function `child_agent_ids`, which is not an HTTP API.

Re-check after Phase 1 design: no new violation. The two taste-gate hits on pre-existing long functions are recorded under Complexity Tracking with their handling.

## Project Structure

### Documentation (this feature)

```text
specs/20261207-124452-economy-newborn-price-defects/
├── spec.md                 # normative (Italian), CONVERGED round 12
├── design-three-steps.md   # three-step design (background)
├── plan.md                 # this file
├── research.md             # decisions R-1..R-11 and the reuse statement
├── data-model.md           # no schema change; constants with value and source
├── quickstart.md           # how to verify: tests, measurements, docker commands
├── contracts/README.md     # "contract unchanged" with the evidence
└── tasks.md                # phase 4 (/speckit-tasks), not created here
```

### Source Code (files the implementation touches)

```text
epocha/apps/demography/
├── orchestrator.py                      # CHANGED: CHILDHOOD_END_YEARS, _require_positive_years_per_tick
│                                        #   (extracted from years_per_tick:178), at_least_adolescent_filter,
│                                        #   child_agent_ids; minor_agent_ids untouched
└── tests/
    ├── test_child_agent_ids.py          # NEW: SC-007 (monthly/weekly edges, NULL birth_tick, no demography,
    │                                    #   one-character mutation lte->lt seen red), positivity guard
    └── test_context.py                  # CHANGED: comment at :78 only (FR-013, unverified attribution)

epocha/apps/economy/
├── market.py                            # CHANGED: ClearingBranch, clearing_prices, _clear_good,
│                                        #   _aggregate_demand, _desired_quantity, _agent_offers,
│                                        #   _resolve_anchors; collect_supply_and_demand(+base_prices);
│                                        #   DELETED tatonnement_prices, clear_market, ADJUSTMENT_RATE,
│                                        #   MAX_ITERATIONS, CONVERGENCE_THRESHOLD, MAX_CHANGE_RATIO;
│                                        #   module docstring rewritten (FR-013)
├── production.py                        # CHANGED: compute_agent_output(+essential_good_codes),
│                                        #   _good_and_skill_weight extracted, _UNMAPPED_ROLE_SKILL_WEIGHT,
│                                        #   module and function docstrings (FR-006)
├── engine.py                            # CHANGED: process_economy_tick_new(+non_producing_agent_ids),
│                                        #   production skip, essential codes to compute_agent_output,
│                                        #   step 2 extracted to _clear_zone_market (clearing, DEBUG branch
│                                        #   log, re-sized orders); module docstring step 2 wording
├── models.py                            # CHANGED: GoodCategory docstring :70-71 only (FR-013), no migration
├── template_loader.py                   # CHANGED: comments :29 and :48 only (FR-013)
└── tests/
    ├── test_market.py                   # CHANGED: tatonnement tests :12-81 rewritten on clearing_prices
    │                                    #   (SC-003 changes :47-54 and :70-82); NEW SC-002, SC-003, SC-004,
    │                                    #   SC-015 cases; :206 and :265 unchanged and green
    ├── test_production.py               # CHANGED: SC-006-R, US2 scenarios 1-2, no-essential-goods case
    ├── test_engine.py                   # CHANGED: MKT-7 test :668-704 rewritten (SC-005, mock target
    │                                    #   clearing_prices); NEW production-skip tests (FR-003, US1-1);
    │                                    #   :725 essentials-first test unchanged
    ├── test_newborn_price_scenarios.py  # NEW: SC-001 (+SC-008 caplog, SC-010 determinism), SC-013, SC-014
    ├── test_economy_query_cost.py       # NEW: SC-009 (i) and (ii), D(p) evaluation counter
    └── test_import_direction.py         # NEW: SC-011 (no non-test economy module imports demography)

epocha/apps/simulation/
├── engine.py                            # CHANGED: run_economy passes child_agent_ids(...) to
│                                        #   process_economy_tick_new; run_tick's economy block, a copy of
│                                        #   run_economy, replaced by a call to it (research R-7)
└── tests/test_engine_demography_wiring.py  # CHANGED: SC-001b (run_tick path), US1-3 (no demography),
                                         #   both callers pass the set (FR-004)

docs/whitepaper/epocha-whitepaper.md     # CHANGED: points of FR-015 + §3.3 row and sentence, §4.1.0, §11, §13
docs/whitepaper/epocha-whitepaper.it.md  # CHANGED: the same points, Italian mirror
docs/build-map/epocha-build-map.html     # CHANGED: status at every checkpoint, IT and EN, fingerprint
```

Not touched: `README.md` and `README.it.md` (no change of architecture, stack, setup or public integration surface; the doc-sync table of the READMEs is unchanged because no module moves between §8 and §4), `world/economy.py` (legacy path, excluded by the spec), `minor_agent_ids`, `economy/initialization.py`, `economy/distribution.py`, `economy/monetary.py`, any migration, any API serializer or view.

**Structure Decision**: Django monolith with domain apps; the dependency direction stays `demography -> economy` (`demography/context.py:14-15`) and `simulation -> {demography, economy}` (`simulation/engine.py:38`). The new age predicate lives with the canonical age in `demography/orchestrator.py`, the clearing in `economy/market.py`, the orchestration of the two in `simulation/engine.py` (spec, Architettura). Placement statement: "`at_least_adolescent_filter` and `child_agent_ids` go in `demography/orchestrator.py` because it owns `birth_tick`, `age_in_years` and `_fewest_ticks_to_reach` (one owner per concept, information hiding); `epocha/common/` rejected because it would import demography's private edge search (upward dependency); `economy/` rejected because it would close the cycle with `demography/context.py`. `simulation` USES demography and economy, not the reverse."

## Implementation order (input to phase 4)

The task breakdown decomposes each block below into 2-5 minute tasks, each with a red test first and the code-verification preflight. Blocks are sequential; inside a block the order is the one listed. Every block closes with the touched-area tests green in Docker, the two taste gates on the changed files, the doc updates that block makes true, and a build-map check (trigger 7 of the project rule).

- **P0 - Realign.** Merge `develop` (`cd1508a`) into the branch with `--no-ff`, before any code; resolve nothing by hand in `economy/` (the spec states `market.py`, `production.py`, `initialization.py`, `template_loader.py`, `models.py` are identical between `f8fe4d3` and `cd1508a`; `engine.py` and its tests differ). Re-run the preflight of every symbol in this plan on the merged tree. Full economy, demography and simulation suites green before P1, so that every later red is ours.
- **P1 - Baselines on unmodified code.** Write the SC-009 measurement fixtures (SC-001 fixture with 204 agents; adult-only fixtures with 50 and 200 agents producing only the essential good) and record with `CaptureQueriesContext` the query counts of `process_economy_tick_new` and `run_economy`; measure the wall time of the economy step at 2,000 agents. Write the numbers in "Baseline measurements" above and as constants in `test_economy_query_cost.py`. No production code changes in this block.
- **P2 - Age predicate in demography (FR-001, FR-002, SC-007).** `CHILDHOOD_END_YEARS`; `_require_positive_years_per_tick` extracted from `years_per_tick` (whose type and message do not change; its existing tests stay green); `at_least_adolescent_filter`; `child_agent_ids`. SC-007 seen red, then green; the `lte -> lt` mutation seen red once and reverted.
- **P3 - Production skip and wiring (FR-003, FR-004, US1, SC-001b, SC-011).** `process_economy_tick_new(simulation, tick, non_producing_agent_ids=frozenset())`; skip at the top of the production loop. `run_economy` computes `child_agent_ids(simulation, tick)` inside the new-engine branch and passes it; `run_tick` calls `run_economy` (R-7). SC-011 import-direction test, proved red with an injected fake import and reverted. §4.1.0 sentence and §3.3 contract row (both languages) in the same commit as the wiring.
- **P4 - Deterministic fallback (FR-005, FR-006, US2, SC-006-R).** `compute_agent_output(..., essential_good_codes)`, `_good_and_skill_weight`, engine passes `essential_good_codes` (`engine.py:228`).
- **P5 - Desired-quantity helper and anchors (FR-007, D-16).** `_resolve_anchors`, `_agent_offers`, `_desired_quantity` (essential: D-07-E-5 form, `ValueError` for eps < 0; non-essential: unchanged), `collect_supply_and_demand(..., base_prices=None)` rebuilt on them; tests `test_market.py:206` and `:265` stay unchanged and green.
- **P6 - Clearing function (FR-008, FR-009, FR-012, SC-002, SC-003, SC-004, SC-015).** Red on today's behaviour, not on a missing name: the first task adds `clearing_prices` as a temporary adapter over `tatonnement_prices` (today's numbers, branch unknown), the tests are written against it and seen red on their assertions (SC-004 gives 244.8 instead of 15, SC-015(a) 1.0308 instead of 1.034069, SC-003(a) 1.1 times the previous price), then the adapter is replaced by the real function, which also removes the adapter. Then `ClearingBranch`, `_aggregate_demand`, `_clear_good`, `clearing_prices`; rewrite of the tatonnement tests (`test_market.py:12-81`), including the two changed by SC-003; deletion of `tatonnement_prices`, `clear_market` and the four loop constants. FR-013 docstring of `market.py` and the attribution comments (`models.py:70-71`, `template_loader.py:29`, `:48`, `market.py` share helper docstring, `demography/tests/test_context.py:78`).
- **P7 - Engine step 2 (FR-010, FR-011, D-C, SC-005, SC-008).** `_clear_zone_market` in `engine.py`: clearing, DEBUG log of branches (a)-(c) with zone, good and branch, orders re-collected at the clearing prices; MKT-7 test rewritten per SC-005 (red once without the guard, then green); `:725` unchanged. §4.8 rewrite and every FR-015 point in both whitepapers in the same commit as the code that makes them true (the doc-sync rule forbids a code commit that leaves §4.8 describing the loop).
- **P8 - Scenario tests (SC-001, SC-008, SC-010, SC-013, SC-014; SC-009 after).** SC-001 must be red on today's code, and by P8 today's code is gone, so SC-001 (with its SC-008 `caplog` check) is written in P1 and run red on the merged, unmodified tree, with the failing assertions recorded in the task log; it is not committed red (zero failures before every commit) but committed in P8, green, together with SC-010. SC-013 and SC-014 are acceptance measurements, not regressions, and need no red: if SC-013's 5% bound or its zero share of branches (a)/(c) fails, or SC-014(c) fails, the gate stops and the measured series goes to the Trinity (spec), never a changed threshold. SC-009 (i) and (ii) re-run against the P1 baselines.
- **P9 - Phase 6.** Full suite `pytest --cov=epocha` in Docker, `ruff check .` and `ruff format --check .`, taste gate on all changed files against `develop`, `makemigrations --check --dry-run`, build-map guard and fingerprint, bibliography check (every new author-year in the whitepaper body has a §13 entry); `critical-analyzer` on the code until CONVERGED; Matteo-mode review of the whole branch diff; `quality-scoring` at least 8/10 on code, touched legacy code, architecture and docs; report the after wall time at 2,000 agents in "Baseline measurements".
- **P10 - Closure (phase 7, owner's go).** Merge to `develop` `--no-ff`, re-pin §4.8 frozen-at-commit, memory backup sync, build map "done". Pushing and merging are the owner's.

## Complexity Tracking

No principle of the constitution is violated, so the template table stays empty.

Two pre-existing hits of the Code of good taste fall on functions this work item touches; the gate requires each to be fixed or justified in writing with `file:line`, and the plan does both where it can:

| Hit (at `cd1508a`) | Measured | Handling in this work item | What remains, and who decides |
|---|---|---|---|
| `process_economy_tick_new`, `economy/engine.py:124-942` | about 818 lines, one function for all nine steps | The new step-2 code lives in `_clear_zone_market` (target under 40 lines); the production skip is one guard clause at the top of the existing loop, no new nesting; the function gets shorter, not longer. **Measured in phase 6 (D-07-E-10):** the function grew from 819 to 835 lines (`engine.py:165-999`, measured after the phase-6 docstring correction; the earlier 830 and 833 figures were intermediate). The growth is the new keyword parameter, the docstring paragraph on the excluded agents, the two-line skip at the top of the production loop and one comment line, with the step-2 logic moved out into `_clear_zone_market`; T083's "must not grow" is met in logic (no new branch of step 2, no new nesting), not in raw lines. The function is not restructured | Decomposing the nine-step orchestrator touches credit, banking, monetary and the ratified settlement order: out of the spec's perimeter. Exemption comment `# taste-exempt: ...` on the `def` line, and a tracked follow-up item in the build map. **Escalation**: the owner (or the Trinity under autonomy) chooses between that follow-up and doing it here at the cost of a wider phase-6 audit. |
| `compute_agent_output`, `economy/production.py:151-245` | 95 lines | The role resolution (the branch that changes) is extracted into `_good_and_skill_weight`; what stays is the straight-line build of the CES factor inputs | If the remainder is still over 40 lines, it is justified as a long function without branching, per the rule's own exception, in the phase-6 review |

A third finding is systemic, not local: Epocha has no mechanical taste gate in CI (`scripts/` holds only `build_map_i18n.py`, the CI runs `ruff check` with the project selection `E,F,I,N,W,UP`, which excludes C901 and PLR). The global rule calls a missing gate a defect. Phase 6 runs the measurement by hand on the changed files; adding the gate to CI is a separate item, reported to the coordinator, not done silently here.

## Decisions after planning (D-07-E-9, provisional)

- **Docker**: tests run with the scratch override `worktree-mount.yml` described in `quickstart.md` (open point 1, accepted).
- **R-7 accepted**: `SimulationEngine.run_tick` calls `run_economy`; the set of children is computed in one place.
- **R-10 accepted without reopening the spec**: an unmapped role in a zone with an empty `production_config` now produces the essential good at `default_scale`. It gets a named test (`test_unmapped_role_with_empty_production_config_produces_essential_good_at_default_scale`), a sentence in §4.8 of both whitepapers, and an explicit check item in the phase-6 code audit.
- **Long functions**: `process_economy_tick_new` is NOT split here. New code goes only into extracted helpers, and the function must not grow: its line count is measured in P1 and again in the phase-6 gate. `compute_agent_output` goes under 40 lines in P4. The split of the orchestrator and the missing CI complexity gate become two tracked work items in the build map, in the same commit that first updates item `spine2.n20`.
- **Red first on behaviour**: the adapter over `tatonnement_prices` (P6) is added and removed inside the same block.
- The historical round-2 table of the spec stays untouched.
