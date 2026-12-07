"""The demography block, seen from the tick loop that now calls it.

The largest gap this project carried was a complete, audited scientific model
that never ran: five demography modules and a tick loop that called none of
them. These tests cover the seam -- where the block hangs in the tick, and
that a simulation which never opted in is left exactly as it was.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from django.contrib.gis.geos import Point, Polygon

from epocha.apps.agents.models import Agent
from epocha.apps.demography import orchestrator as orchestrator_module
from epocha.apps.demography.models import DemographyEvent
from epocha.apps.simulation.models import Simulation
from epocha.apps.simulation.tasks import run_simulation_loop
from epocha.apps.users.models import User
from epocha.apps.world.models import Government, World, Zone

TICKS_PER_YEAR = 365.0


def _simulation(db_marker, *, demography: bool):
    user = User.objects.create_user(
        email=f"wiring{demography}@epocha.dev",
        username=f"wiringuser{demography}",
        password="pass1234",
    )
    config = {"demography_enabled": True} if demography else {}
    sim = Simulation.objects.create(
        name=f"WiringTest{demography}",
        seed=2026,
        owner=user,
        current_tick=50,
        status=Simulation.Status.RUNNING,
        config=config,
    )
    world = World.objects.create(simulation=sim, stability_index=0.7)
    Government.objects.create(simulation=sim)
    zone = Zone.objects.create(
        world=world,
        name="WiringZone",
        zone_type="residential",
        boundary=Polygon.from_bbox((0, 0, 100, 100)),
        center=Point(50, 50),
    )
    return sim, zone


def _agent(sim, zone, name, age=40, **kwargs):
    defaults = dict(
        role="farmer",
        location=Point(50, 50),
        health=1.0,
        wealth=100.0,
        age=age,
        birth_tick=int(sim.current_tick - age * TICKS_PER_YEAR),
        education_level=0.5,
        social_class="working",
        gender=Agent.Gender.MALE,
        personality={},
    )
    defaults.update(kwargs)
    return Agent.objects.create(simulation=sim, name=name, zone=zone, **defaults)


@pytest.mark.django_db
def test_demography_runs_before_the_agent_chord(monkeypatch):
    """The order the plan settled on, asserted where it is observable.

    Agents deciding at tick T must see the population tick T actually has,
    so the block runs before the chord header is built. The visible
    consequence: an agent who dies in the block is absent from that header.
    """
    sim, zone = _simulation(None, demography=True)
    victim = _agent(sim, zone, "Vittima", age=95)
    survivor = _agent(sim, zone, "Superstite", age=25)

    observed_headers = []

    def _fake_chord(header):
        observed_headers.append(header)
        return lambda callback: None

    monkeypatch.setattr("epocha.apps.simulation.tasks.chord", _fake_chord)

    # The oldest agent dies and the younger one survives: the block certainly
    # changes the living population before the header is built, without
    # emptying it. An empty population would make the loop call its own
    # callback and re-enqueue itself, which under eager Celery recurses --
    # a pre-existing property of the loop, and not what this test is about.
    real_stream_for = orchestrator_module.stream_for

    def _scripted_mortality(simulation, tick, phase):
        if phase == "mortality":
            return _ScriptedRandom([0.0, 0.5])  # victim dies, then its cause
        return real_stream_for(simulation, tick, phase)

    monkeypatch.setattr(orchestrator_module, "stream_for", _scripted_mortality)

    run_simulation_loop(sim.id)

    victim.refresh_from_db()
    survivor.refresh_from_db()
    assert victim.is_alive is False
    assert survivor.is_alive is True
    assert observed_headers, "the chord header was never built"
    header_agent_ids = {sig.args[0] for sig in observed_headers[0]}
    assert victim.id not in header_agent_ids, (
        "an agent who died in the demography block is still in this tick's chord: "
        "the block is running after the header is built"
    )
    assert survivor.id in header_agent_ids

    # The block must receive the tick being processed, not the not-yet-
    # advanced `current_tick`. An off-by-one here dates every death, birth
    # and `birth_tick` one tick early for the whole run, and nothing above
    # can see it: liveness and chord membership are tick-blind.
    assert victim.death_tick == 51
    death_event = DemographyEvent.objects.get(
        simulation=sim, event_type=DemographyEvent.EventType.DEATH
    )
    assert death_event.tick == 51


class _ScriptedRandom:
    """Dictated draws, so exactly one agent dies. Exhausted, it returns 1.0,
    which lets everyone else live."""

    def __init__(self, draws):
        self._draws = list(draws)

    def random(self):
        return self._draws.pop(0) if self._draws else 1.0

    def gauss(self, mu, sigma):
        return mu

    def randrange(self, n):
        return 0

    def choice(self, seq):
        return seq[0]


@pytest.mark.django_db
def test_a_simulation_without_demography_is_untouched(monkeypatch):
    """FR-009 and SC-004: same behaviour, no demography events.

    Silence is not consent -- a simulation that never declared the dedicated
    key must run exactly as it did before this subsystem was wired.
    """
    sim, zone = _simulation(None, demography=False)
    agent = _agent(sim, zone, "Indifferente", age=40)

    monkeypatch.setattr("epocha.apps.simulation.tasks.chord", lambda header: lambda callback: None)

    run_simulation_loop(sim.id)

    agent.refresh_from_db()
    assert agent.is_alive is True
    assert not DemographyEvent.objects.filter(simulation=sim).exists()


@pytest.mark.django_db
def test_disabled_demography_costs_no_query(monkeypatch, django_assert_num_queries):
    """The block returns before touching the database when it is off.

    This is what makes the invariance measurable rather than asserted: a
    single call, wrapped, counted.
    """
    from epocha.apps.demography.orchestrator import run_demography_tick

    sim, zone = _simulation(None, demography=False)
    _agent(sim, zone, "Indifferente", age=40)

    with django_assert_num_queries(0):
        run_demography_tick(sim, tick=51)


@pytest.mark.django_db
def test_a_missing_template_does_not_abort_the_tick(monkeypatch):
    """Degradation by name, not by a blind `except Exception`."""
    sim, zone = _simulation(None, demography=True)
    sim.config = {"demography_enabled": True, "demography_template": "no_such_era"}
    sim.save()
    agent = _agent(sim, zone, "Immune", age=40)

    monkeypatch.setattr("epocha.apps.simulation.tasks.chord", lambda header: lambda callback: None)

    run_simulation_loop(sim.id)

    agent.refresh_from_db()
    assert agent.is_alive is True
    assert not DemographyEvent.objects.filter(simulation=sim).exists()


def _header_agent_ids(monkeypatch, sim):
    """Run one loop iteration and return the agent ids the chord was built for.

    Every vital stream is scripted to "nobody dies, nobody is born", so the
    population the chord sees is the one the test created -- the outcome does
    not depend on the simulation's primary key, which the seeded streams mix
    into their seed.
    """
    headers = []
    monkeypatch.setattr(
        "epocha.apps.simulation.tasks.chord",
        lambda header: headers.append(header) or (lambda callback: None),
    )
    monkeypatch.setattr(
        orchestrator_module, "stream_for", lambda simulation, tick, phase: _ScriptedRandom([])
    )
    run_simulation_loop(sim.id)
    assert headers, "the chord header was never built"
    return {signature.args[0] for signature in headers[0]}


@pytest.mark.django_db
def test_a_minor_is_not_asked_to_decide_an_adult_still_is(monkeypatch):
    """The guarantee `coordinate_family_migration` documents and assigns to the
    orchestrator: a minor gets no `process_agent_turn` task, hence no
    `DecisionLog` row and no `move_to` choice that would take it out of its
    household alone."""
    sim, zone = _simulation(None, demography=True)
    newborn = _agent(sim, zone, "Neonato", age=0)
    child = _agent(sim, zone, "Bambino", age=10)
    adult = _agent(sim, zone, "Adulto", age=40)

    header_ids = _header_agent_ids(monkeypatch, sim)

    assert header_ids == {adult.id}
    assert newborn.id not in header_ids and child.id not in header_ids


@pytest.mark.django_db
def test_a_population_of_minors_only_finalizes_the_tick_directly(monkeypatch):
    """All living agents excluded is the empty-header case: the loop must take
    the existing direct-finalize path, not hand Celery an empty chord."""
    sim, zone = _simulation(None, demography=True)
    _agent(sim, zone, "Neonato", age=0)
    monkeypatch.setattr(
        orchestrator_module, "stream_for", lambda simulation, tick, phase: _ScriptedRandom([])
    )
    finalize = MagicMock()
    monkeypatch.setattr("epocha.apps.simulation.tasks.finalize_tick", finalize)
    chord = MagicMock()
    monkeypatch.setattr("epocha.apps.simulation.tasks.chord", chord)

    run_simulation_loop(sim.id)

    finalize.assert_called_once_with([], sim.id, 51)
    chord.assert_not_called()


@pytest.mark.django_db
def test_without_demography_every_living_agent_still_decides(monkeypatch):
    """A simulation that never opted in keeps its behaviour: a young agent in
    it is asked to decide exactly as before."""
    sim, zone = _simulation(None, demography=False)
    young = _agent(sim, zone, "Giovane", age=3)
    adult = _agent(sim, zone, "Adulto", age=40)

    header_ids = _header_agent_ids(monkeypatch, sim)

    assert header_ids == {young.id, adult.id}


# --- Children do not produce (price-defects spec FR-003, FR-004, SC-001b) ---


def _production_rows(simulation, agent):
    from epocha.apps.economy.models import EconomicLedger

    return EconomicLedger.objects.filter(
        simulation=simulation, transaction_type="production", to_agent=agent
    )


def _newborn_world():
    from epocha.apps.economy.initialization import initialize_economy
    from epocha.apps.economy.tests.scenario_worlds import add_children, build_peasant_world

    simulation = build_peasant_world(n_founders=4, roles=["farmer"])
    initialize_economy(simulation, "pre_industrial")
    (child,) = add_children(simulation, 1, birth_tick=1)
    return simulation, child


@pytest.mark.django_db
def test_run_tick_child_produces_nothing(monkeypatch):
    """SC-001b: the synchronous tick path applies the same age rule."""
    from epocha.apps.simulation.engine import SimulationEngine

    monkeypatch.setattr(
        "epocha.apps.simulation.engine.process_agent_decision", lambda *a, **k: {"action": "rest"}
    )
    simulation, child = _newborn_world()
    adult = Agent.objects.filter(simulation=simulation).exclude(id=child.id).first()

    SimulationEngine(simulation).run_tick()

    assert not _production_rows(simulation, child).exists()
    assert _production_rows(simulation, adult).exists(), "precondition: adults do produce"


@pytest.mark.django_db
def test_run_economy_passes_children_to_the_economy():
    """FR-004: `run_economy` hands the economy the ids of the agents under ten."""
    from unittest import mock

    from epocha.apps.demography.orchestrator import child_agent_ids
    from epocha.apps.economy.engine import process_economy_tick_new
    from epocha.apps.simulation.engine import run_economy

    simulation, child = _newborn_world()
    expected = frozenset(child_agent_ids(simulation, simulation.current_tick + 1))

    with mock.patch(
        "epocha.apps.economy.engine.process_economy_tick_new", wraps=process_economy_tick_new
    ) as spy:
        run_economy(simulation)

    passed = spy.call_args.kwargs["non_producing_agent_ids"]
    assert child.id in passed
    assert isinstance(passed, frozenset)
    assert passed == expected


@pytest.mark.django_db
def test_age_rule_applies_without_demography():
    """US1 scenario 3: the age rule needs no demography block, only `age`."""
    from epocha.apps.economy.initialization import initialize_economy
    from epocha.apps.economy.tests.scenario_worlds import build_peasant_world
    from epocha.apps.simulation.engine import run_economy

    simulation = build_peasant_world(n_founders=0, roles=["farmer"], demography=False)
    zone = Zone.objects.filter(world__simulation=simulation).order_by("id").first()
    initialize_economy(simulation, "pre_industrial")
    nine, ten = (
        Agent.objects.create(
            simulation=simulation,
            name=f"Aged{age}",
            role="farmer",
            social_class="working",
            age=age,
            birth_tick=None,
            zone=zone,
            location=zone.center,
            personality={},
        )
        for age in (9, 10)
    )

    run_economy(simulation)

    assert not _production_rows(simulation, nine).exists()
    assert _production_rows(simulation, ten).exists()
