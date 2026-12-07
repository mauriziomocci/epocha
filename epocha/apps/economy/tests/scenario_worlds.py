"""Builders of the small peasant worlds the price-defect scenarios run on.

One builder serves the diagnosis scenario (SC-001), the query-cost
baselines (SC-009) and the acceptance measurements, so that every test
describes its world by the few numbers that differ and never by a copy of
the setup.
"""

import uuid
from collections.abc import Sequence

from django.contrib.gis.geos import Point, Polygon

from epocha.apps.agents.models import Agent
from epocha.apps.economy.initialization import initialize_economy
from epocha.apps.simulation.models import Simulation
from epocha.apps.users.models import User
from epocha.apps.world.models import Government, World, Zone

HOURS_PER_YEAR = 8760.0

# A founder's age in years: any value of at least 10 keeps the founder an
# adult for the production rule of FR-001, so the exact value does not
# matter; 25 is the `Agent.age` default.
FOUNDER_AGE_YEARS = 25

# Number of zones of the scenario world. Two is the smallest world with a
# market per zone and trade pressure between them, as in the diagnosis
# (spec SC-001: "su due zone").
ZONE_COUNT = 2


def _zone_boundary(index: int) -> tuple[Polygon, Point]:
    """Disjoint 100 x 100 square of the zone `index`, with its centre."""
    x0 = index * 120
    return Polygon.from_bbox((x0, 0, x0 + 100, 100)), Point(x0 + 50, 50)


def _create_world(
    *, tick_duration_hours: float, demography: bool, with_government: bool, zone_count: int
):
    """Simulation, world and zones, with no agents yet."""
    # A fresh owner per world: one test may build several worlds.
    suffix = uuid.uuid4().hex[:8]
    user = User.objects.create_user(
        email=f"scenario{suffix}@epocha.dev", username=f"scenario{suffix}", password="pass1234"
    )
    simulation = Simulation.objects.create(
        name="ScenarioWorld",
        seed=42,
        owner=user,
        config={"demography_enabled": True} if demography else {},
    )
    world = World.objects.create(
        simulation=simulation, distance_scale=133.0, tick_duration_hours=tick_duration_hours
    )
    if with_government:
        Government.objects.create(simulation=simulation, government_type="monarchy")
    zones = []
    for index in range(zone_count):
        boundary, center = _zone_boundary(index)
        zones.append(
            Zone.objects.create(
                world=world,
                name=f"ScenarioZone{index}",
                zone_type="rural",
                boundary=boundary,
                center=center,
            )
        )
    return simulation, zones


def _founders(simulation, zones, roles: Sequence[str], count: int, birth_tick: int) -> list[Agent]:
    """`count` adult working-class agents, roles and zones split evenly.

    Agent i sits in zone i % len(zones) and takes role (i // len(zones)) %
    len(roles), so each role is spread over every zone.
    """
    return [
        Agent(
            simulation=simulation,
            name=f"Founder{i}",
            role=roles[(i // len(zones)) % len(roles)],
            social_class="working",
            age=FOUNDER_AGE_YEARS,
            birth_tick=birth_tick,
            zone=zones[i % len(zones)],
            location=zones[i % len(zones)].center,
            personality={},
        )
        for i in range(count)
    ]


def build_peasant_world(
    *,
    n_founders: int,
    roles: Sequence[str],
    tick_duration_hours: float = 730,
    demography: bool = True,
    with_government: bool = True,
    zone_count: int = ZONE_COUNT,
) -> Simulation:
    """A simulation of adult working-class founders on `zone_count` zones.

    Why `birth_tick` is negative: the founders must be adults at tick 1
    whatever the tick length, and a negative birth tick is the canonical
    way to say "older than the simulation" (`Agent.birth_tick`).

    The economy is not initialised here: the test calls `initialize_economy`
    itself, so it can add agents before or after the economy distributes cash.
    """
    simulation, zones = _create_world(
        tick_duration_hours=tick_duration_hours,
        demography=demography,
        with_government=with_government,
        zone_count=zone_count,
    )
    adult_birth_tick = -int(FOUNDER_AGE_YEARS * HOURS_PER_YEAR / tick_duration_hours)
    Agent.objects.bulk_create(_founders(simulation, zones, roles, n_founders, adult_birth_tick))
    return simulation


def add_children(
    simulation: Simulation, count: int, birth_tick: int, role: str = "child"
) -> list[Agent]:
    """`count` agents born at `birth_tick`, spread over the zones.

    Called after `initialize_economy`, the children enter the economy the
    way a birth does: with no inventory until the economy creates one.
    """
    zones = list(Zone.objects.filter(world__simulation=simulation).order_by("id"))
    children = [
        Agent(
            simulation=simulation,
            name=f"Child{i}",
            role=role,
            social_class="working",
            age=0,
            birth_tick=birth_tick,
            zone=zones[i % len(zones)],
            location=zones[i % len(zones)].center,
            personality={},
        )
        for i in range(count)
    ]
    return Agent.objects.bulk_create(children)


# Spec SC-001: the diagnosis world in small is 200 founders, all farmers,
# and 4 children born at tick 1.
DIAGNOSIS_FOUNDER_COUNT = 200
DIAGNOSIS_CHILD_COUNT = 4
DIAGNOSIS_CHILD_BIRTH_TICK = 1


def build_diagnosis_world() -> tuple[Simulation, list[Agent]]:
    """The SC-001 world with its economy initialised: (simulation, children)."""
    simulation = build_peasant_world(n_founders=DIAGNOSIS_FOUNDER_COUNT, roles=["farmer"])
    initialize_economy(simulation, "pre_industrial")
    children = add_children(simulation, DIAGNOSIS_CHILD_COUNT, DIAGNOSIS_CHILD_BIRTH_TICK)
    return simulation, children
