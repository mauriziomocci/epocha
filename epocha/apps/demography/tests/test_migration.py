"""Unit tests for demography/migration.py.

Covers `compute_zone_wage` and `compute_zone_unemployment` (Plan 3,
T030/T031, user story 4 -- "migrating with economic information"): the
two zone-level labor-market aggregates that feed the Harris & Todaro
(1970) expected-income migration comparison implemented in a later task
(T033's `compute_expected_gain`).

Also covers `compute_distance_cost` (Plan 3, T032): the zone-to-zone
travel cost in whole ticks, reusing the exact km<->grid-unit conversion
`agents/movement.py`'s `calculate_max_distance` already establishes
(`World.distance_scale`, `World.tick_duration_hours`), and the same
`TRAVEL_SPEEDS["foot"]` walking speed, WITHOUT that function's health /
stability / repression / terrain modifiers, which have no meaning for an
abstract zone-to-zone distance.

Also covers `compute_expected_gain` (Plan 3, T033): the declared
operational variant of Harris & Todaro (1970) this plan implements
verbatim, including its known, deliberately UNCORRECTED dimensional
inconsistency (a currency-rate term minus a raw tick count) -- see
`TestComputeExpectedGain`'s own module-level note and
`compute_expected_gain`'s docstring for the full disclosure.

Also covers `build_migration_outlook` (Plan 3, T034): the per-agent
migration_outlook block (wage differential, unemployment, distance cost,
zone stability, expected gain per reachable zone), built ENTIRELY from
the caller-supplied `zone_stats` bundle with zero further database
queries -- the N+1 risk the task explicitly flags, since Plan 4 will call
this once per agent, per tick.

Also covers `coordinate_family_migration` (Plan 3, T035, Mincer 1978):
moving the household members its caller derived into the decider's target
zone in the same tick, as the single persisting entry point for family
coordination.

Also covers `_resolve_flight_decision` (Plan 3, T036/T037, user story 5,
O'Rourke 1994 / Simon 1955): the three-condition trapped-vs-flight
decision (fix I-5), with condition 1 answered by the caller.

Also covers `process_emergency_flight` (Plan 3, T038/T039, user story 5
closing task): the whole-population orchestrator deciding every
household once, executing forced
flight via `coordinate_family_migration`, emitting `TRAPPED_CRISIS` with
its MISS-3 co-zone memory propagation, and emitting `MASS_FLIGHT` above
the 30% threshold -- see `TestProcessEmergencyFlight*`'s own module-level
note for the mass-flight denominator/window reading this suite pins.

Fixture conventions (`sim_with_zone`, `_make_agent`) mirror
`test_inheritance.py`'s own helpers by COPYING the pattern, not
importing it -- this file, like every other test module in this app,
owns its own fixtures.
"""

from __future__ import annotations

import pytest
from django.contrib.gis.geos import Point, Polygon

from epocha.apps.agents.models import Agent, DecisionLog, Memory
from epocha.apps.demography.couple import form_couple
from epocha.apps.demography.migration import (
    EMERGENCY_FLIGHT_MEMORY_WEIGHT,
    TRAPPED_CRISIS_MEMORY_WEIGHT,
    ZONE_WAGE_WINDOW_TICKS,
    _resolve_flight_decision,
    build_migration_outlook,
    compute_distance_cost,
    compute_expected_gain,
    compute_zone_unemployment,
    compute_zone_wage,
    coordinate_family_migration,
    process_emergency_flight,
)
from epocha.apps.demography.models import DemographyEvent
from epocha.apps.demography.template_loader import load_template
from epocha.apps.economy.models import Currency, EconomicLedger, GoodCategory, ZoneEconomy
from epocha.apps.simulation.models import Simulation
from epocha.apps.users.models import User
from epocha.apps.world.models import Government, World, Zone


@pytest.fixture
def sim_with_zone(db):
    """Minimal scaffolding: user, simulation, world, zone (mirrors
    test_inheritance.py's own `sim_with_zone`).
    """
    user = User.objects.create_user(
        email="migration@epocha.dev",
        username="migrationuser",
        password="pass1234",
    )
    sim = Simulation.objects.create(
        name="MigrationTest",
        seed=2026,
        owner=user,
        current_tick=50,
    )
    world = World.objects.create(simulation=sim, stability_index=0.7)
    zone = Zone.objects.create(
        world=world,
        name="MigrationZone",
        zone_type="residential",
        boundary=Polygon.from_bbox((0, 0, 100, 100)),
        center=Point(50, 50),
    )
    return sim, zone


def _make_agent(sim, zone, name, **kwargs):
    """Helper: create an Agent with sensible defaults (mirrors
    test_inheritance.py's own `_make_agent`).
    """
    defaults = dict(
        role="farmer",
        location=Point(50, 50),
        health=1.0,
        wealth=100.0,
        age=30,
        mood=0.5,
        education_level=0.5,
        social_class="working",
        gender=Agent.Gender.FEMALE,
        personality={},
    )
    defaults.update(kwargs)
    # `birth_tick` agrees with `age` unless a test sets it: the household
    # derivation the flight path now shares reads the canonical age from
    # `birth_tick`, and the old default of 0 made a thirty-year-old fifty
    # days old by that reading -- a minor, anchored to whoever was named
    # as their parent.
    defaults.setdefault("birth_tick", int(sim.current_tick - defaults["age"] * 365))
    return Agent.objects.create(simulation=sim, name=name, zone=zone, **defaults)


@pytest.fixture
def currency(sim_with_zone):
    """A real, saved `Currency` row -- `EconomicLedger.currency` is a
    non-null FK, so every ledger fixture row below needs one. Mirrors the
    `currency` fixture pattern already established in
    `economy/tests/test_models.py`.
    """
    sim, _zone = sim_with_zone
    return Currency.objects.create(
        simulation=sim,
        code="LVR",
        name="Livre",
        symbol="L",
        is_primary=True,
        total_supply=50_000.0,
    )


def _make_wage(sim, currency_row, to_agent, tick, amount=10.0, from_agent=None):
    """Helper: a `wage`-type `EconomicLedger` row crediting `to_agent`
    (the worker) at `tick`. Wage rows credit the WORKER, so this module's
    zone attribution reads `to_agent__zone`, never `from_agent__zone`
    (see `compute_zone_wage`'s own docstring for the full reasoning).
    """
    return EconomicLedger.objects.create(
        simulation=sim,
        tick=tick,
        from_agent=from_agent,
        to_agent=to_agent,
        currency=currency_row,
        total_amount=amount,
        transaction_type="wage",
    )


def _make_other_zone(world, name="OtherZone"):
    """A second `Zone` on the same `World`, for the zone-attribution
    exclusion tests below. Mirrors the pattern established in
    `test_inheritance.py`'s own `_make_other_zone`.
    """
    return Zone.objects.create(
        world=world,
        name=name,
        zone_type="residential",
        boundary=Polygon.from_bbox((200, 200, 300, 300)),
        center=Point(250, 250),
    )


def _set_starvation_counters(ticks_by_agent_id: dict) -> None:
    """Persist the consecutive-starvation counts the flight trigger reads.

    Since Plan 4 the count lives on `Agent.consecutive_ticks_under_subsistence`
    and `process_emergency_flight` reads it from the row, instead of taking a
    mapping from its caller -- which is what made the path unreachable in a
    live run, since nothing could build that mapping. The tests set the same
    state through the same column.
    """
    for agent_id, ticks in ticks_by_agent_id.items():
        Agent.objects.filter(pk=agent_id).update(consecutive_ticks_under_subsistence=ticks)


def _befriend(one, other):
    """A friendship strong enough that each believes what the other tells
    (acceptance above `EPOCHA_INFO_FLOW_BELIEF_THRESHOLD` at every hop), so
    the news travels as full hearsay and rumor, never as a weak rumor."""
    from epocha.apps.agents.models import Relationship

    Relationship.objects.create(
        agent_from=one,
        agent_to=other,
        relation_type="friendship",
        strength=0.5,
        sentiment=0.5,
        since_tick=0,
    )


def _make_zone_at(world, x, y, name):
    """A `Zone` whose `center` sits at the exact grid coordinates `(x,
    y)` -- for `compute_distance_cost` tests, where the center-to-center
    distance is the load-bearing quantity and must be a known, hand-
    verifiable value.
    """
    return Zone.objects.create(
        world=world,
        name=name,
        zone_type="residential",
        boundary=Polygon.from_bbox((x - 10, y - 10, x + 10, y + 10)),
        center=Point(x, y),
    )


# ---------------------------------------------------------------------------
# compute_zone_wage (Plan 3, T030/T031, user story 4)
# ---------------------------------------------------------------------------
#
# Operational definition PINNED by these tests (not otherwise specified
# upstream of this task; corrected under fix I-8, phase-6 audit T046):
# compute_zone_wage returns the mean per-capita, per-tick wage income in
# `zone` over the trailing window -- SUM(total_amount) for `wage`-type
# EconomicLedger rows credited to a worker in `zone` (`to_agent__zone`)
# within the HALF-OPEN interval (tick - window, tick] (`tick` itself
# INCLUDED, `tick - window` EXCLUDED -- window=5 therefore spans EXACTLY
# 5 distinct tick values, matching the divisor), divided by (living
# population * window). Dividing by `window` in addition to population is
# what turns a window-cumulative sum into a single per-tick flow figure,
# comparable directly against another zone's own per-tick wage (T033's
# `compute_expected_gain` needs `wage_j` and `wage_current` on the same
# footing). Zero population returns 0.0 without dividing by zero (FR-028).
# PRE-FIX this function used the CLOSED interval [tick - window, tick]
# (6 ticks for window=5) while still dividing by `window` (5), a 20%
# overstatement at the default window for any zone with wage activity
# spread across the window -- see
# `test_wage_activity_in_every_tick_of_window_averages_to_the_true_per_tick_rate`
# below, the one fixture in this suite with wage rows in every tick of
# the window rather than a single tick, which is precisely what makes the
# divisor/filter mismatch visible.


class TestComputeZoneWage:
    """compute_zone_wage: per-capita, per-tick average wage over the
    trailing ZONE_WAGE_WINDOW_TICKS-tick window.
    """

    @pytest.mark.django_db
    def test_averages_wage_rows_in_zone_per_capita_over_window(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        other_zone = _make_other_zone(zone.world)
        alice = _make_agent(sim, zone, "Alice")
        bob = _make_agent(sim, zone, "Bob")
        stranger = _make_agent(sim, other_zone, "Stranger")

        tick = 50
        # In-window, in-zone wage rows -- these are the only rows that
        # should count.
        _make_wage(sim, currency, alice, tick=46, amount=100.0)
        _make_wage(sim, currency, alice, tick=50, amount=200.0)
        _make_wage(sim, currency, bob, tick=48, amount=50.0)
        # Distractors, each excluded for a distinct documented reason.
        _make_wage(sim, currency, alice, tick=44, amount=999.0)  # outside window (< tick-5)
        _make_wage(sim, currency, stranger, tick=48, amount=999.0)  # wrong zone
        EconomicLedger.objects.create(
            simulation=sim,
            tick=48,
            to_agent=alice,
            currency=currency,
            total_amount=999.0,
            transaction_type="trade",  # wrong transaction_type
        )

        wage = compute_zone_wage(sim, zone, tick, window=5)

        # (100 + 200 + 50) / (population=2 * window=5) = 350 / 10 = 35.0
        assert wage == pytest.approx(35.0)

    @pytest.mark.django_db
    def test_wage_row_exactly_at_tick_minus_window_is_excluded(self, sim_with_zone, currency):
        """Fix I-8: the window is now HALF-OPEN, `(tick - window, tick]`
        -- a row at exactly `tick - window` is the one row the OLD closed
        interval counted that the fixed interval does not.
        """
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick - 5, amount=100.0)  # tick - window

        wage = compute_zone_wage(sim, zone, tick, window=5)

        assert wage == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_wage_row_just_before_tick_minus_window_is_excluded(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick - 6, amount=100.0)  # tick - window - 1

        wage = compute_zone_wage(sim, zone, tick, window=5)

        assert wage == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_wage_row_at_the_new_lower_window_bound_is_included(self, sim_with_zone, currency):
        """Fix I-8: `tick - window + 1` is the LOWEST tick the half-open
        interval `(tick - window, tick]` admits -- the actual lower
        boundary after the fix, distinct from the excluded `tick -
        window` case above.
        """
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick - 4, amount=100.0)  # tick - window + 1

        wage = compute_zone_wage(sim, zone, tick, window=5)

        assert wage == pytest.approx(100.0 / (1 * 5))

    @pytest.mark.django_db
    def test_wage_row_exactly_at_current_tick_is_included(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick, amount=100.0)

        wage = compute_zone_wage(sim, zone, tick, window=5)

        assert wage == pytest.approx(100.0 / (1 * 5))

    @pytest.mark.django_db
    def test_zero_population_zone_returns_zero_without_dividing_by_zero(
        self, sim_with_zone, currency
    ):
        sim, zone = sim_with_zone

        wage = compute_zone_wage(sim, zone, tick=50, window=5)

        assert wage == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_wage_activity_in_every_tick_of_window_averages_to_the_true_per_tick_rate(
        self, sim_with_zone, currency
    ):
        """Fix I-8: with a 100.0 wage row in EVERY tick of the window
        (steady employment -- the case no PRE-FIX fixture ever exercised,
        since every one of them placed wage activity in a single tick
        only, per the audit finding's own text), the TRUE per-capita
        per-tick wage is exactly 100.0. Before the fix, the CLOSED
        interval `[tick-5, tick]` spans 6 distinct ticks (as this
        function's own docstring already stated) while the divisor was
        `window` (5) -- summing 6 rows of 100.0 and dividing by 5 gives
        120.0, a 20% overstatement of the true per-tick rate purely from
        the divisor/filter mismatch, not from any real economic signal.
        """
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        for t in range(tick - 5, tick + 1):  # every tick in the old closed [tick-5, tick] span
            _make_wage(sim, currency, alice, tick=t, amount=100.0)

        wage = compute_zone_wage(sim, zone, tick, window=5)

        assert wage == pytest.approx(100.0)

    @pytest.mark.django_db
    def test_dead_agent_excluded_from_population_denominator(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        _make_agent(sim, zone, "DeadAgent", is_alive=False)
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick, amount=100.0)

        wage = compute_zone_wage(sim, zone, tick, window=5)

        # Population is 1 (DeadAgent excluded), not 2.
        assert wage == pytest.approx(100.0 / (1 * 5))

    @pytest.mark.django_db
    def test_default_window_matches_the_module_constant(self, sim_with_zone, currency):
        """Rewritten per the phase-6 re-audit gate: the PRE-FIX version
        of this test asserted `ZONE_WAGE_WINDOW_TICKS == 5` against a
        bare literal and never called `compute_zone_wage` at all -- a
        typo in the function's own `window: int = ZONE_WAGE_WINDOW_TICKS`
        default, or confusing it with the neighboring
        `ZONE_UNEMPLOYMENT_WINDOW_TICKS = 3`, would have passed silently.
        Every OTHER test in this class passes `window=5` explicitly, so
        nothing else exercises the REAL default either --
        `process_emergency_flight`'s own zone_stats construction
        (`compute_zone_wage(simulation, z, tick)`, no `window=`) is the
        only production caller this default actually reaches.

        Discriminating fixture: a wage row at exactly `tick - 4` -- INSIDE
        the half-open window `(tick - 5, tick]` `ZONE_WAGE_WINDOW_TICKS`
        admits, but OUTSIDE `(tick - 3, tick]`, the window the
        neighboring `ZONE_UNEMPLOYMENT_WINDOW_TICKS = 3` would admit --
        chosen specifically so the ONE most likely accidental swap is
        exactly what this fixture would catch, not merely "some other
        number".
        """
        sim, zone = sim_with_zone
        alice = _make_agent(sim, zone, "Alice")
        tick = 50
        _make_wage(sim, currency, alice, tick=tick - 4, amount=100.0)

        wage = compute_zone_wage(sim, zone, tick)  # window omitted -- exercises the real default

        assert wage == pytest.approx(100.0 / (1 * ZONE_WAGE_WINDOW_TICKS))

    @pytest.mark.django_db
    def test_query_count_is_bounded_regardless_of_agent_or_ledger_row_count(
        self, sim_with_zone, currency, django_assert_num_queries
    ):
        sim, zone = sim_with_zone
        agents = [_make_agent(sim, zone, f"Agent{i}") for i in range(5)]
        tick = 50
        for i, agent in enumerate(agents):
            for offset in range(3):
                _make_wage(sim, currency, agent, tick=tick - offset, amount=10.0 + i)

        # 1 query for the living-population count, 1 aggregate query for
        # the wage sum -- bounded regardless of agent or ledger row count.
        with django_assert_num_queries(2):
            compute_zone_wage(sim, zone, tick, window=5)


