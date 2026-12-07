# Data model: economy defects surfaced by births

**No schema change, no migration.** I verified it against the code at `cd1508a` and the spec (Key Entities, spec line 192): every file this work item touches is listed in `plan.md`, and none of them adds, removes or alters a model field, a `Meta` option or a field choice.

- `economy/models.py` changes only the class docstring of `GoodCategory` (lines 70-71, the unverified elasticity attribution of FR-013); docstrings are not part of Django's migration state, and `help_text` of `price_elasticity` (`models.py:89-91`) does not change.
- `EconomicLedger` rows keep `transaction_type="production"`, an existing value; children simply get no row.
- `Agent.birth_tick` (nullable, `agents/models.py:120-121`) and `Agent.age` are read, never written, by the new predicate.
- Evidence to collect in phase 6: `python manage.py makemigrations --check --dry-run` in the `epocha-gate` container reports "No changes detected".

## Entities touched (values only)

| Entity | What changes | Who writes it |
|---|---|---|
| `ZoneEconomy.market_prices` | values: per-good clearing prices instead of the fixed-quantity loop; `MIN_PRICE` for a free good; unchanged when supply is below `EPSILON` | `economy/engine.py`, step 2 |
| `AgentInventory` | not created for agents in `non_producing_agent_ids` (under 10 years); an inventory created before the fix stays and trades as today | `economy/engine.py`, step 1 |
| `EconomicLedger` | no production row for those agents; trade rows priced and sized at clearing prices | `economy/engine.py`, steps 1 and 2 |
| `Currency.total_supply` (M) | values only, through the ratified partition of V at clearing prices | `economy/engine.py`, step 8a |

## In-memory types (not persisted)

| Type | Where | Shape |
|---|---|---|
| `ClearingBranch` | `economy/market.py` | `StrEnum`: `NO_SUPPLY` (a), `FREE_GOOD` (b), `CEILING` (c), `INTERIOR_ROOT` (d) |
| return of `clearing_prices` | `economy/market.py` | `(dict[str, float], dict[str, ClearingBranch])`, keyed by good code |
| `non_producing_agent_ids` | argument of `process_economy_tick_new` | `frozenset[int]`, default empty |
| return of `child_agent_ids` | `demography/orchestrator.py` | `set[int]` of living agent ids |

## Constants

Values at `cd1508a` unless marked NEW. "Guard" means a numerical safeguard, not a value of the model; "heuristic" means a tunable design value without a verified source, declared as such in the code comment.

| Constant | Value | Where | Status and source |
|---|---|---|---|
| `CHILDHOOD_END_YEARS` | `10` (int) | `demography/orchestrator.py`, NEW | heuristic for production. 10 is the start of adolescence per WHO, *Adolescent health and development*, and Sawyer et al. (2018), *Lancet Child & Adolescent Health* 2(3), 223-228 (sources of the life-course PD-02, read by that spec on 2026-10-29, not re-read here); a health band, not a measure of work capacity. Humphries (2010) documents child labour in England 1790-1850, which is why the threshold stays a heuristic. Integer so that the `age__gte` branch never sends a float to an integer column (D-15) |
| `HOURS_PER_YEAR` | `8760.0` | `demography/orchestrator.py:133` | existing, unchanged |
| `MIN_PRICE` | `0.01` | `economy/market.py:40` | guard (§4.8 parameter table); the free-good price (D-08) |
| `MAX_PRICE_RATIO` | `100.0` | `economy/market.py:36` | guard (D-13): the essential good reaches it only when S / G <= 100^(-eps) = 0.2512 at eps = 0.3; a non-essential good only when its closed-form price exceeds 100 * p_base |
| `EPSILON` | `0.001` | `economy/market.py:31` | guard; threshold of branch (a), the same threshold as today (`market.py:127,134`) |
| `SUBSISTENCE_NEED_PER_AGENT` | `1.0` | `economy/market.py:50` | existing; shared with `demography/context.py:14` (§3.3 contract), unchanged |
| `_MAX_DISCRETIONARY_DEMAND` | `5.0` | `economy/market.py:56` | existing heuristic, unchanged |
| `_DISCRETIONARY_SPEND_FRACTION` | `0.1` | `economy/market.py:65` | existing heuristic, unchanged |
| `_MIN_PRICE_ELASTICITY` | `0.1` | `economy/market.py:70` | existing heuristic; still applies only to non-essential budget shares, never to the essential demand (D-16) |
| `_CLEARING_XTOL_LN_PRICE` | `1e-9` | `economy/market.py`, NEW | guard: absolute tolerance on ln p, a relative error of about 1e-9 on the price (D-09) |
| `_CLEARING_MAXITER` | `96` | `economy/market.py`, NEW | guard: with the 2 branch checks, at most 2 + (96 + 2) = 100 evaluations of D per good and zone (D-09; call count measured on scipy 1.14.1 by the spec author, re-asserted by SC-009) |
| `_UNMAPPED_ROLE_SKILL_WEIGHT` | `0.8` | `economy/production.py`, NEW name for today's inline value (`production.py:194`) | heuristic, unchanged value (spec FR-005) |
| eps of each good (`GoodCategory.price_elasticity`) | `0.3` for `subsistence` in every template (`economy/template_loader.py:24-30`) | template data | heuristic now read by the essential demand (D-07-E-5); the attribution to Houthakker and Taylor (1970) and Andreyeva et al. (2010) is marked unverified in the code (FR-013); eps < 0 for an essential good raises `ValueError` (D-16) |

**Deleted** (FR-012): `ADJUSTMENT_RATE = 0.03`, `MAX_ITERATIONS = 100`, `CONVERGENCE_THRESHOLD = 0.01`, `MAX_CHANGE_RATIO = 0.5`, all in `economy/market.py`, read nowhere else (the `MAX_ITERATIONS` of `demography/truncated_moments.py` is a different constant).

## Formulas the code will carry (with their source comment)

- Clearing condition per good g: `D_g(p) = S_g`, solved in `x = ln p` on `[ln MIN_PRICE, ln (MAX_PRICE_RATIO * p_base)]`; whitepaper equation (4.43), renumbered content, same number. Source: the sign rule of Walras (1874) and the one-dimensional argument written in the `market.py` module docstring (spec, Fondamenti; D-14 excludes Samuelson 1941 and Arrow-Debreu 1954).
- Essential demand of agent i: `d_i(p) = min(g_i * min(1, (p / p_base)^(-eps)), c_i / p)`, whitepaper (4.43a). Source: Trinity decision D-07-E-5; eps a tunable heuristic.
- Interior-root bound for eps > 0: `p* <= min(C_b / S, p_base * (G / S)^(1/eps))`; for eps = 0, `p* <= C_b / S` (spec, Fondamenti; SC-014).
- Child predicate: `birth_tick <= tick - _fewest_ticks_to_reach(CHILDHOOD_END_YEARS, tick_duration_hours, acceleration)`, or `birth_tick IS NULL AND age >= CHILDHOOD_END_YEARS` (life-course FR-001b, PD-06).
