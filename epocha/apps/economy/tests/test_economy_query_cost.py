"""Query-cost baselines of the economy step (spec SC-009).

The numbers pinned here were measured on `develop` at `cd1508a`, before the
newborn price defects were fixed, with `EPOCHA_BULK_UPDATE_BATCH_SIZE` at
its default of 200. They are ceilings: a change that makes the economy step
issue more queries than today fails.
"""

from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from epocha.apps.demography.orchestrator import child_agent_ids
from epocha.apps.economy import market
from epocha.apps.economy.engine import process_economy_tick_new
from epocha.apps.economy.initialization import initialize_economy
from epocha.apps.economy.tests.scenario_worlds import build_diagnosis_world, build_peasant_world
from epocha.apps.economy.tests.test_market import ESSENTIAL, _buyers, _seller
from epocha.apps.simulation.engine import run_economy

SMALL_WORLD_FOUNDERS = 50
LARGE_WORLD_FOUNDERS = 200

# Measured on develop at cd1508a, before the fix (plan.md, "Baseline
# measurements"): queries of one `run_economy` call on the adult-farmers
# worlds of 50 and 200 agents, and of one `process_economy_tick_new` call on
# the SC-001 world (200 founders and 4 children).
BASELINE_RUN_ECONOMY_QUERIES_50 = 613
BASELINE_RUN_ECONOMY_QUERIES_200 = 2263
BASELINE_TICK_QUERIES_SC001 = 2303

# Spec SC-009(ii): the children's agent query and the world read.
MAX_EXCESS_QUERIES = 2


def _adult_farmers_world(founders: int):
    """Adult farmers only: they produce the essential good and offer no other.

    SC-009(ii) needs this because a child (who offers luxury) changes the
    number of queries with the number of agents.
    """
    simulation = build_peasant_world(n_founders=founders, roles=["farmer"])
    initialize_economy(simulation, "pre_industrial")
    return simulation


def _count_queries(action) -> int:
    with CaptureQueriesContext(connection) as queries:
        action()
    return len(queries)


@pytest.fixture(autouse=True)
def baseline_batch_size(settings):
    """The baselines were measured with the default batch size of 200."""
    settings.EPOCHA_BULK_UPDATE_BATCH_SIZE = 200


@pytest.mark.django_db
def test_tick_queries_do_not_exceed_baseline():
    """SC-009(i): with the children's set already computed, no more queries than before."""
    simulation, _ = build_diagnosis_world()
    children = frozenset(child_agent_ids(simulation, 1))

    assert _count_queries(
        lambda: process_economy_tick_new(simulation, 1, non_producing_agent_ids=children)
    ) <= (BASELINE_TICK_QUERIES_SC001)


@pytest.mark.django_db
def test_run_economy_excess_is_at_most_two_and_size_independent():
    """SC-009(ii): what the caller adds to the step does not grow with agents.

    The two allowed extra queries are the children's agent query and the
    read of the world's tick length.
    """
    baselines = {
        SMALL_WORLD_FOUNDERS: BASELINE_RUN_ECONOMY_QUERIES_50,
        LARGE_WORLD_FOUNDERS: BASELINE_RUN_ECONOMY_QUERIES_200,
    }
    excess = {}
    for founders, baseline in baselines.items():
        simulation = _adult_farmers_world(founders)
        excess[founders] = _count_queries(lambda: run_economy(simulation)) - baseline

    assert max(excess.values()) <= MAX_EXCESS_QUERIES
    assert excess[SMALL_WORLD_FOUNDERS] == excess[LARGE_WORLD_FOUNDERS]


# Spec FR-008 / D-09: two evaluations for the branch checks plus at most
# maxiter + 2 = 98 inside brentq.
MAX_DEMAND_EVALUATIONS_PER_GOOD = 100


@pytest.mark.parametrize(
    ("buyers", "gap_held", "supply", "expected_max"),
    [
        (10, 0.9, 0.99, MAX_DEMAND_EVALUATIONS_PER_GOOD),
        (10, 0.9, 0.26, MAX_DEMAND_EVALUATIONS_PER_GOOD),
        (10, 0.9, 0.2, MAX_DEMAND_EVALUATIONS_PER_GOOD),
        (8, 0.875, 1.0, MAX_DEMAND_EVALUATIONS_PER_GOOD),
        (10, 0.9, 0.0, 0),
    ],
    ids=["interior-a", "interior-b", "ceiling", "free-good", "no-supply"],
)
def test_demand_evaluations_per_good_at_most_100(buyers, gap_held, supply, expected_max):
    """SC-009: the clearing of one good evaluates D at most 100 times; none without supply."""
    inventories = _buyers(buyers, holdings=gap_held, cash=100.0)
    if supply:
        inventories.append(_seller(supply))
    with mock.patch.object(market, "_aggregate_demand", wraps=market._aggregate_demand) as spy:
        market.clearing_prices(inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": 1.0})
    assert spy.call_count <= expected_max


def test_clearing_iteration_cap_keeps_evaluations_within_the_bound():
    """SC-009: the cap handed to Brent leaves room for the two branch checks.

    The cases above converge in far fewer than 100 evaluations, so they
    cannot see the cap; this one reads the `maxiter` actually passed to
    `brentq`. Two evaluations for the branch checks plus `maxiter + 2` inside
    Brent must stay within the bound.
    """
    inventories = _buyers(10, holdings=0.9, cash=100.0)
    inventories.append(_seller(0.26))
    with mock.patch.object(market, "brentq", wraps=market.brentq) as spy:
        market.clearing_prices(inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": 1.0})

    assert spy.call_count == 1
    assert 2 + (spy.call_args.kwargs["maxiter"] + 2) <= MAX_DEMAND_EVALUATIONS_PER_GOOD