# ---------------------------------------------------------------------------
# compute_zone_unemployment (Plan 3, T030/T031, user story 4)
# ---------------------------------------------------------------------------
#
# Operational definition PINNED by these tests (window ALIGNED with
# compute_zone_wage under fix NEW-5, phase-6 audit T046 round 2): the
# denominator is the living population of `zone` that HAS a role
# (`Agent.role` non-blank); the numerator is the subset of that
# denominator that received NO `wage`-type EconomicLedger credit
# (`to_agent__zone`) within the HALF-OPEN interval
# (tick - ZONE_UNEMPLOYMENT_WINDOW_TICKS, tick] -- EXACTLY
# ZONE_UNEMPLOYMENT_WINDOW_TICKS distinct tick values, not one more. An
# agent with no role at all is excluded from BOTH numerator and
# denominator (this function measures joblessness among the nominally
# employed -- a role-holder drawing no wage -- not raw labor-force
# non-participation). Zero role-holders returns 0.0 without dividing by
# zero (FR-028).


class TestComputeZoneUnemployment:
    """compute_zone_unemployment: fraction of role-holding living agents
    in `zone` who drew no wage over the trailing
    ZONE_UNEMPLOYMENT_WINDOW_TICKS-tick window.
    """

    @pytest.mark.django_db
    def test_role_holders_without_wage_count_as_unemployed(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        paid = _make_agent(sim, zone, "Paid", role="blacksmith")
        unpaid_one = _make_agent(sim, zone, "UnpaidOne", role="farmer")
        unpaid_two = _make_agent(sim, zone, "UnpaidTwo", role="weaver")
        tick = 50
        _make_wage(sim, currency, paid, tick=tick, amount=10.0)

        unemployment = compute_zone_unemployment(sim, zone, tick)

        # 2 of 3 role-holders drew no wage: 2 / 3.
        assert unemployment == pytest.approx(2.0 / 3.0)
        assert unpaid_one.role and unpaid_two.role  # self-check: both are role-holders

    @pytest.mark.django_db
    def test_agent_without_a_role_is_excluded_from_the_denominator(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        _make_agent(sim, zone, "Roleless", role="")
        paid = _make_agent(sim, zone, "Paid", role="blacksmith")
        tick = 50
        _make_wage(sim, currency, paid, tick=tick, amount=10.0)

        unemployment = compute_zone_unemployment(sim, zone, tick)

        # Sole role-holder is paid: 0 / 1 = 0.0, not diluted by the
        # roleless agent.
        assert unemployment == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_dead_role_holder_is_excluded_from_the_denominator(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        _make_agent(sim, zone, "DeadRoleHolder", role="farmer", is_alive=False)
        paid = _make_agent(sim, zone, "Paid", role="blacksmith")
        tick = 50
        _make_wage(sim, currency, paid, tick=tick, amount=10.0)

        unemployment = compute_zone_unemployment(sim, zone, tick)

        assert unemployment == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_wage_exactly_at_tick_minus_window_is_excluded(self, sim_with_zone, currency):
        """Fix NEW-5: the window is now HALF-OPEN, `(tick - window,
        tick]`, aligned with `compute_zone_wage` -- a wage row at exactly
        `tick - window` is the one row the OLD closed interval counted
        (as "employed") that the fixed interval does not (now
        "unemployed").
        """
        sim, zone = sim_with_zone
        agent = _make_agent(sim, zone, "Agent", role="farmer")
        tick = 50
        _make_wage(sim, currency, agent, tick=tick - 3, amount=10.0)  # tick - window

        unemployment = compute_zone_unemployment(sim, zone, tick)

        assert unemployment == pytest.approx(1.0)

    @pytest.mark.django_db
    def test_wage_at_the_new_lower_window_bound_counts_as_employed(self, sim_with_zone, currency):
        """Fix NEW-5: `tick - window + 1` is the LOWEST tick the
        half-open interval `(tick - window, tick]` admits -- the actual
        lower boundary after the fix, distinct from the excluded
        `tick - window` case above.
        """
        sim, zone = sim_with_zone
        agent = _make_agent(sim, zone, "Agent", role="farmer")
        tick = 50
        _make_wage(sim, currency, agent, tick=tick - 2, amount=10.0)  # tick - window + 1

        unemployment = compute_zone_unemployment(sim, zone, tick)

        assert unemployment == pytest.approx(0.0)

    @pytest.mark.django_db
    def test_wage_just_before_window_lower_bound_still_counts_as_unemployed(
        self, sim_with_zone, currency
    ):
        sim, zone = sim_with_zone
        agent = _make_agent(sim, zone, "Agent", role="farmer")
        tick = 50
        _make_wage(sim, currency, agent, tick=tick - 4, amount=10.0)  # tick - window - 1

        unemployment = compute_zone_unemployment(sim, zone, tick)

        assert unemployment == pytest.approx(1.0)

    @pytest.mark.django_db
    def test_zero_role_holders_returns_zero_without_dividing_by_zero(self, sim_with_zone, currency):
        sim, zone = sim_with_zone
        _make_agent(sim, zone, "Roleless", role="")

        unemployment = compute_zone_unemployment(sim, zone, tick=50)

        assert unemployment == pytest.approx(0.0)

    # DELETED per the phase-6 re-audit gate (was
    # `test_default_window_matches_the_module_constant`, asserting
    # `ZONE_UNEMPLOYMENT_WINDOW_TICKS == 3` against a bare literal,
    # calling nothing): unlike `compute_zone_wage`, `compute_zone_
    # unemployment` has NO separate `window` parameter to decouple from
    # the constant -- the constant is read directly inside the query
    # (`tick__gt=tick - ZONE_UNEMPLOYMENT_WINDOW_TICKS`, half-open since
    # fix NEW-5), so there is no structural way for a default value to
    # drift away from it the way `compute_zone_wage`'s own
    # `window: int = ZONE_WAGE_WINDOW_TICKS` default could. The
    # constant's ACTUAL observable effect is already exhaustively,
    # genuinely exercised by three real, discriminating calls right above
    # this comment -- `test_wage_exactly_at_tick_minus_window_is_excluded`
    # (tick - 3, unemployed), `test_wage_at_the_new_lower_window_bound_
    # counts_as_employed` (tick - 2, employed), and
    # `test_wage_just_before_window_lower_bound_still_counts_as_
    # unemployed` (tick - 4, unemployed) -- so this test added zero
    # coverage beyond ceremony. Kept as a comment, not silently dropped,
    # per this session's own No Bug Left Behind discipline.

    @pytest.mark.django_db
    def test_query_count_is_bounded_regardless_of_agent_or_ledger_row_count(
        self, sim_with_zone, currency, django_assert_num_queries
    ):
        sim, zone = sim_with_zone
        agents = [_make_agent(sim, zone, f"Agent{i}", role="farmer") for i in range(5)]
        tick = 50
        for agent in agents[:3]:
            _make_wage(sim, currency, agent, tick=tick, amount=10.0)

        # 1 query for the role-holder denominator count, 1 query for the
        # unpaid-count (the wage-paid id set is embedded as a SQL
        # subquery, not a second round trip) -- bounded regardless of
        # agent or ledger row count.
        with django_assert_num_queries(2):
            compute_zone_unemployment(sim, zone, tick)


# ---------------------------------------------------------------------------
# compute_distance_cost (Plan 3, T032, user story 4)
# ---------------------------------------------------------------------------
#
# Conversion chain (pinned by these tests -- see compute_distance_cost's
# own docstring for the full unit-by-unit account): grid-unit distance
# between the two zone centers (math.hypot on Point.x/.y, matching
# agents/movement.py's own execute_movement) -> km (grid units *
# World.distance_scale meters-per-unit / 1000) -> ticks (km / (TRAVEL_
# SPEEDS["foot"] km/day * World.tick_duration_hours/24 days/tick)),
# ceiling-rounded to a whole number of ticks.


class TestComputeDistanceCost:
    """compute_distance_cost: whole-tick travel cost between two zone
    centers, reusing agents/movement.py's canonical km<->grid-unit
    conversion (never calculate_max_distance itself, which layers on
    health/stability/repression/terrain factors that do not belong in an
    abstract zone-to-zone cost).
    """

    @pytest.mark.django_db
    def test_same_zone_returns_zero(self, sim_with_zone):
        sim, zone = sim_with_zone

        cost = compute_distance_cost(zone, zone, zone.world)

        assert cost == 0

    @pytest.mark.django_db
    def test_zero_distance_between_distinct_zones_returns_zero(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        same_spot = _make_zone_at(world, 50, 50, "SameSpot")

        cost = compute_distance_cost(zone, same_spot, world)

        assert cost == 0

    @pytest.mark.django_db
    def test_matches_hand_computed_conversion_chain_at_default_world_scale(self, sim_with_zone):
        """World defaults: distance_scale=133.0 m/grid-unit,
        tick_duration_hours=24.0 (verified against the Zone/World fixture
        `sim_with_zone` builds, which does not override either field).

        Hand computation: grid distance = hypot(300, 400) = 500 (a 3-4-5
        triangle scaled by 100). distance_km = 500 * 133.0 / 1000 = 66.5.
        km_per_tick = 25.0 (TRAVEL_SPEEDS["foot"]) * (24.0 / 24.0) = 25.0.
        ticks = ceil(66.5 / 25.0) = ceil(2.66) = 3.
        """
        sim, zone = sim_with_zone
        world = zone.world
        assert world.distance_scale == pytest.approx(133.0)  # self-check: default
        assert world.tick_duration_hours == pytest.approx(24.0)  # self-check: default

        origin = _make_zone_at(world, 0, 0, "Origin")
        destination = _make_zone_at(world, 300, 400, "Destination")

        cost = compute_distance_cost(origin, destination, world)

        assert cost == 3

    @pytest.mark.django_db
    def test_exact_multiple_of_daily_range_does_not_round_up(self, sim_with_zone):
        """distance_scale=1000.0 (1 grid unit = 1 km exactly) isolates the
        ceiling behavior from the default scale's arithmetic. km_per_tick
        = 25.0 km/day * 1.0 day/tick = 25.0. A distance of EXACTLY 50.0 km
        (two full days of walking) must return 2, not 3.
        """
        sim, zone = sim_with_zone
        world = zone.world
        world.distance_scale = 1000.0
        world.save(update_fields=["distance_scale"])

        origin = _make_zone_at(world, 0, 0, "Origin")
        destination = _make_zone_at(world, 50, 0, "Destination")

        cost = compute_distance_cost(origin, destination, world)

        assert cost == 2

    @pytest.mark.django_db
    def test_any_partial_tick_rounds_up(self, sim_with_zone):
        """Same setup as the exact-multiple test above, but the distance
        is 50.1 km, 0.1 km past two full days -- must round UP to 3, not
        truncate to 2. This is the ceil() contract itself, isolated from
        the exact-multiple case.
        """
        sim, zone = sim_with_zone
        world = zone.world
        world.distance_scale = 1000.0
        world.save(update_fields=["distance_scale"])

        origin = _make_zone_at(world, 0, 0, "Origin")
        destination = _make_zone_at(world, 50.1, 0, "Destination")

        cost = compute_distance_cost(origin, destination, world)

        assert cost == 3

    @pytest.mark.django_db
    def test_tick_duration_hours_shortens_the_per_tick_range(self, sim_with_zone):
        """A half-length tick (tick_duration_hours=12.0, i.e. 0.5 days per
        tick) must HALVE the distance coverable per tick, not be ignored
        -- this is the preflight's own critical conversion (a 24x mistake
        would silently ignore this field entirely).

        distance_scale=1000.0 (1 grid unit = 1 km). km_per_tick = 25.0 *
        (12.0 / 24.0) = 12.5. A 25 km distance takes ceil(25 / 12.5) = 2
        ticks at this shortened tick length -- it would take only 1 tick
        if tick_duration_hours were (wrongly) ignored and treated as a
        full 24-hour day.
        """
        sim, zone = sim_with_zone
        world = zone.world
        world.distance_scale = 1000.0
        world.tick_duration_hours = 12.0
        world.save(update_fields=["distance_scale", "tick_duration_hours"])

        origin = _make_zone_at(world, 0, 0, "Origin")
        destination = _make_zone_at(world, 25, 0, "Destination")

        cost = compute_distance_cost(origin, destination, world)

        assert cost == 2

    @pytest.mark.django_db
    def test_returns_a_plain_int(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        origin = _make_zone_at(world, 0, 0, "Origin")
        destination = _make_zone_at(world, 300, 400, "Destination")

        cost = compute_distance_cost(origin, destination, world)

        assert isinstance(cost, int)


# ---------------------------------------------------------------------------
# compute_expected_gain (Plan 3, T033, user story 4)
# ---------------------------------------------------------------------------
#
# Pure arithmetic -- no database access, no fixtures needed for the
# formula itself. `E[gain_j] = (1 - unemployment_j) * wage_j -
# wage_current - distance_cost_j`, the declared operational variant of
# Harris & Todaro (1970) fixed by the design spec (Sezione 6) and
# implemented here VERBATIM, including its own known, UNCORRECTED
# dimensional inconsistency: `(1 - unemployment_j) * wage_j` and
# `wage_current` are a currency RATE (the design's own worked example
# reports "LVR/tick"), while `distance_cost_j` (T032's own return value)
# is a whole COUNT OF TICKS -- subtracting a tick count from a currency
# rate does not balance dimensionally. See `compute_expected_gain`'s own
# docstring for the full disclosure; this plan implements the CONVERGED
# design as specified and does NOT silently correct it -- that decision
# is reserved for the phase-6 audit (T046, tracked as handoff open
# question 11).
#
# The worked numbers below (wage_current=78.0, Paris wage_j=90.0,
# unemployment_j=0.08, Lyon wage_j=81.0, unemployment_j=0.12,
# distance_cost_j=3.0 for Lyon) are read directly off the design spec's
# own `migration_outlook` example (docs/superpowers/specs/2026-04-18-
# demography-design-it.md, Sezione 6): the differentials it prints
# ("Paris: +12 LVR/tick", "Lyon: +3 LVR/tick") are wage_j - wage_current,
# so wage_current = 78.0 is recovered from Paris's own stated result
# ("Expected gain... se ti muovi a Paris: +4.8 LVR/tick" == (1-0.08)*90 -
# wage_current - 0, solved for wage_current).


class TestComputeExpectedGain:
    """SUPERSEDED BY amendment A7 and by `test_migration_present_value.py`.

    This class used to pin the design's declared-but-not-endorsed formula,
    `(1 - u_j) * w_j - w_current - distance_cost_j`, including one test whose
    stated purpose was to make its dimensional inconsistency VISIBLE rather
    than latent -- a tick count subtracted from a money-per-tick, hidden in
    the design's own worked example because that example's distance cost is
    zero. The formula is now a discounted present value (Todaro 1969,
    Sjaastad 1962) and those pins describe a model that no longer exists.

    They are not re-pointed at the new formula: the replacement suite
    exercises it against the source's own published annuity factors, the
    tick-duration conversion, and the break-even distance the change moves,
    none of which this class was shaped to express. What survives here is the
    one property A7 explicitly leaves alone.
    """

    @pytest.mark.django_db
    def test_unemployment_weighting_is_still_harris_todaro(self):
        """Harris & Todaro (1970) remain the source of the employment-
        probability weighting on the destination wage, and only of that: A7
        removes the horizon they cannot license, not the weighting they can.
        """
        annuity = 1000.0
        certain = compute_expected_gain(0.0, 50.0, 30.0, 0, annuity)
        risky = compute_expected_gain(0.4, 50.0, 30.0, 0, annuity)
        assert certain == pytest.approx(annuity * 20.0, rel=1e-12)
        assert risky == pytest.approx(annuity * 0.0, abs=1e-9)


# `zone_stats` CONTRACT, as `build_migration_outlook` fixes it and as these
# tests pin it (designed by that task, not specified upstream):
#
#   {
#       "world": <World instance>,
#       "government_stability": <float, Government.stability>,
#       "zones": {zone_id: {"zone": <Zone>, "wage": <float>,
#                           "unemployment": <float>}, ...},
#   }
#
# It generalises "zone aggregates computed once per tick, never recomputed
# per agent" to EVERY per-tick constant the outlook needs: `Government` and
# `World` are one row per simulation each, exactly as safe to bundle as the
# zone aggregates, and bundling them is what lets the per-agent call cost
# ZERO database queries rather than merely zero zone queries.
#
# "Reachable zone", pinned here: every zone in `zone_stats["zones"]` other
# than the agent's own. No radius bound exists in the schema, and
# `compute_distance_cost` already prices every pair, so nothing is truly
# unreachable -- only expensive.


def _make_government(sim, stability=0.7):
    return Government.objects.create(simulation=sim, stability=stability)


class TestBuildMigrationOutlook:
    """build_migration_outlook: the per-agent migration_outlook block,
    built entirely from `zone_stats` with zero further database queries.
    """

    @pytest.mark.django_db
    def test_query_count_is_zero_for_the_per_agent_call(
        self, sim_with_zone, currency, django_assert_num_queries
    ):
        """PRIMARY test (per T034's own acceptance criterion): the
        per-agent call must add NO further queries -- not merely no zone
        queries, literally none, since `zone_stats` (built here via real
        T031 calls, OUTSIDE the asserted block, representing the
        once-per-tick precomputation) already carries every per-tick
        constant this function needs.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_other_zone(world)
        government = _make_government(sim)
        agent = _make_agent(sim, zone, "Agent")

        zone_stats = {
            "world": world,
            "government_stability": government.stability,
            "zones": {
                z.id: {
                    "zone": z,
                    "wage": compute_zone_wage(sim, z, tick=50),
                    "unemployment": compute_zone_unemployment(sim, z, tick=50),
                }
                for z in (zone, other_zone)
            },
        }

        with django_assert_num_queries(0):
            build_migration_outlook(agent, sim, tick=50, zone_stats=zone_stats)

    @pytest.mark.django_db
    def test_carries_all_four_metrics_per_reachable_zone(self, sim_with_zone):
        """Hand-computed: wage_current=78.0 (agent's own zone), wage_j=
        90.0 (other zone) -> wage_differential=12.0. unemployment_j=0.08.
        distance_cost: the other zone sits at a (300, 400) grid offset
        from the agent's zone (center (50, 50) from `sim_with_zone`) at
        the default World scale -- the same hand-verified 3-tick result
        `TestComputeDistanceCost.
        test_matches_hand_computed_conversion_chain_at_default_world_scale`
        pins.

        FOUR metrics, not five: amendment A10 moved stability out of the
        per-zone entry to outlook level, where it is reported once and named
        as a simulation value.

        The gain is now a present value (A7). At age 30 the agent has 32
        years of working life left, which at 24-hour ticks and 10% per annum
        is an annuity factor of 3501.218 ticks, so
        `3501.218 * [(1 - 0.08) * 90 - 78] - 3 * 78 = 16571.85`. Under the
        old form the same inputs gave 1.8 -- the per-tick flow advantage
        minus a bare tick count, which is what A7 replaced.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 350, 450, "OtherZone")  # (50,50) + (300,400)
        government = _make_government(sim, stability=0.7)
        agent = _make_agent(sim, zone, "Agent", age=30)

        zone_stats = {
            "world": world,
            "government_stability": government.stability,
            "zones": {
                zone.id: {"zone": zone, "wage": 78.0, "unemployment": 0.5},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.08},
            },
        }

        outlook = build_migration_outlook(agent, sim, tick=50, zone_stats=zone_stats)

        entry = outlook["reachable_zones"][other_zone.id]
        assert entry["wage_differential"] == pytest.approx(12.0)
        assert entry["unemployment"] == pytest.approx(0.08)
        assert entry["distance_cost"] == 3
        assert "zone_stability" not in entry
        assert outlook["government_stability"] == pytest.approx(0.7)
        assert entry["expected_gain"] == pytest.approx(16571.85, rel=1e-6)

    @pytest.mark.django_db
    def test_agents_own_zone_is_excluded_from_reachable_zones(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_other_zone(world)
        government = _make_government(sim)
        agent = _make_agent(sim, zone, "Agent")

        zone_stats = {
            "world": world,
            "government_stability": government.stability,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 60.0, "unemployment": 0.1},
            },
        }

        outlook = build_migration_outlook(agent, sim, tick=50, zone_stats=zone_stats)

        assert zone.id not in outlook["reachable_zones"]
        assert other_zone.id in outlook["reachable_zones"]

    @pytest.mark.django_db
    def test_reports_the_simulation_wide_stability_once_at_outlook_level(self, sim_with_zone):
        """PREFLIGHT point 1: there is no per-zone stability anywhere in
        the schema (`Government` is a `OneToOneField` to `Simulation`), and
        amendment A10 rules that the field is therefore a SIMULATION value
        rather than a zone one -- reported once, labelled, never copied into
        the per-zone entries and never replaced by a fabricated proxy.
        """
        sim, zone = sim_with_zone
        world = zone.world
        zone_b = _make_other_zone(world, "ZoneB")
        zone_c = _make_zone_at(world, 500, 500, "ZoneC")
        government = _make_government(sim, stability=0.42)
        agent = _make_agent(sim, zone, "Agent")

        zone_stats = {
            "world": world,
            "government_stability": government.stability,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                zone_b.id: {"zone": zone_b, "wage": 55.0, "unemployment": 0.2},
                zone_c.id: {"zone": zone_c, "wage": 45.0, "unemployment": 0.3},
            },
        }

        outlook = build_migration_outlook(agent, sim, tick=50, zone_stats=zone_stats)

        # Amendment A10 applied: reported ONCE, at outlook level, and named
        # for what it is. Repeating the same constant inside every
        # destination told a language model it was comparing zones on a
        # dimension where they are identical -- which is the defect, not the
        # absence of a per-zone signal.
        assert outlook["government_stability"] == pytest.approx(0.42)
        for entry in outlook["reachable_zones"].values():
            assert "zone_stability" not in entry

    @pytest.mark.django_db
    def test_reports_the_agents_current_zone_id(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_other_zone(world)
        government = _make_government(sim)
        agent = _make_agent(sim, zone, "Agent")

        zone_stats = {
            "world": world,
            "government_stability": government.stability,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 60.0, "unemployment": 0.1},
            },
        }

        outlook = build_migration_outlook(agent, sim, tick=50, zone_stats=zone_stats)

        assert outlook["current_zone_id"] == zone.id


# ---------------------------------------------------------------------------
# coordinate_family_migration (Plan 3, T035, user story 4, Mincer 1978)
# ---------------------------------------------------------------------------


class TestCoordinateFamilyMigration:
    """coordinate_family_migration: partner and minor children follow the
    decider into `target_zone` in the same tick (Mincer 1978), as a
    single persisting orchestrator call.
    """

    @pytest.mark.django_db
    def test_the_members_are_the_callers_to_supply(self, sim_with_zone):
        """The household is `context.household_keys`, derived once per tick
        by the caller that holds the whole population. A fallback that
        derives it here again had no production caller and cost three reads,
        one of them population-sized, so `members` is required."""
        sim, zone = sim_with_zone
        target_zone = _make_other_zone(zone.world)
        agent = _make_agent(sim, zone, "Agent")

        with pytest.raises(TypeError, match="members"):
            coordinate_family_migration(agent, target_zone, tick=50)

    @pytest.mark.django_db
    def test_movers_location_falls_back_to_target_zone_center_without_rng_fix_i12(
        self, sim_with_zone
    ):
        """Fix I-12: `agents/movement.py`'s `execute_movement` treats
        `zone` and `location` as a matched pair -- any spatial consumer
        reading `location` expects it to sit inside whatever `zone` names.
        Every `_make_agent` fixture defaults `location` to Point(50, 50),
        which happens to equal `sim_with_zone`'s OWN zone center -- so a
        mover whose `location` is never rewritten stays stuck there even
        after their `zone` FK changes to `target_zone` (center (250,
        250), see `_make_other_zone`), a direct contradiction between the
        two fields. Without an `rng` (this function's default -- no
        caller-supplied seeded stream), the fix falls back to the exact
        `target_zone.center` point: no randomness needed, and strictly
        better than the pre-fix silence.
        """
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        partner = _make_agent(sim, zone, "Partner")
        form_couple(agent, partner, formed_at_tick=1)
        minor_child = _make_agent(sim, zone, "MinorChild", parent_agent=agent, age=10)

        coordinate_family_migration(agent, target_zone, tick=50, members=[partner, minor_child])

        partner.refresh_from_db()
        minor_child.refresh_from_db()
        assert partner.location.x == pytest.approx(target_zone.center.x)
        assert partner.location.y == pytest.approx(target_zone.center.y)
        assert minor_child.location.x == pytest.approx(target_zone.center.x)
        assert minor_child.location.y == pytest.approx(target_zone.center.y)

    @pytest.mark.django_db
    def test_movers_location_is_scattered_within_the_target_zone_when_rng_is_supplied_fix_i12(
        self, sim_with_zone
    ):
        """Fix I-12: when the caller supplies a seeded `rng` (the
        production path -- `process_emergency_flight` threads one
        through), movers land at a SCATTERED position around
        `target_zone`'s center, reusing `agents/movement.py`'s own
        arrival-scatter convention (`_ARRIVAL_SCATTER_RANGE`) rather than
        clustering every mover on the exact centroid.
        """
        from epocha.apps.agents.movement import _ARRIVAL_SCATTER_RANGE
        from epocha.apps.demography.rng import get_seeded_rng

        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        partner = _make_agent(sim, zone, "Partner")
        form_couple(agent, partner, formed_at_tick=1)

        rng = get_seeded_rng(sim, tick=50, phase="migration")
        coordinate_family_migration(agent, target_zone, tick=50, rng=rng, members=[partner])

        partner.refresh_from_db()
        dx = partner.location.x - target_zone.center.x
        dy = partner.location.y - target_zone.center.y
        assert abs(dx) <= _ARRIVAL_SCATTER_RANGE
        assert abs(dy) <= _ARRIVAL_SCATTER_RANGE
        # Scattered, not pinned exactly to the centroid (astronomically
        # unlikely to land on it by chance -- this is the discriminating
        # assertion between the "no rng" fallback above and this path).
        assert (dx, dy) != (0.0, 0.0)

    @pytest.mark.django_db
    def test_movers_location_scatter_is_deterministic_given_the_same_seeded_rng_fix_i12(
        self, sim_with_zone
    ):
        """Fix I-12: the scatter draw must come from the module's own
        seeded determinism discipline (`demography.rng.get_seeded_rng`),
        never an unseeded `random` call -- two independently-derived RNGs
        for the SAME (simulation, tick, phase) reproduce the identical
        scattered coordinate.
        """
        from epocha.apps.demography.rng import get_seeded_rng

        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)

        agent_a = _make_agent(sim, zone, "AgentA")
        partner_a = _make_agent(sim, zone, "PartnerA")
        form_couple(agent_a, partner_a, formed_at_tick=1)
        agent_b = _make_agent(sim, zone, "AgentB")
        partner_b = _make_agent(sim, zone, "PartnerB")
        form_couple(agent_b, partner_b, formed_at_tick=1)

        rng_one = get_seeded_rng(sim, tick=50, phase="migration")
        coordinate_family_migration(agent_a, target_zone, tick=50, rng=rng_one, members=[partner_a])
        rng_two = get_seeded_rng(sim, tick=50, phase="migration")
        coordinate_family_migration(agent_b, target_zone, tick=50, rng=rng_two, members=[partner_b])

        partner_a.refresh_from_db()
        partner_b.refresh_from_db()
        assert partner_a.location.x == pytest.approx(partner_b.location.x)
        assert partner_a.location.y == pytest.approx(partner_b.location.y)

    @pytest.mark.django_db
    def test_return_value_matches_household_members_in_the_event_payload(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        partner = _make_agent(sim, zone, "Partner")
        form_couple(agent, partner, formed_at_tick=1)
        minor_child = _make_agent(sim, zone, "MinorChild", parent_agent=agent, age=10)

        result = coordinate_family_migration(
            agent, target_zone, tick=50, members=[partner, minor_child]
        )

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION, primary_agent=agent
        )
        assert result == [partner.id, minor_child.id]
        assert event.payload["household_members"] == result

    @pytest.mark.django_db
    def test_single_migration_event_has_the_documented_payload_shape(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        partner = _make_agent(sim, zone, "Partner")
        form_couple(agent, partner, formed_at_tick=1)

        coordinate_family_migration(agent, target_zone, tick=50, members=[partner])

        events = DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION, primary_agent=agent
        )
        assert events.count() == 1
        event = events.get()
        assert event.tick == 50
        assert event.payload["from_zone"] == zone.id
        assert event.payload["to_zone"] == target_zone.id
        assert event.payload["reason"] == "voluntary"
        assert event.payload["household_members"] == [partner.id]

    @pytest.mark.django_db
    def test_no_decision_log_rows_or_extra_events_are_created_for_minors(self, sim_with_zone):
        """Pins the absence side of "minors are not called to the
        decision loop": no `DecisionLog` row and no additional
        `DemographyEvent` exist for the minor child -- enforcement of the
        decision loop itself (i.e. never OFFERING a minor a `move_to`
        choice) is Plan 4 orchestrator's responsibility, not asserted
        here; this function simply never creates either kind of row for
        anyone but the single household-level MIGRATION event.
        """
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        minor_child = _make_agent(sim, zone, "MinorChild", parent_agent=agent, age=10)

        coordinate_family_migration(agent, target_zone, tick=50, members=[minor_child])

        assert not DecisionLog.objects.filter(agent=minor_child).exists()
        assert (
            DemographyEvent.objects.filter(
                simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
            ).count()
            == 1
        )

    @pytest.mark.django_db
    def test_empty_household_creates_no_event_and_returns_empty_list(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")

        result = coordinate_family_migration(agent, target_zone, tick=50, members=[])

        assert result == []
        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        ).exists()

    @pytest.mark.django_db
    def test_query_count_is_bounded_not_per_child(self, sim_with_zone, django_assert_num_queries):
        sim, zone = sim_with_zone
        world = zone.world
        target_zone = _make_other_zone(world)
        agent = _make_agent(sim, zone, "Agent")
        partner = _make_agent(sim, zone, "Partner")
        form_couple(agent, partner, formed_at_tick=1)
        children = [
            _make_agent(sim, zone, f"MinorChild{i}", parent_agent=agent, age=10) for i in range(5)
        ]

        # bulk_update (1) + event create (1) = 2, whatever the household size.
        with django_assert_num_queries(2):
            coordinate_family_migration(agent, target_zone, tick=50, members=[partner, *children])


