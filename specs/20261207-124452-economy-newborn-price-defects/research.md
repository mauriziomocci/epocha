# Research: economy defects surfaced by births

Phase 0 of `/speckit-plan`. The spec (`spec.md`) settles the model; this file settles the implementation choices the spec leaves open, each as Decision / Rationale / Alternatives. Line numbers point at `develop` commit `cd1508a`, read with `git show cd1508a:<path>`.

## Reuse statement

Searched `epocha/apps/demography/orchestrator.py`, `epocha/apps/economy/{market,production,engine,initialization,models,template_loader}.py`, `epocha/apps/simulation/engine.py`, the economy and demography test packages, and `git grep` over `epocha/` for root finders (`brentq|bisect|root_scalar|from scipy`), for every symbol the change deletes or renames, and for import-direction guards (`importlinter|ast.parse|ImportFrom`).

| Need | Found | Decision |
|---|---|---|
| Elapsed ticks at which an age is reached, integer, consistent with the age reader | `_fewest_ticks_to_reach` (`demography/orchestrator.py:1095`), built on `_years_elapsed` (`:520`) and `_corrected_edge` (`:1115`) | reuse as is: the edge of `at_least_adolescent_filter` |
| Integer SQL bound on `birth_tick`, never a float left to the ORM | `_fertile_window_filter` (`:1047-1081`) | follow its pattern; do not change it |
| Tick length and acceleration of a simulation | `_tick_duration_hours` (`:1042`), `_age_clock` (`:530`), `_load_simulation_template` (`:1140`, file read through `lru_cache`, `demography/template_loader.py:217-221`, no query) | reuse in `child_agent_ids` |
| Clock positivity check, NaN included | inline in `years_per_tick` (`:178`, `if not dt > 0.0`) raising `NonPositiveTickError` (`:140`) | extract into `_require_positive_years_per_tick` (PD-04 name); `years_per_tick` calls it, so there is one check, not two |
| A set of "too young" ids for the tick loop | `minor_agent_ids` (`:600`) | NOT reused: float `age_in_years` against `adulthood_age`, returns empty without demography (D-01, D-02); left untouched |
| Price-independent supply and price-dependent wants per agent | `collect_supply_and_demand` (`economy/market.py:218-331`) | reuse for the orders at the clearing price (FR-010); split its body into `_agent_offers` and `_desired_quantity`, which the demand curve shares (FR-007: one helper) |
| Discretionary budget split | `_discretionary_budget_shares` (`market.py:180-215`) | reuse unchanged |
| Rationing and matching | `execute_trades` (`market.py:334-427`) | reuse unchanged |
| Essential goods of the tick | `essential_good_codes` (`economy/engine.py:228`) | reuse: passed to `compute_agent_output` |
| Price anchors | `template_base_prices` (`engine.py:355`) and the `(base_prices or initial_prices).get(good, 1.0)` rule of `tatonnement_prices` (`market.py:120`) | reuse the values; the fallback rule moves into one function, `_resolve_anchors` |
| Elasticity per good | `good_dicts` (`engine.py:339-346`) already carry `price_elasticity` | reuse; no new field |
| Root finder | `scipy==1.14.1` (`requirements/base.txt:36`); a hand-written bisection in `demography/clark_calibration.py:55-280` | use `scipy.optimize.brentq`; the bisection is private to a demography calibration and economy must not import demography |
| Import-direction guard | none (only `ast` use is the formula whitelist in `demography/inheritance.py`) | build new: `economy/tests/test_import_direction.py` (SC-011) |
| Economy call from the sequential engine | `SimulationEngine.run_tick` (`simulation/engine.py:486-503`) repeats `run_economy` (`:394-412`) line for line | delete the copy: `run_tick` calls `run_economy` (R-7) |

Callers of what changes, verified with `git grep` at `cd1508a`: `tatonnement_prices` is imported only by `economy/engine.py:71,356`, `market.py:444` (`clear_market`) and `economy/tests/test_market.py:12-81`, mocked in `economy/tests/test_engine.py:690`; `clear_market` has no caller in `epocha/` or `config/`; `ADJUSTMENT_RATE`, `MAX_CHANGE_RATIO`, `CONVERGENCE_THRESHOLD` and the market's `MAX_ITERATIONS` are read only inside `market.py` (the `MAX_ITERATIONS` of `demography/truncated_moments.py` is a distinct constant); `compute_agent_output` is called only at `economy/engine.py:259` (no test calls it today: `test_production.py:8` imports only `ces_production`); `process_economy_tick_new` is called only at `simulation/engine.py:408` and `:500`. Outside `market.py`, only `demography/context.py:14` and `demography/tests/test_context.py:75` import from it, and only `SUBSISTENCE_NEED_PER_AGENT`, which stays.

