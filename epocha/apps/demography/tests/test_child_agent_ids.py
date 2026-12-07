"""The child predicate of the economy's production step, owned by demography.

`child_agent_ids` is the single answer to "who is too young to produce". It
is built on `at_least_adolescent_filter`, an integer bound on `birth_tick`
computed with the age reader's own arithmetic (`_fewest_ticks_to_reach`),
never the floating-point `age_in_years`, so the boundary is exact at every
tick length.
"""

from __future__ import annotations

import math

import pytest
from django.contrib.gis.geos import Point, Polygon

from epocha.apps.agents.models import Agent
from epocha.apps.demography import orchestrator
from epocha.apps.demography.orchestrator import NonPositiveTickError
from epocha.apps.simulation.models import Simulation
from epocha.apps.users.models import User
from epocha.apps.world.models import World, Zone

MONTHLY_HOURS = 730.0
WEEKLY_HOURS = 168.0
TICK = 100_000  # far from zero so every birth_tick below stays non-negative


@pytest.fixture
def make_world(db):
    """Build a simulation whose world ticks every `hours` hours, with one zone."""
    counter = iter(range(1000))

    def _make(hours: float, config: dict | None = None):
        n = next(counter)
        user = User.objects.create_user(
            email=f"child{n}@epocha.dev", username=f"childuser{n}", password="pass1234"
        )
        sim = Simulation.objects.create(
            name=f"Child{n}", seed=7, owner=user, current_tick=TICK, config=config or {}
        )
        world = World.objects.create(simulation=sim, stability_index=0.7, tick_duration_hours=hours)
        zone = Zone.objects.create(
            world=world,
            name=f"ChildZone{n}",
            zone_type="residential",
            boundary=Polygon.from_bbox((0, 0, 100, 100)),
            center=Point(50, 50),
        )
        return sim, zone

    return _make


def _agent(sim, zone, name, **kwargs):
    defaults = dict(role="farmer", location=Point(50, 50), age=30, personality={})
    defaults.update(kwargs)
    return Agent.objects.create(simulation=sim, name=name, zone=zone, **defaults)


def _matching_ids(sim, hours):
    query = orchestrator.at_least_adolescent_filter(TICK, hours, 1.0)
    return set(Agent.objects.filter(simulation=sim).filter(query).values_list("id", flat=True))


class TestRequirePositiveYearsPerTick:
    @pytest.mark.parametrize("hours", [0.0, -1.0, float("nan")])
    def test_a_non_positive_or_nan_clock_raises_with_the_years_per_tick_message(self, hours):
        with pytest.raises(NonPositiveTickError) as helper_error:
            orchestrator._require_positive_years_per_tick(hours, 1.0)
        with pytest.raises(NonPositiveTickError) as public_error:
            orchestrator.years_per_tick(hours, 1.0)

        assert str(helper_error.value) == str(public_error.value)
        assert "demography needs a tick of positive length" in str(helper_error.value)

    def test_a_tick_longer_than_a_year_is_returned_without_an_upper_check(self):
        assert orchestrator._require_positive_years_per_tick(9000.0, 1.0) == pytest.approx(
            9000.0 / 8760.0
        )
        assert math.isfinite(orchestrator._require_positive_years_per_tick(9000.0, 1.0))


class TestAtLeastAdolescentFilter:
    def test_the_threshold_is_the_integer_ten(self):
        assert orchestrator.CHILDHOOD_END_YEARS == 10
        assert isinstance(orchestrator.CHILDHOOD_END_YEARS, int)

    def test_monthly_world_admits_from_exactly_the_limit_tick(self, make_world):
        sim, zone = make_world(MONTHLY_HOURS)
        limit = orchestrator._fewest_ticks_to_reach(10, MONTHLY_HOURS, 1.0)
        assert limit == 120  # 120 * 730 / 8760 is exactly 10.0

        by_elapsed = {
            elapsed: _agent(sim, zone, f"E{elapsed}", birth_tick=TICK - elapsed)
            for elapsed in (limit - 1, limit, limit + 1)
        }

        assert _matching_ids(sim, MONTHLY_HOURS) == {
            by_elapsed[limit].id,
            by_elapsed[limit + 1].id,
        }

    def test_weekly_world_matches_the_integer_limit_not_a_float_age(self, make_world):
        sim, zone = make_world(WEEKLY_HOURS)
        exact = 10 * 8760 / WEEKLY_HOURS  # 521.43: not an integer, the edge is the ceiling
        limit = orchestrator._fewest_ticks_to_reach(10, WEEKLY_HOURS, 1.0)
        assert limit == math.ceil(exact)

        points = [math.floor(exact) - 1, math.floor(exact), math.ceil(exact), math.ceil(exact) + 1]
        agents = {
            elapsed: _agent(sim, zone, f"W{elapsed}", birth_tick=TICK - elapsed)
            for elapsed in points
        }

        expected = {agents[e].id for e in points if e >= limit}
        assert _matching_ids(sim, WEEKLY_HOURS) == expected
        assert expected == {agents[math.ceil(exact)].id, agents[math.ceil(exact) + 1].id}

    def test_a_non_positive_clock_is_refused_by_name(self):
        with pytest.raises(NonPositiveTickError):
            orchestrator.at_least_adolescent_filter(TICK, 0.0, 1.0)


@pytest.mark.parametrize("demography_enabled", [True, False])
class TestChildAgentIds:
    def test_returns_exactly_the_agent_one_tick_short_of_the_limit(
        self, make_world, demography_enabled
    ):
        sim, zone = make_world(MONTHLY_HOURS, {"demography_enabled": demography_enabled})
        limit = orchestrator._fewest_ticks_to_reach(10, MONTHLY_HOURS, 1.0)
        child = _agent(sim, zone, "Child", birth_tick=TICK - (limit - 1))
        _agent(sim, zone, "AtLimit", birth_tick=TICK - limit)
        _agent(sim, zone, "Adult", birth_tick=TICK - 5 * limit)

        assert orchestrator.child_agent_ids(sim, TICK) == {child.id}

    def test_a_null_birth_tick_falls_back_to_the_integer_age(self, make_world, demography_enabled):
        sim, zone = make_world(MONTHLY_HOURS, {"demography_enabled": demography_enabled})
        nine = _agent(sim, zone, "Nine", birth_tick=None, age=9)
        _agent(sim, zone, "Ten", birth_tick=None, age=10)

        assert orchestrator.child_agent_ids(sim, TICK) == {nine.id}

    def test_a_dead_child_is_not_returned(self, make_world, demography_enabled):
        sim, zone = make_world(MONTHLY_HOURS, {"demography_enabled": demography_enabled})
        _agent(sim, zone, "DeadChild", birth_tick=TICK - 1, is_alive=False)

        assert orchestrator.child_agent_ids(sim, TICK) == set()

    def test_costs_at_most_two_queries(
        self, make_world, demography_enabled, django_assert_max_num_queries
    ):
        sim, zone = make_world(MONTHLY_HOURS, {"demography_enabled": demography_enabled})
        _agent(sim, zone, "Child", birth_tick=TICK - 1)

        with django_assert_max_num_queries(2):
            orchestrator.child_agent_ids(sim, TICK)
