# Contracts: contract unchanged

**The HTTP and WebSocket API contract does not change.** No route, response field, enum value, error code or HTTP status is added, renamed or removed, and no client sends anything new; only the values of prices and quantities the system already stores change (spec line 13).

I verified it against the code at `cd1508a`:

- The economy app has no API module: `git ls-tree -r cd1508a epocha/apps/economy` lists no `serializers.py`, `views.py`, `urls.py` or consumer, and a search of every `serializers.py`, `views.py`, `urls.py`, `api*.py` and `consumers.py` under `epocha/` and of `config/` finds no reference to `market_prices`, `process_economy_tick_new` or `tatonnement`.
- The non-test readers of `ZoneEconomy.market_prices` are internal modules (`economy/{context,engine,expectations,initialization,market,monetary}.py`, `demography/context.py`): they read the same keys with the same types; the values change.
- `EconomicLedger.transaction_type` gains no value: children simply produce no `"production"` row.
- No file of the plan touches a serializer, view, URL configuration, consumer or the OpenAPI schema.

Internal Python interfaces that change (not an external contract; documented in the whitepaper §3.3 table and §4.8, both languages):

| Interface | Change |
|---|---|
| `economy.engine.process_economy_tick_new(simulation, tick, non_producing_agent_ids=frozenset())` | new keyword argument with an empty default; existing calls keep working |
| `economy.market.collect_supply_and_demand(agent_inventories, good_categories, market_prices, base_prices=None)` | new optional argument; the two three-argument calls in `economy/tests/test_market.py:206` and `:265` stay valid |
| `economy.market.clearing_prices(...) -> (prices, branches)` | new; replaces `tatonnement_prices` |
| `economy.market.tatonnement_prices`, `economy.market.clear_market` | deleted; no caller outside `market.py` and its tests (verified with `git grep` at `cd1508a`) |
| `economy.production.compute_agent_output(..., essential_good_codes)` | new required keyword; its only caller is `economy/engine.py:259` |
| `demography.orchestrator.child_agent_ids(simulation, tick) -> set[int]` | new; added as a fourth row of the §3.3 integration-contract table (simulation -> demography -> economy) |
| `demography.context.compute_subsistence_threshold` (§3.3 contract) | unchanged in signature and meaning |

Because nothing external changes, this folder holds no schema file and no schema-shape test is added; the existing API tests (`epocha/apps/simulation/tests/test_api.py` and the other apps' API tests) run in the phase-6 full suite as the regression check.