## R-1 Root finder: `scipy.optimize.brentq` on ln p

**Decision**: per good, `brentq(f, ln MIN_PRICE, ln ceiling, xtol=1e-9, maxiter=96)` with `f(x) = D(e^x) - S`, `rtol` and `disp` left at their defaults (so non-convergence raises), price `e^x`. The two bounds and the two solver settings are named module constants (`_CLEARING_XTOL_LN_PRICE = 1e-9`, `_CLEARING_MAXITER = 96`), declared numerical guards.

**Rationale**: the bracket spans four orders of magnitude (0.01 to 100 * p_base); on ln p a fixed `xtol` is a relative error on the price (about 1e-9), the scale the spec's tolerances are written in (SC-002 1e-6, SC-014 and SC-015 1e-8). `brentq` needs only a sign change, which the branch checks guarantee, converges superlinearly, and makes the evaluation budget a construction (at most `maxiter + 2` calls, measured on 1.14.1 by the spec author). D(p) has kinks (cash cap, lacuna cap, 5-unit cap, 0.01 threshold), so derivative-based methods are out. `ValueError` and `RuntimeError` propagate (FR-011): with (b) and (c) excluded they signal a defect.

**Alternatives**: hand-written bisection (rejected by the spec, a second implementation of a library function); Newton or secant (need a derivative or smoothness the demand does not have); `brentq` on p (an absolute `xtol` is either too loose at `MIN_PRICE` or too tight at the ceiling); `root_scalar(method="brentq")` (same algorithm behind one more layer); a tatonnement that re-evaluates demand (about 77 iterations from 10% to 1%, a rate parameter without a source; spec D-04).

## R-2 The four branches, in order, and their type

**Decision**: `clearing_prices` returns `(prices, branches)` where `branches[good]` is a `ClearingBranch(StrEnum)`: `NO_SUPPLY` (a), `FREE_GOOD` (b), `CEILING` (c), `INTERIOR_ROOT` (d). `_clear_good` applies them in the spec order: (a) `S < EPSILON` returns the previous price before any evaluation of D; (b) `f(ln MIN_PRICE) <= 0` returns `MIN_PRICE` exactly; (c) `f(ln ceiling) >= 0` returns the ceiling exactly; (d) `brentq`. Branches (b) and (c) evaluate the same `f` at the same `x` that `brentq` will receive as bounds, not `D(MIN_PRICE)`, because `e^(ln 0.01)` is not 0.01 in floating point (spec FR-008).

**Rationale**: a typed value lets the tests assert the branch (SC-003) and the engine log it (FR-011) without parsing text; `StrEnum` makes the log line and the `caplog` assertion readable (`free_good`). It replaces the `converged` boolean, which the engine already ignores (`engine.py:356`: bound, never read).

**Alternatives**: bare string literals (typos pass silently); keep `converged` (says nothing about which outcome); raise on (a)-(c) (they are model outcomes, not anomalies).

## R-3 Which goods are cleared

**Decision**: the goods of `current_prices`, in `sorted()` order, exactly the domain `tatonnement_prices` iterates today (`market.py:103`, `goods = list(prices.keys())`), now sorted for FR-014. `initialize_economy` writes a price for every good of the template (`economy/initialization.py:131,159`), so in practice every good is cleared.

**Rationale**: no behaviour change outside the spec. A good with supply but no price entry is not priced today and `execute_trades` falls back to price 1.0 (`market.py:374`); that path is unreachable after initialization and stays as is.

**Alternatives**: clear the union of goods with supply or demand (changes which goods get a price, not asked for).

## R-4 One desired-quantity helper, one demand evaluation point

**Decision**: in `market.py`:

- `_resolve_anchors(codes, current_prices, base_prices) -> dict[str, float]`: base price if present, else the start-of-tick price, else 1.0, the MKT-6 rule of `market.py:120`, in one place for both callers (FR-007, FR-008).
- `_agent_offers(inv, essential_codes) -> dict[str, float]`: today's supply rule (`market.py:265-279`), price-independent.
- `_desired_quantity(category, inv, offers, price, anchor, budget_share) -> float`: essential: `min(g * min(1, (p / anchor) ** -eps), cash / p)`, `ValueError` naming the good when `eps < 0` (D-16), `_MIN_PRICE_ELASTICITY` not applied; non-essential: today's rule (skip goods the agent offers, R3-2; `min(5, share / max(p, EPSILON))`, zero below 0.01).
- `_aggregate_demand(category, agents, price, anchor, budget_share) -> float`: D(p), the only place D is evaluated, so the SC-009 counter wraps it with `mock.patch(..., wraps=...)`.
- `collect_supply_and_demand(agent_inventories, good_categories, market_prices, base_prices=None)`: same return shape, built on the helpers.
- `clearing_prices(agent_inventories, good_categories, current_prices, base_prices=None) -> tuple[dict[str, float], dict[str, ClearingBranch]]`: computes each agent's offers once per call, S per good from them, then `_clear_good` per good.