# ---------------------------------------------------------------------------
# _resolve_flight_decision (Plan 3, T036/T037, user story 5). O'Rourke,
# K.H. (1994) grounds forced, survival-driven migration (the Irish
# Famine as the calibration target); Simon, H.A. (1955) grounds bounded
# rationality -- below a survival threshold, deliberation itself is
# bypassed, not merely accelerated.
#
# The subsistence threshold fixture below (GoodCategory + ZoneEconomy)
# mirrors the exact pattern already established in
# demography/tests/test_context.py's own compute_subsistence_threshold
# tests: base_price=10.0, price_elasticity=0.3, market_prices={"FOOD":
# 5.0} -> threshold = 5.0 * SUBSISTENCE_NEED_PER_AGENT(1.0) = 5.0.


def _make_subsistence_threshold_of_five(sim, zone):
    """Sets up a GoodCategory + ZoneEconomy pair yielding
    compute_subsistence_threshold(sim, zone) == 5.0. Mirrors
    test_context.py's own fixture pattern exactly.
    """
    good = GoodCategory.objects.create(
        simulation=sim,
        code="FOOD",
        name="Food",
        is_essential=True,
        base_price=10.0,
        price_elasticity=0.3,
    )
    ZoneEconomy.objects.create(zone=zone, market_prices={good.code: 5.0})