**Rationale**: FR-007 requires one helper for both uses; a single evaluation point makes the 100-evaluation bound testable; computing offers once per zone keeps each D(p) a plain loop over pre-built tuples. Every function stays under 40 lines with nesting at most 3, which the current 113-line `collect_supply_and_demand` does not.

**Alternatives**: `clearing_prices` taking `total_supply` from a first `collect_supply_and_demand` call at the old prices (a second sizing pass whose wants are thrown away); a demand closure built inside the engine (puts market logic in the orchestrator).

## R-5 Where `CHILDHOOD_END_YEARS` and the child filter live

**Decision**: `demography/orchestrator.py`, beside `age_in_years` and `_fewest_ticks_to_reach`: `CHILDHOOD_END_YEARS: int = 10` (docstring of the life-course PD-02: WHO, Sawyer et al. 2018; comment declaring the production use a tunable heuristic, Humphries 2010 as the reason, pointer to life-course FR-007); `_require_positive_years_per_tick(tick_duration_hours, acceleration) -> float`; `at_least_adolescent_filter(tick, tick_duration_hours, acceleration) -> Q` returning `Q(birth_tick__lte=tick - edge) | Q(birth_tick__isnull=True, age__gte=CHILDHOOD_END_YEARS)`; `child_agent_ids(simulation, tick) -> set[int]`, one query: `Agent.objects.filter(simulation=..., is_alive=True).exclude(at_least_adolescent_filter(...)).values_list("id", flat=True)`.

**Rationale**: one owner of age (spec Architettura, D-01); the name and place the life-course plan already gave (PD-02, PD-06), so that work item reuses them. The integer constant matters because the `age` branch compares an integer column (D-15). `exclude` on the nullable `birth_tick` is three-valued; Django adds the `IS NOT NULL` handling to negated lookups, and SC-007 proves the NULL-`birth_tick` cases on PostgreSQL rather than relying on that. An agent with both `birth_tick` and `age` NULL lands in the set, consistent with `age_in_years`, which reads `agent.age or 0` (`orchestrator.py:516`). `child_agent_ids` does not check `is_demography_enabled` (life-course FR-003).

**Alternatives**: `epocha/common/` (would import demography's private edge search, upward dependency); `economy/` (cycle with `demography/context.py:14-15`); a new `demography/life_course.py` (rejected by the life-course plan for a cycle with `describe_speaker`); generalising `minor_agent_ids` (float age, D-01).

## R-6 How the simulation layer passes the excluded ids

**Decision**: `process_economy_tick_new(simulation, tick, non_producing_agent_ids: frozenset[int] = frozenset())`, keyword with an empty default (FR-003). The production loop starts with `if agent.id in non_producing_agent_ids: continue`, so the agent gets no output, no `AgentInventory`, no production ledger row and no `agent_outputs` entry. `run_economy` computes `child_agent_ids(simulation, tick)` inside its new-engine branch (the legacy `process_economy_tick` is excluded by the spec) and passes it. The parameter is named for what the economy does with it, not for why: the economy does not know what a child is.

**Rationale**: data flows down, imports point one way: `simulation -> demography` (`simulation/engine.py:38` already imports `minor_agent_ids`) and `simulation -> economy`; economy receives a set and imports nothing new (SC-011). Computing the set only in the new-engine branch keeps the legacy path's query count unchanged and gives SC-009(ii) its 2 extra queries (one `World` read, one `Agent` query).

**Alternatives**: economy calls `age_clock_for` or the stage (life-course PD-13/PD-14: an `economy -> demography` import, breaks SC-011); a callback or registry injected into the economy (an abstraction with one implementation); an `is_child` flag on `Agent` (schema change, goes stale every tick); reading `Agent.age` in the economy (frozen column, the defect `age_in_years` documents).

## R-7 `run_tick` calls `run_economy` instead of repeating it

**Decision**: replace the economy block of `SimulationEngine.run_tick` (`simulation/engine.py:493-503`) with `run_economy(self.simulation)`. `world = self.simulation.world` stays, because `run_tick` uses it later for `process_agent_decision`.

**Rationale**: the two blocks are identical today (tick = `current_tick + 1`, `Currency` check, `process_economy_tick_new` and `apply_economic_feedback`, else the legacy step), a copy-paste twin the Code of good taste forbids; with the copy gone the set is computed at one call site and both paths of FR-004 pass it by construction. SC-001b still drives `run_tick` and proves it.

**Alternatives**: add the `child_agent_ids` call to both blocks (the spec's literal wording; keeps the twin and doubles the place a future change must remember). The spec's requirement, "both callers compute and pass the set", holds either way; this choice is reported to the coordinator because it touches a caller the spec names.

## R-8 Deleting `clear_market`, `tatonnement_prices` and the loop constants

**Decision**: delete `tatonnement_prices` (`market.py:73-177`), `clear_market` (`:430-455`), `ADJUSTMENT_RATE`, `MAX_ITERATIONS`, `CONVERGENCE_THRESHOLD` and `MAX_CHANGE_RATIO`, with their comments. The module docstring drops the Scarf warning and the line "Implementation follows applied CGE practice: Shoven & Whalley (1992) ch. 4", which described the iteration; `execute_trades` keeps its own Shoven and Whalley citation for rationing, which is unchanged. The archived plan `docs/superpowers/plans/2026-04-12-economy-base-2-engine.md` that mentions `clear_market` is read-only history and is not edited.

**Rationale**: no caller (reuse statement above); dead code is a finding; leaving the constants would advertise parameters the model no longer has.

**Alternatives**: keep `clear_market` rewritten on `clearing_prices` (a forwarding layer nobody calls).

## R-9 Engine step 2

**Decision**: extract step 2 into `_clear_zone_market(agent_inventories, good_dicts, old_prices, base_prices, zone_name, tick) -> tuple[dict, dict, dict, list]` returning clearing prices, total supply, total demand and orders. It calls `clearing_prices`, logs every branch other than `INTERIOR_ROOT` at `DEBUG` with zone, good and branch value, then calls `collect_supply_and_demand` at the clearing prices with the same anchors. `execute_trades`, the essentials-first sort (`engine.py:381-386`) and the MKT-7 guard (`:404-419`) stay where they are, unchanged. The module docstring's "Market clearing (Walrasian tatonnement)" becomes per-good clearing.

**Rationale**: FR-010 asks for one sizing function reused at the clearing prices, not a second dimensioner; the extraction keeps the new code under the 40-line threshold inside an 818-line function (Complexity Tracking in `plan.md`).

**Alternatives**: inline in `process_economy_tick_new` (grows the longest function of the module); resize inside the MKT-7 guard (spec D-06, a second dimensioner).

## R-10 Deterministic fallback of unmapped roles

**Decision**: `compute_agent_output(..., essential_good_codes: Collection[str])`; the role branch is extracted into `_good_and_skill_weight(agent_role, role_production, essential_good_codes) -> tuple[str, float] | None`: a mapped role returns its good and weight; an unmapped role returns `(min(essential_good_codes), _UNMAPPED_ROLE_SKILL_WEIGHT)`; no essential good returns `None`, and `compute_agent_output` returns `("subsistence", 0.0)` (spec Edge Cases). `_UNMAPPED_ROLE_SKILL_WEIGHT = 0.8` is today's inline value, named and declared a tunable design value. The engine passes `essential_good_codes` from `engine.py:228`.

**Rationale**: the data decide the good, not JSONB key order (FR-005, FR-014); `min()` over codes is the "first in alphabetical order" of the spec.

**Consequence the spec does not spell out**: today an unmapped role in a zone whose `production_config` is empty returns `("subsistence", 0.0)` (`production.py:191-192`); with the new rule it produces the essential good at `default_scale`, exactly as a mapped role already does in the same zone (`production.py:197-199`). The plan adopts it because the spec ties the zero-production case only to "no essential goods"; it is reported to the coordinator as a minor point to confirm.

**Alternatives**: a `fallback_good` key in each template (spec D-03: no era wants a different value); no production for unmapped roles (Trinity decision B rejected it).

## R-11 Test environment

**Decision**: PostgreSQL tests run only in Docker, compose project `epocha-gate`. The coordinator's command pattern, run from the main checkout, mounts the MAIN checkout at `/app`: `docker-compose.local.yml` mounts `.:/app` (line 8) and compose resolves `.` against the directory of the first `-f` file, while `gate-override.yml` only pins images and resets ports (no volume). The worktree cannot be the compose project directory either, because `.envs/.local/` is git-ignored (`.gitignore:23`) and absent from the worktree. A second override that replaces the web volume with the worktree path is needed; its content and the full commands are in `quickstart.md`.

**Rationale**: tests must run the branch's code; the isolation rule forbids the `epocha` project.

**Alternatives**: copy `.envs/.local/` into the worktree (puts secrets-bearing local files in a second place); run from the main checkout as given (tests the wrong tree, a false green).