def _flight_template(flight_trigger_ticks=30):
    """The one template slice `_resolve_flight_decision` reads."""
    return {"migration": {"flight_trigger_ticks": flight_trigger_ticks}}


class TestResolveFlightDecision:
    """_resolve_flight_decision: fires ONLY when all three conditions
    hold simultaneously (fix I-5's third condition is what separates
    flight from the trapped case). Condition 1 arrives as
    `under_subsistence`, answered by the tick of the household through
    `context.starving_households`, whose boundary `test_context.py` pins.
    """

    @pytest.mark.django_db
    def test_fires_when_all_three_conditions_hold(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")  # same center: 0 distance cost
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=True,
        )[1]

        assert target == other_zone

    @pytest.mark.django_db
    def test_does_not_fire_when_wealth_is_not_below_threshold(self, sim_with_zone):
        """Two of three: ticks-under-subsistence and a positive-gain zone
        both hold, but the household is NOT under subsistence -- and then
        the preconditions are not met either, so this is not the trapped
        case.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        agent = _make_agent(sim, zone, "Agent", wealth=10.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        decision = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=False,
        )

        assert decision == (False, None)

    @pytest.mark.django_db
    def test_does_not_fire_when_ticks_under_subsistence_is_below_the_trigger(self, sim_with_zone):
        """Two of three: wealth-below-threshold and a positive-gain zone
        both hold, but consecutive_ticks_under_subsistence has not yet
        reached the template's flight_trigger_ticks.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            29,  # one short of the trigger
            under_subsistence=True,
        )[1]

        assert target is None

    @pytest.mark.django_db
    def test_does_not_fire_when_no_zone_offers_positive_gain_fix_i5_trapped_case(
        self, sim_with_zone
    ):
        """THE fix I-5 test: two of three hold -- wealth is below
        threshold AND the ticks-under-subsistence trigger is met -- but
        EVERY reachable zone's expected gain is non-positive. This is the
        TRAPPED case: T038/T039 (a later task) emits TRAPPED_CRISIS for
        exactly this state. If this function fired here instead, the
        trapped-crisis phenomenon would never be observable -- conflating
        the two would silently erase it.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone_a = _make_zone_at(world, 50, 50, "OtherZoneA")
        other_zone_b = _make_zone_at(world, 50, 50, "OtherZoneB")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                # Both candidate zones are WORSE than staying: negative
                # expected gain each, so no positive-gain zone exists.
                other_zone_a.id: {"zone": other_zone_a, "wage": 50.0, "unemployment": 0.5},
                other_zone_b.id: {"zone": other_zone_b, "wage": 40.0, "unemployment": 0.2},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=True,
        )[1]

        assert target is None

    @pytest.mark.django_db
    def test_returns_the_highest_gain_zone_among_several_positive_options(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        low_gain_zone = _make_zone_at(world, 50, 50, "LowGainZone")
        best_gain_zone = _make_zone_at(world, 50, 50, "BestGainZone")
        mid_gain_zone = _make_zone_at(world, 50, 50, "MidGainZone")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                # expected_gain = (1-0.0)*wage - 50.0 - 0
                low_gain_zone.id: {"zone": low_gain_zone, "wage": 60.0, "unemployment": 0.0},  # 10
                best_gain_zone.id: {
                    "zone": best_gain_zone,
                    "wage": 90.0,
                    "unemployment": 0.0,
                },  # 40
                mid_gain_zone.id: {"zone": mid_gain_zone, "wage": 75.0, "unemployment": 0.0},  # 25
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=True,
        )[1]

        assert target == best_gain_zone

    @pytest.mark.django_db
    def test_tie_break_is_zone_id_ascending(self, sim_with_zone):
        """Module convention (per T024's sibling tiebreak and this
        module's own established ordering discipline): equal expected
        gain breaks by zone id ascending.
        """
        sim, zone = sim_with_zone
        world = zone.world
        # Created in reverse id order so the lower-id zone is NOT simply
        # "whichever was inserted last" -- if the tiebreak silently
        # depended on insertion/iteration order instead of an explicit
        # id sort, this would catch it.
        higher_id_zone = _make_zone_at(world, 50, 50, "HigherIdZone")
        lower_id_zone = _make_zone_at(world, 50, 50, "LowerIdZoneCreatedSecond")
        assert higher_id_zone.id < lower_id_zone.id  # self-check on creation order

        # Re-fetch by explicit id comparison rather than trusting creation
        # order, since the ids ultimately decide the tiebreak, not which
        # variable name was used.
        ordered_pair = sorted([higher_id_zone, lower_id_zone], key=lambda z: z.id)
        expected_winner = ordered_pair[0]

        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                higher_id_zone.id: {"zone": higher_id_zone, "wage": 90.0, "unemployment": 0.0},
                lower_id_zone.id: {"zone": lower_id_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=True,
        )[1]

        assert target == expected_winner

    @pytest.mark.django_db
    def test_flight_trigger_ticks_is_read_from_the_template_not_hardcoded(self, sim_with_zone):
        """PREFLIGHT point 1: flight_trigger_ticks is 20 for industrial,
        10 for modern_democracy (verified against both template JSON
        files) -- NOT universally 30. With
        consecutive_ticks_under_subsistence=15, the SAME agent state
        fires under modern_democracy (15 >= 10) but does not fire under
        industrial (15 < 20), proving the value is actually read from the
        template rather than a hardcoded default.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        industrial_template = load_template("industrial")
        assert industrial_template["migration"]["flight_trigger_ticks"] == 20  # self-check

        modern_template = load_template("modern_democracy")
        assert modern_template["migration"]["flight_trigger_ticks"] == 10  # self-check

        target_under_industrial = _resolve_flight_decision(
            agent,
            sim,
            50,
            industrial_template,
            zone_stats,
            15,
            under_subsistence=True,
        )[1]
        target_under_modern = _resolve_flight_decision(
            agent,
            sim,
            50,
            modern_template,
            zone_stats,
            15,
            under_subsistence=True,
        )[1]

        assert target_under_industrial is None
        assert target_under_modern == other_zone

    @pytest.mark.django_db
    def test_ticks_exactly_at_trigger_fires(self, sim_with_zone):
        """Boundary: `consecutive_ticks_under_subsistence >=
        flight_trigger_ticks` is inclusive -- exactly at the trigger
        value fires.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,  # exactly the trigger
            under_subsistence=True,
        )[1]

        assert target == other_zone

    @pytest.mark.django_db
    def test_returns_none_when_no_reachable_zone_exists(self, sim_with_zone):
        sim, zone = sim_with_zone
        world = zone.world
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
            },
        }

        target = _resolve_flight_decision(
            agent,
            sim,
            50,
            _flight_template(30),
            zone_stats,
            30,
            under_subsistence=True,
        )[1]

        assert target is None

    @pytest.mark.django_db
    def test_the_decision_issues_no_query(self, sim_with_zone, django_assert_num_queries):
        """Per PREFLIGHT point 6: this runs once per household per tick, so
        it must read nothing `zone_stats` does not already carry. Condition
        1 arrives answered and condition 3 is `build_migration_outlook`, a
        zero-query call (T034), so the whole decision costs nothing.
        """
        sim, zone = sim_with_zone
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        zone_stats = {
            "world": world,
            "government_stability": 0.5,
            "zones": {
                zone.id: {"zone": zone, "wage": 50.0, "unemployment": 0.1},
                other_zone.id: {"zone": other_zone, "wage": 90.0, "unemployment": 0.0},
            },
        }

        with django_assert_num_queries(0):
            _resolve_flight_decision(
                agent,
                sim,
                50,
                _flight_template(30),
                zone_stats,
                30,
                under_subsistence=True,
            )


# ---------------------------------------------------------------------------
# process_emergency_flight (Plan 3, T038/T039, user story 5 closing task).
# Design spec Sezione 6, "Emergency flight" and "Broadcast di mass
# flight". This is the Plan 4 orchestrator step 5 entry point (decision
# D3: no global state, every input passed explicitly).
#
# MASS-FLIGHT DENOMINATOR AND WINDOW (PINNED HERE, not specified
# precisely upstream -- a threshold whose denominator is ambiguous is not
# reproducible, per the task's own instruction): the denominator is each
# zone's LIVING population captured ONCE, at the START of this call,
# BEFORE any of this tick's flights execute -- the "baseline" a fleeing
# fraction is naturally measured against (measuring against the
# POST-flight, already-depleted population would inflate the fraction
# for the exact same underlying event). The numerator is every distinct
# agent who fled that zone via emergency flight (`DemographyEvent
# payload__reason="emergency_flight"`) with `tick` in the CLOSED-OPEN
# window `[tick - flight_trigger_ticks, tick)` for HISTORICAL flights
# (already persisted by earlier calls) PLUS every agent fleeing in THIS
# call (`tick` itself) -- i.e. exactly the flight_trigger_ticks-tick
# rolling window the design's own "fugge entro flight_trigger_ticks"
# wording describes. The threshold itself is STRICT: `> 0.30`, not `>=`.
#
# TRAPPED-VS-FLIGHT EXPOSURE: `process_emergency_flight` calls the
# private `_resolve_flight_decision` (see its docstring), getting BOTH
# `meets_preconditions` (conditions 1+2) and `target_zone` (the flight
# decision) from ONE call -- trapped is exactly `meets_preconditions and
# target_zone is None`.
#
# MISS-3 PROPAGATION SCOPE (an interpretive choice, flagged like the
# others made throughout this plan): "altri agenti testimoni" (OTHER
# witnessing agents) in the design's own rationale sentence reads as
# excluding the trapped agent from their own crisis's public-memory
# recipients -- they are living it, not witnessing it as public news.
# Pinned by `test_trapped_agent_does_not_receive_a_public_memory_about_
# their_own_crisis` below.


def _make_trapped_agent_setup(sim, zone, wealth=4.0, name="TrappedAgent"):
    """A starving agent with NO wage data anywhere. USED ALONE, on a
    world with no OTHER zone (the common case in this class), this hits
    `_resolve_flight_decision`'s `if not reachable_zones: return True,
    None` shortcut -- there is nowhere to compute a gain FOR, not a gain
    of 0.0 at every zone (a claim this docstring made before the phase-6
    re-audit and which was never actually true: an empty `reachable_
    zones` dict never reaches the `best_entry["expected_gain"] <= 0.0`
    comparison at all). Either way the trapped path fires for any agent
    meeting the wealth/ticks preconditions -- see
    `test_trapped_when_reachable_zone_is_strictly_worse_not_merely_absent`
    and `test_trapped_when_reachable_zone_is_exactly_break_even_pins_the_
    lte_boundary` below for tests that add a SECOND zone and reach the
    comparison branch genuinely. Requires `_make_subsistence_threshold_
    of_five` to have been called for `zone` first.
    """
    return _make_agent(sim, zone, name, wealth=wealth)


class TestProcessEmergencyFlightFlees:
    """A triggered flight migrates to the highest-gain zone, bypassing
    the LLM, applies family coordination, and writes the fleeing agent's
    own memory at emotional_weight=0.85.
    """

    @pytest.mark.django_db
    def test_triggered_flight_migrates_to_the_highest_gain_zone(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")  # 0 distance cost
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)  # wage(other) = 250/(1*5) = 50.0
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        agent.refresh_from_db()
        assert agent.zone_id == other_zone.id

    @pytest.mark.django_db
    def test_triggered_flight_applies_family_coordination(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)
        # Penniless, so the HOUSEHOLD starves: the flight condition is the
        # household's since round 10 of the phase-6 gate, and a partner
        # holding 100.0 would keep this household home.
        partner = _make_agent(sim, zone, "Partner", wealth=0.0)
        form_couple(agent, partner, formed_at_tick=1)
        minor_child = _make_agent(sim, zone, "MinorChild", parent_agent=agent, age=10, wealth=0.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        partner.refresh_from_db()
        minor_child.refresh_from_db()
        assert partner.zone_id == other_zone.id
        assert minor_child.zone_id == other_zone.id

    @pytest.mark.django_db
    def test_triggered_flight_relocates_location_alongside_zone_fix_i12(self, sim_with_zone):
        """Fix I-12, the second call site (`migration.py:1261`, the
        `agents_to_relocate` bulk_update): the FLEEING agent's own
        `location`, not only their household's, must move with `zone` --
        `process_emergency_flight` bypasses `agents/movement.py`'s
        `execute_movement` entirely for the decider (it sets `zone`
        directly), so nothing else in this call graph ever touches their
        `location`. `other_zone` sits at a DIFFERENT center than the
        origin zone's default agent location (Point(50, 50), see
        `_make_agent`) specifically so a stale location is observable.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 300, 300, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)
        # Penniless, so the HOUSEHOLD starves: the flight condition is the
        # household's since round 10 of the phase-6 gate, and a partner
        # holding 100.0 would keep this household home.
        partner = _make_agent(sim, zone, "Partner", wealth=0.0)
        form_couple(agent, partner, formed_at_tick=1)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        agent.refresh_from_db()
        partner.refresh_from_db()
        for mover, label in ((agent, "agent"), (partner, "partner")):
            distance_to_target_center = mover.location.distance(other_zone.center)
            distance_to_origin_default = mover.location.distance(Point(50, 50))
            assert distance_to_target_center < distance_to_origin_default, (
                f"{label}'s location did not move toward the target zone"
            )

    @pytest.mark.django_db
    def test_triggered_flight_writes_a_memory_at_weight_0_85(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        memory = Memory.objects.get(agent=agent, origin_agent=agent)
        assert memory.emotional_weight == pytest.approx(EMERGENCY_FLIGHT_MEMORY_WEIGHT)
        assert memory.emotional_weight == pytest.approx(0.85)
        assert memory.source_type == Memory.SourceType.DIRECT

    @pytest.mark.django_db
    def test_triggered_flight_bypasses_the_llm_no_decision_log_row(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        assert not DecisionLog.objects.filter(agent=agent).exists()

    @pytest.mark.django_db
    def test_flight_emits_a_migration_event_with_emergency_flight_reason(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_agent(sim, zone, "Agent", wealth=4.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION, primary_agent=agent
        )
        assert event.payload["reason"] == "emergency_flight"
        assert event.payload["from_zone"] == zone.id
        assert event.payload["to_zone"] == other_zone.id


def _flight_world(sim, zone):
    """A world where flight from `zone` pays: a second zone at zero distance
    with a positive wage, and a subsistence threshold of 5.0 in `zone`.

    Returns the destination zone. The worker who earns the wage lives
    there and is solvent, so they never enter a household under test.
    """
    _make_government(sim)
    other_zone = _make_zone_at(zone.world, 50, 50, "OtherZone")
    currency = Currency.objects.create(
        simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
    )
    worker = _make_agent(sim, other_zone, "Worker", role="")
    _make_wage(sim, currency, worker, tick=50, amount=250.0)
    _make_subsistence_threshold_of_five(sim, zone)
    return other_zone


class TestEmergencyFlightMovesTheHousehold:
    """Flight is decided and executed per HOUSEHOLD, as `household_keys`
    defines it, not per individual.

    Found by round 10 of the phase-6 gate. The starvation counter became a
    household predicate at the closure review, so every member of an
    insolvent household reaches `flight_trigger_ticks` on the same tick --
    but `process_emergency_flight` still evaluated each agent as an
    autonomous migrant, and the Sjaastad horizon is longest precisely for a
    child: a sixty-three-year-old guardian was trapped while her ten-year-old
    ward fled alone and tripped mass flight by herself (F1). And the members
    who DID follow a decider came from a second, hand-built definition of the
    household -- partner plus own children -- that disagreed with
    `household_keys` on wards, stepchildren and married minors (F2).
    """

    @pytest.mark.django_db
    def test_a_dependent_minor_is_not_evaluated_on_its_own(self, sim_with_zone):
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        guardian = _make_agent(sim, zone, "Tutrice", age=63, wealth=0.0)
        ward = _make_agent(sim, zone, "Pupilla", age=10, wealth=0.0, caretaker_agent=guardian)
        _set_starvation_counters({guardian.id: 30, ward.id: 30})

        process_emergency_flight(sim, tick=50)

        ward.refresh_from_db()
        assert ward.zone_id == zone.id, "a ten-year-old fled on her own"
        assert other_zone.id != zone.id
        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        ).exists()
        trapped = set(
            DemographyEvent.objects.filter(
                simulation=sim, event_type=DemographyEvent.EventType.TRAPPED_CRISIS
            ).values_list("primary_agent_id", flat=True)
        )
        assert trapped == {guardian.id, ward.id}, (
            "every member of a trapped household is trapped, and each keeps "
            "their own TRAPPED_CRISIS record"
        )
        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        ).exists()

    @pytest.mark.django_db
    def test_a_ward_leaves_with_her_guardian(self, sim_with_zone):
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        guardian = _make_agent(sim, zone, "Tutore", age=40, wealth=0.0)
        ward = _make_agent(sim, zone, "Pupillo", age=10, wealth=0.0, caretaker_agent=guardian)
        _set_starvation_counters({guardian.id: 30, ward.id: 30})

        process_emergency_flight(sim, tick=50)

        ward.refresh_from_db()
        assert ward.zone_id == other_zone.id, "the guardian fled and left the ward behind"
        events = DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        )
        assert [(e.primary_agent_id, e.payload["household_members"]) for e in events] == [
            (guardian.id, [ward.id])
        ]

    @pytest.mark.django_db
    def test_a_stepchild_leaves_with_the_household(self, sim_with_zone):
        """The child is the second partner's only: the decider, the partner
        with the lower id, is not her parent."""
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Patrigno", age=40, wealth=0.0)
        mother = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, mother, formed_at_tick=1)
        stepchild = _make_agent(sim, zone, "Figliastra", age=8, wealth=0.0, parent_agent=mother)
        _set_starvation_counters({decider.id: 30, mother.id: 30, stepchild.id: 30})

        process_emergency_flight(sim, tick=50)

        for member in (decider, mother, stepchild):
            member.refresh_from_db()
            assert member.zone_id == other_zone.id, f"{member.name} was left behind"
        # Arriving in the right zone is not enough: before the fix the
        # stepchild got there by fleeing ALONE, as her own migrant, which
        # left every zone assertion above green. One household, one event.
        events = DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        )
        # In moving order: the partner first, then the dependents.
        assert [(e.primary_agent_id, e.payload["household_members"]) for e in events] == [
            (decider.id, [mother.id, stepchild.id])
        ]

    @pytest.mark.django_db
    def test_the_payload_lists_the_partner_then_the_dependents_oldest_first(self, sim_with_zone):
        """`payload["household_members"]` is in moving order: the partner,
        then the dependents oldest-first by `birth_tick`. The children are
        created youngest first, so their ids run against their ages and an
        order by id alone would read reversed. Round 11 of the phase-6 gate
        left this order without a witness (mutation M10 survived)."""
        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        youngest = _make_agent(sim, zone, "Piccola", age=3, wealth=0.0, parent_agent=partner)
        middle = _make_agent(sim, zone, "Media", age=7, wealth=0.0, parent_agent=partner)
        eldest = _make_agent(sim, zone, "Grande", age=12, wealth=0.0, parent_agent=partner)
        _set_starvation_counters(
            {
                decider.id: 30,
                partner.id: 30,
                youngest.id: 30,
                middle.id: 30,
                eldest.id: 30,
            }
        )

        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        )
        assert event.primary_agent_id == decider.id
        assert event.payload["household_members"] == [
            partner.id,
            eldest.id,
            middle.id,
            youngest.id,
        ]

    @pytest.mark.django_db
    def test_an_adult_child_decides_alone_and_stays(self, sim_with_zone):
        """Design spec: "I figli adulti decidono indipendentemente". A fed
        adult son is his own household, so his parent's flight leaves him."""
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        parent = _make_agent(sim, zone, "Genitore", age=50, wealth=0.0)
        son = _make_agent(sim, zone, "FiglioAdulto", age=20, wealth=100.0, parent_agent=parent)
        _set_starvation_counters({parent.id: 30})

        process_emergency_flight(sim, tick=50)

        parent.refresh_from_db()
        son.refresh_from_db()
        assert parent.zone_id == other_zone.id
        assert son.zone_id == zone.id
        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        )
        assert event.payload["household_members"] == []

    @pytest.mark.django_db
    def test_the_dead_do_not_move(self, sim_with_zone):
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        widow = _make_agent(sim, zone, "Vedova", age=40, wealth=0.0)
        late_husband = _make_agent(
            sim, zone, "Marito", wealth=0.0, gender=Agent.Gender.MALE, is_alive=False
        )
        form_couple(widow, late_husband, formed_at_tick=1)
        dead_child = _make_agent(
            sim, zone, "FiglioMorto", age=10, wealth=0.0, parent_agent=widow, is_alive=False
        )
        _set_starvation_counters({widow.id: 30})

        process_emergency_flight(sim, tick=50)

        widow.refresh_from_db()
        assert widow.zone_id == other_zone.id
        for dead in (late_husband, dead_child):
            dead.refresh_from_db()
            assert dead.zone_id == zone.id, f"{dead.name} moved after death"
        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        )
        assert event.payload["household_members"] == []

    @pytest.mark.django_db
    def test_every_member_who_fled_remembers_it_first_hand(self, sim_with_zone):
        """Design spec Sezione 6, effect 3: the flight memory is written per
        fleeing agent. The partner and the child lived the same flight as the
        decider, and the memory names the decider as its origin, the one
        household decision it records."""
        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        child = _make_agent(sim, zone, "Figlia", age=8, wealth=0.0, parent_agent=partner)
        _set_starvation_counters({decider.id: 30, partner.id: 30, child.id: 30})

        process_emergency_flight(sim, tick=50)

        remembered = Memory.objects.filter(
            source_type=Memory.SourceType.DIRECT,
            emotional_weight=EMERGENCY_FLIGHT_MEMORY_WEIGHT,
            tick_created=50,
        )
        assert sorted(remembered.values_list("agent_id", "origin_agent_id")) == sorted(
            (member.id, decider.id) for member in (decider, partner, child)
        )

    @pytest.mark.django_db
    def test_a_household_flight_reaches_a_neighbour_once(self, sim_with_zone):
        """The flight memory is written per member with the decider as its
        origin, and hearsay is deduplicated by origin and tick
        (`information_flow._propagate_memory`). A neighbour who knows the
        whole household therefore hears of its flight once, not once per
        member: the propagation does not multiply by the household size."""
        from epocha.apps.agents.information_flow import propagate_information
        from epocha.apps.agents.models import Relationship

        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        neighbour = _make_agent(sim, zone, "Vicina", wealth=100.0)
        for member in (decider, partner):
            Relationship.objects.create(
                agent_from=member,
                agent_to=neighbour,
                relation_type="friendship",
                strength=0.7,
                sentiment=0.6,
                since_tick=0,
            )
        _set_starvation_counters({decider.id: 30, partner.id: 30})

        process_emergency_flight(sim, tick=50)
        propagate_information(sim, tick=50)

        heard = Memory.objects.filter(
            agent=neighbour,
            origin_agent=decider,
            source_type__in=[Memory.SourceType.HEARSAY, Memory.SourceType.RUMOR],
        )
        assert heard.count() == 1

    @pytest.mark.django_db
    def test_the_partner_does_not_hear_of_her_own_flight(self, sim_with_zone):
        """Round 12 of the phase-6 gate (F2): the partner who fled holds a
        first-hand memory of the flight, and the hearsay dedup of
        `information_flow._propagate_memory` looked only at hearsay and
        rumor, so the decider's memory reached her again as hearsay of her
        own flight. Whoever already remembers an origin's tick first hand
        is already informed of it."""
        from epocha.apps.agents.information_flow import propagate_information
        from epocha.apps.agents.models import Relationship

        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        Relationship.objects.create(
            agent_from=decider,
            agent_to=partner,
            relation_type="family",
            strength=0.9,
            sentiment=0.8,
            since_tick=0,
        )
        _set_starvation_counters({decider.id: 30, partner.id: 30})

        process_emergency_flight(sim, tick=50)
        propagate_information(sim, tick=50)

        remembered = Memory.objects.filter(agent=partner, origin_agent=decider)
        assert list(remembered.values_list("source_type", flat=True)) == [Memory.SourceType.DIRECT]

    @pytest.mark.django_db
    def test_the_partner_is_not_told_of_her_own_flight_the_next_tick(self, sim_with_zone):
        """Round 13 of the phase-6 gate (R13-1): the round-12 dedup matched a
        first-hand memory on the current tick only. The partner's own flight
        memory reaches her friend as hearsay at tick 50; at tick 51 the
        friend's hearsay became a rumor, and the partner, whose first-hand
        memory dates from tick 50, heard of her own flight as a rumor. The
        witness of round 12 ran one propagation and could not see it."""
        from epocha.apps.agents.information_flow import propagate_information

        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        friend = _make_agent(sim, zone, "Amica", age=35)
        _befriend(partner, friend)
        _set_starvation_counters({decider.id: 30, partner.id: 30})

        process_emergency_flight(sim, tick=50)
        propagate_information(sim, tick=50)
        propagate_information(sim, tick=51)

        assert Memory.objects.filter(
            agent=friend, origin_agent=decider, source_type=Memory.SourceType.HEARSAY
        ).exists(), "the flight never left the household: the witness proves nothing"
        remembered = Memory.objects.filter(agent=partner, origin_agent=decider)
        assert list(remembered.values_list("source_type", flat=True)) == [Memory.SourceType.DIRECT]

    @pytest.mark.django_db
    def test_the_partner_is_not_told_of_her_own_flight_while_it_travels(self, sim_with_zone):
        """The same over the whole propagation lifetime of a first-hand
        event: with the default three hops the last rumor of a tick-50 event
        is written at tick 52. In a triangle (partner, two friends who know
        each other) a friend holds a tick-51 rumor at tick 52, so a window
        one tick shorter than the lifetime lets the flight back to her."""
        from epocha.apps.agents.information_flow import propagate_information

        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        decider = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        partner = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(decider, partner, formed_at_tick=1)
        first = _make_agent(sim, zone, "Prima", age=35)
        second = _make_agent(sim, zone, "Seconda", age=36)
        _befriend(partner, first)
        _befriend(partner, second)
        _befriend(first, second)
        _set_starvation_counters({decider.id: 30, partner.id: 30})

        process_emergency_flight(sim, tick=50)
        for tick in range(50, 54):
            propagate_information(sim, tick=tick)

        assert Memory.objects.filter(
            agent=first, origin_agent=decider, source_type=Memory.SourceType.RUMOR, tick_created=52
        ).exists(), "the flight did not travel to the last hop: the witness proves nothing"
        remembered = Memory.objects.filter(agent=partner, origin_agent=decider)
        assert list(remembered.values_list("source_type", flat=True)) == [Memory.SourceType.DIRECT]

    @pytest.mark.django_db
    def test_a_married_minor_stays_with_her_husband(self, sim_with_zone):
        """Her mother's household starves and flees; hers does not. Marriage
        outranks the guardian chain in `household_keys` (round 9, C2), so
        she is not her mother's dependent and must not be carried off."""
        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        mother = _make_agent(sim, zone, "Madre", age=40, wealth=0.0)
        daughter = _make_agent(sim, zone, "Sposa", age=15, wealth=0.0, parent_agent=mother)
        husband = _make_agent(sim, zone, "Marito", age=20, wealth=1000.0, gender=Agent.Gender.MALE)
        form_couple(daughter, husband, formed_at_tick=1)
        _set_starvation_counters({mother.id: 30})

        process_emergency_flight(sim, tick=50)

        daughter.refresh_from_db()
        assert daughter.zone_id == zone.id, "a married minor was carried off by her mother"

    @pytest.mark.django_db
    def test_a_solvent_partner_keeps_the_household_home(self, sim_with_zone):
        """Condition 1 is the household's, like the counter: combined wealth
        against the members' combined thresholds. One partner at 4.0 beside
        one at 100.0 is not a starving household, whatever the counter says."""
        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        poor = _make_agent(sim, zone, "Povera", wealth=4.0)
        rich = _make_agent(sim, zone, "Ricco", wealth=100.0, gender=Agent.Gender.MALE)
        form_couple(poor, rich, formed_at_tick=1)
        _set_starvation_counters({poor.id: 30, rich.id: 30})

        process_emergency_flight(sim, tick=50)

        poor.refresh_from_db()
        assert poor.zone_id == zone.id
        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
        ).exists()

    @pytest.mark.django_db
    def test_mass_flight_counts_the_people_who_fled(self, sim_with_zone):
        """Four of ten fled as one household: 40%, above the 30% line. A
        numerator of primary agents reads it as 10%."""
        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        father = _make_agent(sim, zone, "Padre", age=40, wealth=0.0, gender=Agent.Gender.MALE)
        mother = _make_agent(sim, zone, "Madre", age=38, wealth=0.0)
        form_couple(father, mother, formed_at_tick=1)
        children = [
            _make_agent(sim, zone, f"Figlio{i}", age=6 + i, wealth=0.0, parent_agent=mother)
            for i in range(2)
        ]
        for i in range(6):
            _make_agent(sim, zone, f"Vicino{i}", wealth=100.0)
        household = [father, mother, *children]
        _set_starvation_counters({member.id: 30 for member in household})

        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        assert sorted(event.payload["agents"]) == sorted(member.id for member in household)

    @pytest.mark.django_db
    def test_mass_flight_counts_the_households_that_fled_in_the_window(self, sim_with_zone):
        """The historical half of the numerator counts people too.

        A household of four fled five ticks ago and now lives elsewhere; six
        remain. Four of ten at window start is 40%. Reading only the primary
        agent of the past event gives one of seven, 14%, and no mass flight.
        """
        sim, zone = sim_with_zone
        other_zone = _flight_world(sim, zone)
        fled = [_make_agent(sim, other_zone, f"Fuggito{i}", wealth=100.0) for i in range(4)]
        for i in range(6):
            _make_agent(sim, zone, f"Rimasto{i}", wealth=100.0)
        DemographyEvent.objects.create(
            simulation=sim,
            tick=45,
            event_type=DemographyEvent.EventType.MIGRATION,
            primary_agent=fled[0],
            payload={
                "household_members": [member.id for member in fled[1:]],
                "from_zone": zone.id,
                "to_zone": other_zone.id,
                "reason": "emergency_flight",
            },
        )

        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        assert sorted(event.payload["agents"]) == sorted(member.id for member in fled)

    @pytest.mark.django_db
    def test_a_fleeing_household_costs_its_two_writes_and_nothing_more(
        self, sim_with_zone, django_assert_num_queries
    ):
        """The tick derives every household once and hands each fleeing one
        its members, so a flight costs the movers' `bulk_update` and the
        event `create` -- two queries. Deriving the household again per
        flight, which `coordinate_family_migration` does when it is handed
        nothing, adds three reads each, one of them population-sized: the
        second household below would then cost five more, not two.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def _cost(label, households):
            sim, zone = sim_with_zone
            for i in range(households):
                parent = _make_agent(sim, zone, f"{label}Genitore{i}", age=40, wealth=0.0)
                child = _make_agent(
                    sim, zone, f"{label}Figlio{i}", age=8, wealth=0.0, parent_agent=parent
                )
                _set_starvation_counters({parent.id: 30, child.id: 30})
            with CaptureQueriesContext(connection) as captured:
                process_emergency_flight(sim, tick=50)
            flights = DemographyEvent.objects.filter(
                simulation=sim, event_type=DemographyEvent.EventType.MIGRATION
            ).count()
            assert flights == households, (
                f"{flights} flights for {households} starving households: the "
                "fixture is not reaching the flight path, and this measures nothing"
            )
            DemographyEvent.objects.filter(simulation=sim).delete()
            Agent.objects.filter(simulation=sim, name__startswith=label).delete()
            return len(captured.captured_queries)

        sim, zone = sim_with_zone
        _flight_world(sim, zone)
        one = _cost("Uno", 1)
        two = _cost("Due", 2)

        assert two - one == 2, (
            f"{one} queries with one fleeing household and {two} with two: a "
            "flight should cost its two writes, and the household must not be "
            "derived again per flight"
        )


class TestProcessEmergencyFlightTrapped:
    """An agent meeting the wealth/ticks preconditions but with no
    positive-gain zone is trapped: `TRAPPED_CRISIS` fires and propagates
    a memory to co-zone witnesses (fix MISS-3), never relocating anyone.
    """

    @pytest.mark.django_db
    def test_trapped_agent_emits_trapped_crisis_with_the_documented_payload(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim,
            event_type=DemographyEvent.EventType.TRAPPED_CRISIS,
            primary_agent=agent,
        )
        assert event.payload["zone"] == zone.id
        assert event.payload["consecutive_under_subsistence"] == 30

    @pytest.mark.django_db
    def test_trapped_when_reachable_zone_is_strictly_worse_not_merely_absent(self, sim_with_zone):
        """Phase-6 re-audit gate: every OTHER fixture in this class uses a
        single-zone world (via `_make_trapped_agent_setup` alone, with no
        second zone added), so `reachable_zones` is EMPTY and
        `_resolve_flight_decision` returns via `if not reachable_zones:
        return True, None` -- the shortcut, never the `best_entry[
        "expected_gain"] <= 0.0` comparison the function's own docstring
        names as the OTHER trapped path. That comparison is the
        scientifically meaningful case O'Rourke (1994) describes:
        destinations exist, the agent can see them, none is better. This
        test gives the agent a genuinely reachable `WorseZone` whose
        expected gain is STRICTLY negative, so the trapped verdict comes
        from comparing options, not from having none.

        REBUILT for amendment A7. The previous construction made the
        destination worse through DISTANCE alone, on an origin with no wage
        data at all: `expected_gain = 50.0 - 0.0 - 54 = -4.0` under the old
        form, which subtracted a bare tick count. Under A7 the distance cost
        is earnings foregone, priced at the agent's CURRENT wage (Sjaastad
        p.84), so at `wage_current = 0.0` the whole cost term vanishes and a
        destination paying 50.0 is unambiguously better -- correctly so: an
        agent earning nothing forgoes nothing by travelling. Distance can no
        longer make a destination worse on its own, which is the declared
        consequence of capitalising the flow, so "strictly worse" now has to
        mean what it says: a destination that PAYS LESS. The origin here
        pays 50.0 per tick and `WorseZone` pays 2.0, giving a negative flow
        advantage that no horizon can turn positive.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        worse_zone = _make_zone_at(world, 10_050, 50, "WorseZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, worse_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=10.0)  # wage_j = 2.0
        local_worker = _make_agent(sim, zone, "LocalWorker", role="")
        _make_wage(sim, currency, local_worker, tick=50, amount=250.0)  # wage_current = 50.0
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        assert DemographyEvent.objects.filter(
            simulation=sim,
            event_type=DemographyEvent.EventType.TRAPPED_CRISIS,
            primary_agent=agent,
        ).exists()
        agent.refresh_from_db()
        assert agent.zone_id == zone.id  # never relocated -- worse is worse, not absent

    @pytest.mark.django_db
    def test_trapped_when_reachable_zone_is_exactly_break_even_pins_the_lte_boundary(
        self, sim_with_zone
    ):
        """THE discriminating test for `best_entry["expected_gain"] <=
        0.0` in `_resolve_flight_decision` (`migration.py`): constructed
        so `expected_gain` lands on EXACTLY 0.0, a true floating-point
        equality rather than an epsilon-away approximation. A strict `<`
        in place of `<=` treats 0.0 as still-positive and sends the agent
        fleeing to a zone that gains them nothing; the test right above
        this one (strictly negative) cannot catch that mutation, since a
        negative value is `< 0.0` either way. This one is the only test in
        the suite that can.

        REBUILT for amendment A7, and the construction is now cleaner than
        it was. Under the old form the zero came from `1.0 * 2.0 - 0.0 - 2`,
        which balanced a wage against a tick count. Under A7 the gain is
        `a * [(1 - u) * w_j - w_current] - d * w_current`, and BOTH terms are
        driven to zero exactly: `BreakEvenZone` shares the origin's centre,
        so `distance_km = 0.0` and `d = 0`, and both zones carry one wage row
        of the same amount over the same window, so `w_j == w_current` bit
        for bit and the flow advantage is exactly 0.0. No annuity factor can
        move a product of zero, so the equality holds at any tick duration,
        age or discount rate -- the boundary is pinned structurally rather
        than by a coincidence of round numbers.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        # Same centre as the origin (50, 50): distance_km = 0.0 -> d = 0.
        break_even_zone = _make_zone_at(world, 50, 50, "BreakEvenZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        # compute_zone_wage divides by the zone POPULATION, so equal wage
        # sums are not enough: both zones must also hold the same number of
        # living agents, or the per-capita figures differ and the advantage
        # is no longer exactly zero. The origin ends up with two -- the
        # trapped agent and the local worker -- so the destination gets two.
        worker = _make_agent(sim, break_even_zone, "Worker", role="")
        _make_agent(sim, break_even_zone, "Bystander", role="")
        _make_wage(sim, currency, worker, tick=50, amount=10.0)
        local_worker = _make_agent(sim, zone, "LocalWorker", role="")
        _make_wage(sim, currency, local_worker, tick=50, amount=10.0)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        assert DemographyEvent.objects.filter(
            simulation=sim,
            event_type=DemographyEvent.EventType.TRAPPED_CRISIS,
            primary_agent=agent,
        ).exists()
        agent.refresh_from_db()
        assert agent.zone_id == zone.id  # never relocated -- break-even is NOT a flight

    @pytest.mark.django_db
    def test_trapped_crisis_propagates_a_memory_to_every_co_zone_agent_fix_miss3(
        self, sim_with_zone
    ):
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)
        witness_one = _make_agent(sim, zone, "WitnessOne", wealth=100.0)
        witness_two = _make_agent(sim, zone, "WitnessTwo", wealth=100.0)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        for witness in (witness_one, witness_two):
            memory = Memory.objects.get(agent=witness, origin_agent=agent)
            assert memory.emotional_weight == pytest.approx(TRAPPED_CRISIS_MEMORY_WEIGHT)
            assert memory.emotional_weight == pytest.approx(0.95)
            assert memory.source_type == Memory.SourceType.PUBLIC

    @pytest.mark.django_db
    def test_witness_memory_row_count_is_linear_in_zone_population_not_quadratic_fix_m3(
        self, sim_with_zone
    ):
        """Fix M-3: `migration.py:1277-1307` (pre-fix) created ONE Memory
        per (trapped agent, witness) PAIR -- N trapped agents among M
        living agents in a zone produced N * (M - N) rows. At the
        templates' own `max_population` of 500 in a famine (this
        module's own calibration target, O'Rourke 1994), N approaches M
        and the row count approaches 500 * 499 ~= 250,000 IN ONE TICK.

        This test uses a tractable but structurally identical shape: a
        SINGLE zone world (no reachable destination anywhere, so every
        agent meeting the wealth/ticks preconditions is unconditionally
        trapped, mirroring `_make_trapped_agent_setup`'s own documented
        rationale) with 4 trapped agents among 6 total living agents (2
        non-trapped witnesses). The PRE-FIX pairing would create
        4 * (6 - 1) = 20 Memory rows; the fix creates exactly ONE
        aggregate zone-crisis memory per LIVING agent in the zone (6,
        victims included -- fix NEW-4, phase-6 audit T046 round 2,
        corrects an earlier version of this same fix that excluded
        trapped agents and violated FR-026's "tutti gli agenti co-zone"),
        a count that does not grow with the number of trapped agents N at
        all, only with the zone's population -- still far below the 20
        rows the pre-fix pairing would have produced here, and nowhere
        near the O(N*M) blowup at real scale.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)

        trapped = [_make_agent(sim, zone, f"Trapped{i}", wealth=4.0) for i in range(4)]
        witnesses = [_make_agent(sim, zone, f"Witness{i}", wealth=100.0) for i in range(2)]

        counters = {agent.id: 30 for agent in trapped}
        _set_starvation_counters(counters)
        process_emergency_flight(sim, tick=50)

        # TRAPPED_CRISIS events remain one per trapped agent -- M-3 is
        # about the WITNESS MEMORY fan-out, not the event count.
        assert (
            DemographyEvent.objects.filter(
                simulation=sim, event_type=DemographyEvent.EventType.TRAPPED_CRISIS
            ).count()
            == 4
        )

        public_crisis_memories = Memory.objects.filter(
            source_type=Memory.SourceType.PUBLIC,
            emotional_weight=TRAPPED_CRISIS_MEMORY_WEIGHT,
        )
        # Fixed: exactly one memory per LIVING agent in the zone (6 --
        # the 2 non-trapped witnesses AND the 4 trapped agents, per
        # FR-026's "tutti" with no exception), never one per (trapped,
        # witness) pair (which would be 20 here).
        assert public_crisis_memories.count() == 6
        for witness in witnesses:
            assert (
                Memory.objects.filter(agent=witness, source_type=Memory.SourceType.PUBLIC).count()
                == 1
            )
        for victim in trapped:
            assert (
                Memory.objects.filter(agent=victim, source_type=Memory.SourceType.PUBLIC).count()
                == 1
            )

    @pytest.mark.django_db
    def test_sole_trapped_agent_still_receives_the_aggregate_zone_crisis_memory_fix_new4(
        self, sim_with_zone
    ):
        """REVERSED per the phase-6 re-audit round-2 gate (NEW-4): this
        test used to pin the OPPOSITE assertion (`assert not ...
        exists()`), documenting the earlier M-3 fix's self-exclusion.
        FR-026 (spec.md:189) and acceptance scenario 3 (spec.md:133) both
        require the memory to reach "tutti gli agenti co-zone" -- ALL
        co-zone agents, with no exception, not even for a trapped agent
        who happens to be alone in their own zone. A sole trapped agent
        is also that zone's deterministic `origin_agent` representative
        (the id-ascending first, and only, trapped agent), so this is a
        genuinely self-referential `Memory` row (`agent == origin_agent`)
        -- and that is the correct, spec-mandated outcome, not a residual
        bug the way it would have been before this requirement was
        checked against the spec text directly.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        memory = Memory.objects.get(agent=agent, source_type=Memory.SourceType.PUBLIC)
        assert memory.origin_agent_id == agent.id
        assert memory.emotional_weight == pytest.approx(TRAPPED_CRISIS_MEMORY_WEIGHT)

    @pytest.mark.django_db
    def test_trapped_agent_is_never_relocated(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 30})
        process_emergency_flight(sim, tick=50)

        agent.refresh_from_db()
        assert agent.zone_id == zone.id

    @pytest.mark.django_db
    def test_agent_with_only_two_of_three_conditions_triggers_neither_path(self, sim_with_zone):
        """Sanity check: not starving long enough (ticks below the
        trigger) yields neither a flight nor a trapped-crisis event, even
        though the agent IS below the subsistence threshold.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        agent = _make_trapped_agent_setup(sim, zone)

        _set_starvation_counters({agent.id: 5})
        process_emergency_flight(sim, tick=50)

        assert not DemographyEvent.objects.filter(simulation=sim).exists()
        assert not Memory.objects.filter(origin_agent=agent).exists()

    @pytest.mark.django_db
    def test_whole_zone_famine_every_living_agent_trapped_still_gets_the_memory_fix_new4(
        self, sim_with_zone
    ):
        """NEW-4 (phase-6 re-audit round 2, the serious one): FR-026
        (spec.md:189) and acceptance scenario 3 (spec.md:133) both
        require the trapped_crisis memory to reach "tutti gli agenti
        co-zone" -- ALL co-zone agents, with no exception for trapped
        agents themselves. The Block-C M-3 fix (row-volume, correct)
        accidentally widened the witness exclusion from "this one victim"
        to "every trapped agent in the zone" -- `migration.py`'s
        `trapped_id_set` covers every trapped agent, and the loop skips
        every one of them. In a zone where EVERY living agent is trapped
        (the Irish Famine case, O'Rourke 1994, this module's OWN
        calibration target, where N approaches M), the witness set after
        excluding all N of them is empty: N `TRAPPED_CRISIS` events, ZERO
        `Memory` rows -- the opposite of what M-3 exists for. The
        pre-existing `test_witness_memory_row_count_is_linear_in_zone_
        population_not_quadratic_fix_m3` could never see this because it
        always leaves 2 non-trapped witnesses standing.

        Fix: remove the exclusion entirely -- the aggregate zone-crisis
        memory goes to every living agent in the zone, victims included,
        which still satisfies M-3's O(M) row-volume bound (this fixture
        has M=6 trapped agents and no other witnesses -- exactly 6 rows,
        never 6 * 5 = 30).
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)

        trapped = [_make_agent(sim, zone, f"Trapped{i}", wealth=4.0) for i in range(6)]
        counters = {agent.id: 30 for agent in trapped}

        _set_starvation_counters(counters)
        process_emergency_flight(sim, tick=50)

        assert (
            DemographyEvent.objects.filter(
                simulation=sim, event_type=DemographyEvent.EventType.TRAPPED_CRISIS
            ).count()
            == 6
        )
        public_crisis_memories = Memory.objects.filter(
            source_type=Memory.SourceType.PUBLIC,
            emotional_weight=TRAPPED_CRISIS_MEMORY_WEIGHT,
        )
        # Fixed: one memory per living agent in the zone (6), victims
        # included -- never zero, and never the pre-fix-M-3 quadratic
        # 6 * 5 = 30.
        assert public_crisis_memories.count() == 6
        for victim in trapped:
            assert (
                Memory.objects.filter(agent=victim, source_type=Memory.SourceType.PUBLIC).count()
                == 1
            )


class TestProcessEmergencyFlightMassFlight:
    """More than 30% of a zone's baseline living population fleeing
    within `flight_trigger_ticks` emits `MASS_FLIGHT` with the agent
    list.
    """

    @pytest.mark.django_db
    def test_mass_flight_emitted_when_over_30_percent_flee_in_one_call(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)

        # 4 of 10 flee (40% > 30%); the other 6 are well-fed and stay.
        fleeing = [_make_agent(sim, zone, f"Fleeing{i}", wealth=4.0) for i in range(4)]
        for i in range(6):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        counters = {agent.id: 30 for agent in fleeing}
        _set_starvation_counters(counters)
        process_emergency_flight(sim, tick=50)

        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        assert event.payload["from_zone"] == zone.id
        assert set(event.payload["agents"]) == {agent.id for agent in fleeing}
        assert event.payload["trigger_ticks"] == 30

    @pytest.mark.django_db
    def test_mass_flight_not_emitted_at_exactly_30_percent_strict_boundary(self, sim_with_zone):
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)

        # 3 of 10 flee: exactly 30%, NOT > 30% (strict).
        fleeing = [_make_agent(sim, zone, f"Fleeing{i}", wealth=4.0) for i in range(3)]
        for i in range(7):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        counters = {agent.id: 30 for agent in fleeing}
        _set_starvation_counters(counters)
        process_emergency_flight(sim, tick=50)

        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        ).exists()

    @pytest.mark.django_db
    def test_mass_flight_denominator_is_the_pre_flight_baseline_population(self, sim_with_zone):
        """Discriminating test for the denominator reading: 3 of 10 flee
        (exactly 30% of the PRE-flight population of 10, at the strict
        boundary, so it must NOT fire under the "before" reading this
        suite pins). Under a "post-flight remaining population" reading
        instead, the denominator would be 7 (10 - 3 fled), giving 3/7 ~=
        42.9% > 30%, which WOULD fire -- the two readings disagree on
        this exact scenario, which is why it is the discriminating case.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)

        fleeing = [_make_agent(sim, zone, f"Fleeing{i}", wealth=4.0) for i in range(3)]
        for i in range(7):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        counters = {agent.id: 30 for agent in fleeing}
        _set_starvation_counters(counters)
        process_emergency_flight(sim, tick=50)

        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        ).exists()

    @pytest.mark.django_db
    def test_mass_flight_window_combines_historical_and_new_flights(self, sim_with_zone):
        """A flight from an EARLIER tick (already persisted, its agent no
        longer even in `zone`) combines with THIS tick's new flight to
        cross the 30% baseline -- proving the rolling window looks
        backward across calls, not just at this single call's own
        fleeers.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)

        # Historical flight: already in other_zone, event persisted at
        # tick 25 (within the [20, 50) window for flight_trigger_ticks=30
        # at tick=50).
        # role="" keeps HistoricalFled out of other_zone's unemployment
        # denominator -- otherwise, being a role-holder with no wage row
        # of their own would push other_zone's unemployment to 100% and
        # its expected gain to 0, defeating this test's own setup.
        historical_agent = _make_agent(sim, other_zone, "HistoricalFled", wealth=100.0, role="")
        DemographyEvent.objects.create(
            simulation=sim,
            tick=25,
            event_type=DemographyEvent.EventType.MIGRATION,
            primary_agent=historical_agent,
            payload={
                "household_members": [],
                "from_zone": zone.id,
                "to_zone": other_zone.id,
                "reason": "emergency_flight",
            },
        )

        # 5 CURRENT living agents in zone -- the baseline population.
        new_fleeing = _make_agent(sim, zone, "NewFleeing", wealth=4.0)
        for i in range(4):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        _set_starvation_counters({new_fleeing.id: 30})
        process_emergency_flight(
            sim,
            tick=50,
        )

        # (1 historical + 1 new) / 5 baseline = 40% > 30%.
        event = DemographyEvent.objects.get(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        assert set(event.payload["agents"]) == {historical_agent.id, new_fleeing.id}

    @pytest.mark.django_db
    def test_flight_exactly_at_window_start_tick_does_not_count_fix_new2(self, sim_with_zone):
        """NEW-2 (phase-6 re-audit round 2): the historical-flight query's
        own filter (`tick__gte=window_start, tick__lt=tick`), combined
        with this tick's own new departures added separately at exactly
        `tick`, spans `flight_trigger_ticks + 1` distinct tick values --
        the closed interval `[window_start, tick]` -- not the
        `flight_trigger_ticks` ticks this module's own I-8 fix already
        established as the correct reading of "an N-tick window" (the
        trailing N ticks, current tick included). A flight persisted at
        EXACTLY `tick - flight_trigger_ticks` (`== window_start`) sits
        ONE TICK OUTSIDE any honest `flight_trigger_ticks`-tick window,
        yet the pre-fix filter counts it (`window_start >= window_start`
        is true).

        Reproduces the auditor's own boundary case: 5 flights persisted
        at exactly `tick - flight_trigger_ticks`, a 10-agent CURRENT
        living population, and NOTHING fleeing in this call at all --
        the pre-fix fraction is `5 / (10 + 5) = 0.333 > 0.30`, firing
        MASS_FLIGHT purely from departures one tick too old to honestly
        belong in the window.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        _make_subsistence_threshold_of_five(sim, zone)

        flight_trigger_ticks = 30  # pre_industrial_christian's own value, verified in templates/
        tick = 50
        historical_tick = tick - flight_trigger_ticks  # == window_start, the boundary itself

        for i in range(10):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        for i in range(5):
            historical_agent = _make_agent(
                sim, other_zone, f"HistoricalFled{i}", wealth=100.0, role=""
            )
            DemographyEvent.objects.create(
                simulation=sim,
                tick=historical_tick,
                event_type=DemographyEvent.EventType.MIGRATION,
                primary_agent=historical_agent,
                payload={
                    "household_members": [],
                    "from_zone": zone.id,
                    "to_zone": other_zone.id,
                    "reason": "emergency_flight",
                },
            )

        process_emergency_flight(sim, tick=tick)

        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        ).exists()

    @pytest.mark.django_db
    def test_denominator_is_population_at_window_start_not_current_zone_population_fix_i11(
        self, sim_with_zone
    ):
        """Fix I-11: a 10-agent zone loses exactly ONE agent per tick, one
        distinct agent fleeing on each of three consecutive calls (ticks
        10, 11, 12), with `flight_trigger_ticks=30` keeping every flight
        inside the rolling window throughout. This reproduces, at a
        tractable scale, the audit's own 100-agent illustration: a
        constant per-tick departure rate must never make the reported
        fraction CLIMB relative to the population that was actually
        there when the window opened.

        By the THIRD call (tick=12), 3 of the ORIGINAL 10 agents have
        fled -- a true cumulative share of exactly 3/10 = 0.30, at the
        STRICT threshold, so MASS_FLIGHT must NOT fire.

        Under the PRE-FIX arithmetic (denominator = the zone's CURRENT
        living population, captured at tick=12 BEFORE this tick's own
        3rd flight, i.e. 10 - 2 = 8, since the first two fleeing agents
        already left the zone entirely by then), the fraction comes out
        3/8 = 0.375 > 0.30 -- MASS_FLIGHT fires incorrectly, purely
        because agents who already left in EARLIER ticks stay in the
        (windowed) numerator while dropping out of the (point-in-time)
        denominator. The fixed denominator reconstructs the zone's
        population as it stood at WINDOW START: the current living
        population PLUS every agent already known to have fled during
        the window (the two earlier departures), giving 8 + 2 = 10 --
        the correct, constant original population -- and 3/10 = 0.30,
        which is NOT strictly greater than 0.30.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")  # 0 distance cost
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_subsistence_threshold_of_five(sim, zone)

        # role="" keeps each candidate out of other_zone's unemployment
        # denominator once they arrive there (mirrors the established
        # "HistoricalFled" pattern in
        # test_mass_flight_window_combines_historical_and_new_flights) --
        # otherwise an EARLIER-arrived candidate, now a role-holder in
        # other_zone with no wage credit of their own, would push
        # other_zone's unemployment toward 1.0 and defeat expected_gain
        # for the candidates still deciding whether to flee.
        candidates = [
            _make_agent(sim, zone, f"Candidate{i}", wealth=4.0, role="") for i in range(3)
        ]
        for i in range(7):
            _make_agent(sim, zone, f"Stays{i}", wealth=100.0)

        for offset, candidate in enumerate(candidates):
            tick = 10 + offset
            # Fresh wage data at THIS exact tick keeps other_zone's
            # expected gain positive at every one of the three calls,
            # independent of compute_zone_wage's own window semantics
            # (I-8 is a separate, already-fixed defect; this test does
            # not want to depend on its exact boundary behavior).
            _make_wage(sim, currency, worker, tick=tick, amount=250.0)
            _set_starvation_counters({candidate.id: 30})
            process_emergency_flight(
                sim,
                tick=tick,
            )

        for candidate in candidates:
            candidate.refresh_from_db()
            assert candidate.zone_id == other_zone.id  # self-check: all three did flee

        assert not DemographyEvent.objects.filter(
            simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
        ).exists()

    @pytest.mark.django_db
    def test_query_count_stays_flat_as_population_grows(
        self, sim_with_zone, django_assert_num_queries
    ):
        """PREFLIGHT point 6: the real risk. Two population sizes (5 and
        50), zero agents actually starving in either case (all well
        above the subsistence threshold), so the ONLY cost is the FIXED
        per-tick machinery (zone_stats over 2 zones, the population
        aggregate, the historical-flight lookup, the one agent fetch) --
        never per-agent evaluation cost. The two calls must cost the
        SAME number of queries.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        # A second zone (unused directly by this test's own assertions,
        # but its mere existence is the point -- it makes zone_stats
        # construction cost 2 zones' worth of queries, not 1) -- see the
        # count breakdown below.
        _make_zone_at(world, 50, 50, "OtherZone")
        _make_subsistence_threshold_of_five(sim, zone)

        for i in range(5):
            _make_agent(sim, zone, f"WellFed{i}", wealth=100.0)

        # 17 = World(1) + Zone filter(1) + Government(1) + zone_stats over
        # 2 zones (`zone` HAS a ZoneEconomy from
        # _make_subsistence_threshold_of_five, so its subsistence-
        # threshold lookup costs 2 queries like wage/unemployment do;
        # `other_zone` has none, so its threshold lookup costs 1 via the
        # documented DoesNotExist early return -- (2+2+2) + (2+2+1) = 11)
        # + population aggregate(1) + historical-flight window(1) +
        # agent fetch(1) + the active-couple partner map `household_keys`
        # reads (1), since flight is decided per household (round 10 of the
        # phase-6 gate) = 1+1+1+11+1+1+1+1 = 18.
        with django_assert_num_queries(18) as captured_small:
            _set_starvation_counters({})
            process_emergency_flight(sim, tick=50)
        small_population_queries = len(captured_small.captured_queries)

        for i in range(45):
            _make_agent(sim, zone, f"MoreWellFed{i}", wealth=100.0)

        with django_assert_num_queries(small_population_queries):
            _set_starvation_counters({})
            process_emergency_flight(sim, tick=51)

    @pytest.mark.django_db
    def test_empty_counters_mapping_is_a_well_defined_no_op(self, sim_with_zone):
        """PREFLIGHT point 1: an agent absent from the counters mapping
        is treated as zero consecutive ticks under subsistence and
        therefore cannot flee -- an empty mapping (the default) must not
        raise, and must produce no flight/trapped/mass-flight events.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        _make_subsistence_threshold_of_five(sim, zone)
        _make_agent(sim, zone, "Agent", wealth=4.0)  # starving, but absent from the mapping

        process_emergency_flight(sim, tick=50)  # counters mapping omitted entirely

        assert not DemographyEvent.objects.filter(simulation=sim).exists()

    @pytest.mark.django_db
    def test_memory_weight_ordering_flight_below_mourning_trapped_above(self):
        """PREFLIGHT point 3, self-check: the flight weight (0.85) sits
        BELOW the mourning weight (0.9, T027's MOURNING_MEMORY_WEIGHT in
        inheritance.py) while the trapped weight (0.95) sits ABOVE it --
        the design's own ordering, worth pinning explicitly since a
        reader will wonder why flight is "less" emotionally weighty than
        a death in the family while a trapped crisis is "more".
        """
        from epocha.apps.demography.inheritance import MOURNING_MEMORY_WEIGHT

        assert (
            EMERGENCY_FLIGHT_MEMORY_WEIGHT < MOURNING_MEMORY_WEIGHT < TRAPPED_CRISIS_MEMORY_WEIGHT
        )

    @pytest.mark.django_db
    def test_agent_relocated_via_family_coordination_is_not_double_evaluated(self, sim_with_zone):
        """An agent moved THIS tick as part of an earlier fleeing agent's
        household coordination must not be independently re-evaluated in
        their own turn using a stale (pre-move) zone -- pinned by
        constructing a minor child who, left in the original zone, would
        ALSO independently qualify for their own trapped-crisis emission
        (no positive-gain zone reachable from the ORIGINAL zone's
        perspective for a hypothetical solo evaluation), but having
        already moved with the fleeing parent must receive neither a
        flight event of their own nor a trapped-crisis event.
        """
        sim, zone = sim_with_zone
        _make_government(sim)
        world = zone.world
        other_zone = _make_zone_at(world, 50, 50, "OtherZone")
        currency = Currency.objects.create(
            simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
        )
        worker = _make_agent(sim, other_zone, "Worker", role="")
        _make_wage(sim, currency, worker, tick=50, amount=250.0)
        _make_subsistence_threshold_of_five(sim, zone)

        parent = _make_agent(sim, zone, "Parent", wealth=4.0)
        minor_child = _make_agent(sim, zone, "MinorChild", parent_agent=parent, age=10, wealth=4.0)

        _set_starvation_counters({parent.id: 30, minor_child.id: 30})
        process_emergency_flight(
            sim,
            tick=50,
        )

        minor_child.refresh_from_db()
        assert minor_child.zone_id == other_zone.id
        assert not DemographyEvent.objects.filter(
            simulation=sim,
            event_type=DemographyEvent.EventType.TRAPPED_CRISIS,
            primary_agent=minor_child,
        ).exists()
        assert not DemographyEvent.objects.filter(
            simulation=sim,
            event_type=DemographyEvent.EventType.MIGRATION,
            primary_agent=minor_child,
        ).exists()


# ---------------------------------------------------------------------------
# Flight-path determinism (Plan 3, T040, SC-003). The flight path draws NO
# randomness at all (no `get_seeded_rng` call anywhere in this module) --
# stated plainly per the task's own instruction: what this test guards is
# NOT seed reproducibility, it is ORDER INDEPENDENCE -- that no bare
# Python `set` iteration, `dict` ordering, or unordered queryset leaks
# into the observable outcome (the exact failure class the project's own
# determinism investigation names, roughly two dozen known instances in
# `agents` and `world`).
#
# GENUINE INDEPENDENCE: two ENTIRELY SEPARATE simulations (own user,
# world, zones, agents -- built by two independent calls to
# `_build_flight_scenario` below), never the same rows reused. Since
# auto-increment ids are a single global counter across every row created
# in the test database, "run B"'s ids are unconditionally higher than
# "run A"'s -- if anything in `process_emergency_flight` secretly depended
# on incidental id/hash/creation-order values rather than the explicitly
# documented `id`-ascending sort keys, the SAME the two runs' outcomes
# would diverge even though every INPUT VALUE (wealth, role, zone
# geometry, wage data) is identical between them. The comparison is by
# `Agent.name` (a value I control identically in both runs), never by id
# or object identity, since ids are NEVER expected to match across two
# independently built simulations.


def _build_flight_scenario(run_label):
    """Build a complete, independent flight scenario: its own user,
    simulation, world, three zones (an origin with both fleeing and
    staying agents, a destination with positive expected gain, and an
    isolated trapped zone with none reachable), Government, Currency, and
    the wage/subsistence fixtures `process_emergency_flight` needs.

    Every agent name is prefixed with `run_label` (e.g. "A", "B") so two
    calls with different labels produce structurally identical scenarios
    whose outcomes can be compared by name after stripping the prefix.

    Returns `(sim, tick, counters)` -- everything `process_emergency_
    flight` needs to run this scenario.
    """
    user = User.objects.create_user(
        email=f"flight-det-{run_label}@epocha.dev",
        username=f"flightdet{run_label}",
        password="pass1234",
    )
    sim = Simulation.objects.create(name=f"FlightDet{run_label}", seed=2026, owner=user)
    world = World.objects.create(simulation=sim, stability_index=0.7)
    origin_zone = Zone.objects.create(
        world=world,
        name=f"{run_label}Origin",
        zone_type="residential",
        boundary=Polygon.from_bbox((0, 0, 100, 100)),
        center=Point(50, 50),
    )
    destination_zone = Zone.objects.create(
        world=world,
        name=f"{run_label}Destination",
        zone_type="residential",
        boundary=Polygon.from_bbox((0, 0, 100, 100)),
        center=Point(50, 50),  # same center as origin: 0 distance cost
    )
    trapped_zone = Zone.objects.create(
        world=world,
        name=f"{run_label}Trapped",
        zone_type="residential",
        boundary=Polygon.from_bbox((99_900, 99_900, 100_100, 100_100)),
        center=Point(100_000, 100_000),  # very far: distance cost overwhelms any gain
    )
    Government.objects.create(simulation=sim, stability=0.5)
    currency = Currency.objects.create(
        simulation=sim, code="LVR", name="Livre", symbol="L", total_supply=50_000.0
    )

    worker = _make_agent(sim, destination_zone, f"{run_label}Worker", role="")
    _make_wage(sim, currency, worker, tick=50, amount=250.0)

    _make_subsistence_threshold_of_five(sim, origin_zone)
    # A second GoodCategory/ZoneEconomy pair for trapped_zone -- reusing
    # the origin_zone helper would try to create a second GoodCategory
    # row with the same (simulation, code) and collide with its own
    # unique_together constraint, so this zone's threshold is built
    # directly instead.
    GoodCategory.objects.create(
        simulation=sim,
        code=f"{run_label}FOOD2",
        name="Food",
        is_essential=True,
        base_price=10.0,
        price_elasticity=0.3,
    )
    ZoneEconomy.objects.create(zone=trapped_zone, market_prices={f"{run_label}FOOD2": 5.0})

    counters = {}

    # Fleeing agents are INTERLEAVED with filler "Stays" rows (2 between
    # each), not created back-to-back, so their own auto-increment ids
    # are NON-CONSECUTIVE (phase-6 re-audit gate). This matters
    # specifically because CPython's `set` implementation happens to
    # preserve insertion/value order for a handful of mutually
    # CONSECUTIVE small integers regardless of `PYTHONHASHSEED` (verified
    # directly against CPython in the session report) -- a tight
    # back-to-back creation loop would make a `sorted(fled_ids)` ->
    # bare `set` iteration mutation on the mass-flight payload invisible
    # to this fixture no matter how the two runs' processes or hash
    # seeds differ. Spacing the ids apart is what gives the comparison in
    # `_run_outcome_by_name`'s `mass_flight_agents_order` a genuine
    # chance to diverge under that mutation. `Stays` count is unchanged
    # at 6 total (still 4 fleeing / 10 living = 40% > 30%, so MASS_FLIGHT
    # still fires) -- only the CREATION ORDER changes, not the scenario's
    # own arithmetic.
    fleeing_agents: list = []
    stays_created = 0
    for i in range(4):
        fleeing_agents.append(_make_agent(sim, origin_zone, f"{run_label}Fleeing{i}", wealth=4.0))
        for _ in range(2 if i < 3 else 0):  # 2+2+2+0 = 6 Stays total, same as before
            _make_agent(sim, origin_zone, f"{run_label}Stays{stays_created}", wealth=100.0)
            stays_created += 1
    for agent in fleeing_agents:
        counters[agent.id] = 30

    # `trapped_zone` must PAY WELL for its occupant to be trapped, which is
    # not how the scenario used to work. Before amendment A7 the zone was
    # simply placed very far away, and the bare tick count of the distance
    # made every destination's gain negative. A7 prices distance as earnings
    # foregone at the agent's current wage (Sjaastad p.84), so a zone with no
    # wage data at all makes travel free and nothing is ever trapped there --
    # correctly, since an agent earning nothing forgoes nothing by leaving.
    # A local wage of 50.0 per tick against the destination's 50.0, minus the
    # distance cost of a zone 100,000 units away, is what leaves no
    # destination worth the move.
    local_worker = _make_agent(sim, trapped_zone, f"{run_label}TrappedWorker", role="")
    _make_wage(sim, currency, local_worker, tick=50, amount=500.0)
    trapped_agent = _make_agent(sim, trapped_zone, f"{run_label}TrappedAgent", wealth=4.0)
    counters[trapped_agent.id] = 30

    return sim, 50, counters


def _run_outcome_by_name(sim):
    """Extract the flight-path outcome from `sim`'s `DemographyEvent`
    rows, keyed by agent NAME (with the run-label prefix stripped) so two
    independently built simulations' outcomes compare by value.

    `mass_flight_agents_order` (strengthened per the phase-6 re-audit
    gate): the ORIGINAL ordering of `MASS_FLIGHT`'s own `payload[
    "agents"]` id list is not directly comparable across two
    independently built simulations (the raw ids never match), but this
    scenario's own fixture (`_build_flight_scenario`) creates
    `Fleeing0..3` in that exact sequential order within EACH run, so
    their auto-increment ids rise in the SAME relative order their name
    suffixes do, in BOTH runs independently -- translating the id list to
    stripped names makes it directly comparable. This is deliberately a
    STRONGER check than the pre-existing `len(...) == len(...)`
    comparison at the call site: a list built via `sorted(fled_ids)`
    (the current, correct code) preserves this name order in both runs;
    one built via bare `set` iteration might not, since a hash-table's
    physical iteration order is a function of the actual id values
    (`hash(int) % table_size`), which differ in absolute magnitude
    between the two runs even for structurally-corresponding agents.
    """
    fled_names = set()
    trapped_names = set()
    event_sequence = []  # [(event_type, name_without_prefix), ...], id-ascending
    for event in DemographyEvent.objects.filter(simulation=sim).order_by("id"):
        name = event.primary_agent.name if event.primary_agent else None
        stripped = name[1:] if name else None  # strip the single-char run_label prefix
        event_sequence.append((event.event_type, stripped))
        if event.event_type == DemographyEvent.EventType.MIGRATION:
            if event.payload.get("reason") == "emergency_flight":
                fled_names.add(stripped)
        elif event.event_type == DemographyEvent.EventType.TRAPPED_CRISIS:
            trapped_names.add(stripped)

    memory_count = Memory.objects.filter(agent__simulation=sim).count()

    mass_flight_event = DemographyEvent.objects.filter(
        simulation=sim, event_type=DemographyEvent.EventType.MASS_FLIGHT
    ).first()
    mass_flight_agents_order: list[str] | None = None
    if mass_flight_event is not None:
        agent_ids = mass_flight_event.payload["agents"]
        names_by_id = dict(Agent.objects.filter(id__in=agent_ids).values_list("id", "name"))
        mass_flight_agents_order = [names_by_id[agent_id][1:] for agent_id in agent_ids]

    return {
        "fled_names": fled_names,
        "trapped_names": trapped_names,
        "event_sequence": event_sequence,
        "memory_count": memory_count,
        "mass_flight_agents_order": mass_flight_agents_order,
    }


# ---------------------------------------------------------------------------
# Cross-interpreter determinism (phase-6 re-audit gate). The in-process
# test above (`TestFlightPathDeterminismSC003`) builds two genuinely
# independent simulations, which proves the outcome does not depend on
# incidental id/creation-order values -- but both runs still execute in
# the SAME interpreter under ONE `PYTHONHASHSEED`, so it cannot by itself
# rule out a bare `set`/`dict` iteration whose observable order depends
# on the hash randomization seed. `TestFlightPathDeterminismAcrossHashSeeds`
# below runs the SECOND pass in a genuinely separate OS process with an
# explicitly different `PYTHONHASHSEED`, closing that gap.
#
# WHY BOTH RUNS GO THROUGH A SUBPROCESS, NOT JUST THE SECOND: the
# CURRENTLY RUNNING pytest interpreter's own hash seed is whatever the
# process inherited at startup and cannot be changed after the fact
# (`PYTHONHASHSEED` is read once, at interpreter start) -- pinning only
# the second run would leave the first at an unknown, uncontrolled seed,
# which could coincidentally match it. Running BOTH runs as subprocesses
# with two EXPLICIT, DIFFERENT, hard-coded seeds removes that
# uncertainty and makes the test reproducible run to run.
#
# HOW THE SUBPROCESS REACHES THE TEST DATABASE: `@pytest.mark.django_db`
# wraps each test in an uncommitted transaction that pytest-django rolls
# back afterward, invisible to any OTHER connection -- exactly the
# opposite of what a genuinely separate process needs to see. This class
# uses `@pytest.mark.django_db(transaction=True)` instead (real commits,
# table truncation for cleanup, matching Django's own
# `TransactionTestCase`), and reads the ACTUAL currently-connected test
# database's own connection parameters via `django.db.connection.
# settings_dict` (never hard-coded) to build the subprocess's
# `DATABASE_URL` -- this is exactly the parameter set pytest-django
# swapped in for this test, whatever the test database happens to be
# named.


def _test_database_url() -> str:
    """The `DATABASE_URL` a subprocess needs to reach the SAME database
    the current test is connected to (`postgis://`, matching this
    project's own `DATABASE_URL` scheme -- verified against the running
    container's environment, not guessed).
    """
    from django.db import connection

    db = connection.settings_dict
    return f"postgis://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"


# Inline script executed by `manage.py shell -c` in the subprocess.
# `manage.py shell` already calls `django.setup()` before running this,
# so no explicit setup is needed here. Inputs come through environment
# variables (not `-c` script arguments, which `manage.py shell` does not
# expose) -- `EPOCHA_TEST_COUNTERS` is JSON because the starvation counts
# are a mapping, the one input that cannot round-trip through a single env
# var string otherwise. Since Plan 4 the counts are written onto the agent
# rows before the call rather than passed in, so the subprocess persists
# them first and then runs the flight with the two-argument signature.
_SUBPROCESS_FLIGHT_RUNNER_SCRIPT = """
import json
import os

from epocha.apps.demography.migration import process_emergency_flight
from epocha.apps.simulation.models import Simulation

from epocha.apps.agents.models import Agent

sim = Simulation.objects.get(id=int(os.environ["EPOCHA_TEST_SIM_ID"]))
tick = int(os.environ["EPOCHA_TEST_TICK"])
counters = {int(k): v for k, v in json.loads(os.environ["EPOCHA_TEST_COUNTERS"]).items()}
for agent_id, ticks in counters.items():
    Agent.objects.filter(pk=agent_id).update(consecutive_ticks_under_subsistence=ticks)
process_emergency_flight(sim, tick=tick)
"""


def _run_process_emergency_flight_in_subprocess(
    sim_id: int, tick: int, counters: dict, hash_seed: int
) -> None:
    """Run `process_emergency_flight(sim, tick, counters)` in a genuinely
    separate OS process under the given `PYTHONHASHSEED`, committing
    directly to the test database `sim_id` already lives in (see this
    section's own module-level comment for why `transaction=True` and a
    real subprocess are both necessary here).

    Raises:
        AssertionError: the subprocess exited non-zero -- its stdout and
            stderr are included in the message so a genuine failure
            inside `process_emergency_flight` is diagnosable, not just
            "the subprocess failed".
    """
    import json
    import os
    import subprocess
    import sys

    from django.conf import settings

    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings.test",
        "DATABASE_URL": _test_database_url(),
        "PYTHONHASHSEED": str(hash_seed),
        "EPOCHA_TEST_SIM_ID": str(sim_id),
        "EPOCHA_TEST_TICK": str(tick),
        "EPOCHA_TEST_COUNTERS": json.dumps(counters),
    }
    result = subprocess.run(
        [sys.executable, "manage.py", "shell", "-c", _SUBPROCESS_FLIGHT_RUNNER_SCRIPT],
        # The repository root, not the Docker-only "/app": the CI runner checks
        # the code out elsewhere.
        cwd=str(settings.ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (
        f"subprocess (PYTHONHASHSEED={hash_seed}) exited {result.returncode}\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )


class TestFlightPathDeterminismAcrossHashSeeds:
    """SC-003, cross-interpreter: the SAME two-independent-simulation
    proof as `TestFlightPathDeterminismSC003`, but with each run executed
    in its OWN OS process under an explicitly different `PYTHONHASHSEED`
    -- closing the gap that test cannot: a bare `set`/`dict` iteration
    whose observable order happens to depend on hash randomization.
    """

    @pytest.mark.django_db(transaction=True)
    def test_two_runs_under_different_hash_seeds_produce_identical_outcomes(self):
        sim_a, tick_a, counters_a = _build_flight_scenario("A")
        sim_b, tick_b, counters_b = _build_flight_scenario("B")

        assert sim_a.id != sim_b.id  # self-check: genuinely different simulations

        # Two explicit, different, hard-coded seeds -- see this section's
        # own module-level comment for why BOTH runs go through a
        # subprocess rather than pinning only one.
        _run_process_emergency_flight_in_subprocess(sim_a.id, tick_a, counters_a, hash_seed=0)
        _run_process_emergency_flight_in_subprocess(
            sim_b.id, tick_b, counters_b, hash_seed=4_242_424_242
        )

        outcome_a = _run_outcome_by_name(sim_a)
        outcome_b = _run_outcome_by_name(sim_b)

        assert (
            outcome_a["fled_names"]
            == outcome_b["fled_names"]
            == {"Fleeing0", "Fleeing1", "Fleeing2", "Fleeing3"}
        )
        assert outcome_a["trapped_names"] == outcome_b["trapped_names"] == {"TrappedAgent"}
        assert outcome_a["event_sequence"] == outcome_b["event_sequence"]
        assert outcome_a["memory_count"] == outcome_b["memory_count"] > 0
        assert (
            outcome_a["mass_flight_agents_order"]
            == outcome_b["mass_flight_agents_order"]
            == ["Fleeing0", "Fleeing1", "Fleeing2", "Fleeing3"]
        )


class TestFlightPathDeterminismSC003:
    """SC-003: two independently constructed flight-path runs (own
    simulation, own agents, only their VALUES matching) produce identical
    outcomes -- the order-independence guarantee this module's flight
    path must hold, since it draws no randomness of its own.
    """

    @pytest.mark.django_db
    def test_two_independent_runs_produce_identical_outcomes(self):
        sim_a, tick_a, counters_a = _build_flight_scenario("A")
        sim_b, tick_b, counters_b = _build_flight_scenario("B")

        assert sim_a.id != sim_b.id  # self-check: genuinely different simulations

        _set_starvation_counters(counters_a)
        process_emergency_flight(sim_a, tick=tick_a)
        _set_starvation_counters(counters_b)
        process_emergency_flight(sim_b, tick=tick_b)

        outcome_a = _run_outcome_by_name(sim_a)
        outcome_b = _run_outcome_by_name(sim_b)

        assert (
            outcome_a["fled_names"]
            == outcome_b["fled_names"]
            == {
                "Fleeing0",
                "Fleeing1",
                "Fleeing2",
                "Fleeing3",
            }
        )
        assert outcome_a["trapped_names"] == outcome_b["trapped_names"] == {"TrappedAgent"}
        # Event TYPE/NAME sequence, in id-ascending order, must match
        # exactly between the two independently built runs -- this is
        # the order-independence proof itself, not just a same-set check.
        assert outcome_a["event_sequence"] == outcome_b["event_sequence"]
        assert outcome_a["memory_count"] == outcome_b["memory_count"] > 0
        # Strengthened per the phase-6 re-audit gate: the EXACT order of
        # MASS_FLIGHT's own "agents" list, not merely its length -- see
        # `_run_outcome_by_name`'s own docstring for why this is
        # comparable across two independently built simulations.
        assert (
            outcome_a["mass_flight_agents_order"]
            == outcome_b["mass_flight_agents_order"]
            == ["Fleeing0", "Fleeing1", "Fleeing2", "Fleeing3"]
        )

        mass_flight_a = DemographyEvent.objects.get(
            simulation=sim_a, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        mass_flight_b = DemographyEvent.objects.get(
            simulation=sim_b, event_type=DemographyEvent.EventType.MASS_FLIGHT
        )
        assert mass_flight_a.payload["trigger_ticks"] == mass_flight_b.payload["trigger_ticks"]
        assert len(mass_flight_a.payload["agents"]) == len(mass_flight_b.payload["agents"])
