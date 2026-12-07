"""Scenario tests of the newborn price defects.

SC-001 with SC-008 and SC-010 run on the diagnosis world in small: only
farmers, so food is in excess supply at every price, plus four newborns
whose entry used to inflate prices and drain the founders' cash.

SC-013 and SC-014 are acceptance measurements against thresholds fixed in
the spec: a failure there is a result to report, never a threshold to move.
"""

import logging
import statistics
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

import pytest

from epocha.apps.economy import engine
from epocha.apps.economy.initialization import initialize_economy
from epocha.apps.economy.market import (
    MIN_PRICE,
    SUBSISTENCE_NEED_PER_AGENT,
    ClearingBranch,
    _agent_offers,
)
from epocha.apps.economy.models import (
    AgentInventory,
    Currency,
    EconomicLedger,
    Loan,
    ZoneEconomy,
)
from epocha.apps.economy.rng import get_seeded_rng
from epocha.apps.economy.tests.scenario_worlds import (
    ZONE_COUNT,
    build_diagnosis_world,
    build_peasant_world,
)
from epocha.apps.simulation.engine import run_economy

# Spec SC-001: the economy runs for ticks 1-6.
LAST_TICK = 6
# Spec SC-001(b): money supply may move by at most 1% between ticks 2 and 3
# (the diagnosis measured +111% at 2,000 founders).
MAX_MONEY_SUPPLY_JUMP = 0.01
# Spec SC-001(d): median founder cash at tick 6 stays within 5% of tick 2
# (the diagnosis measured 0.043 against 17.2).
MIN_CASH_RETENTION = 0.95


@pytest.fixture
def diagnosis_world(db):
    return build_diagnosis_world()


def _founder_median_cash(simulation, currency_code, child_ids) -> float:
    inventories = simulation.agents.exclude(id__in=child_ids).values_list(
        "inventory__cash", flat=True
    )
    return statistics.median(cash.get(currency_code, 0.0) for cash in inventories)


def _market_prices(simulation) -> dict[str, dict[str, float]]:
    """Price of every good, by zone name."""
    return {
        zone_economy.zone.name: dict(zone_economy.market_prices)
        for zone_economy in ZoneEconomy.objects.filter(
            zone__world__simulation=simulation
        ).select_related("zone")
    }


def _subsistence_prices(simulation) -> list[float]:
    return [prices["subsistence"] for prices in _market_prices(simulation).values()]


def _run_ticks(simulation, child_ids) -> dict[int, dict]:
    """Run `run_economy` for ticks 1..LAST_TICK and observe each tick."""
    currency = Currency.objects.get(simulation=simulation, is_primary=True)
    observed = {}
    for tick in range(1, LAST_TICK + 1):
        run_economy(simulation)
        simulation.current_tick = tick
        simulation.save(update_fields=["current_tick"])
        currency.refresh_from_db()
        observed[tick] = {
            "money_supply": currency.total_supply,
            "market_prices": _market_prices(simulation),
            "subsistence_prices": _subsistence_prices(simulation),
            "median_cash": _founder_median_cash(simulation, currency.code, child_ids),
        }
    return observed


def _failed_checks(simulation, child_ids, observed, caplog) -> list[str]:
    """The SC-001 and SC-008 assertions, each one named when it fails.

    Collected rather than asserted one by one so that a red run reports
    every broken assertion of the scenario, not only the first.
    """
    ledger = EconomicLedger.objects.filter(simulation=simulation)
    jump = (
        abs(observed[3]["money_supply"] - observed[2]["money_supply"]) / observed[2]["money_supply"]
    )
    checks = {
        "(a) a child has a production ledger row": not ledger.filter(
            transaction_type="production", to_agent_id__in=child_ids
        ).exists(),
        f"(b) money supply moved {jump:.4f} between ticks 2 and 3": jump <= MAX_MONEY_SUPPLY_JUMP,
        "(c) luxury was traded": not ledger.filter(
            transaction_type="trade", good_category__code="luxury"
        ).exists(),
        "(d) founders' median cash fell: "
        f"{observed[LAST_TICK]['median_cash']:.4f} vs {observed[2]['median_cash']:.4f}": (
            observed[LAST_TICK]["median_cash"] >= MIN_CASH_RETENTION * observed[2]["median_cash"]
        ),
        "(e1) subsistence price is not MIN_PRICE from tick 1: "
        f"{[o['subsistence_prices'] for o in observed.values()]}": all(
            price == MIN_PRICE for o in observed.values() for price in o["subsistence_prices"]
        ),
        "(e2) no DEBUG record names the free_good branch for subsistence": any(
            record.levelno == logging.DEBUG
            and "free_good" in record.getMessage()
            and "subsistence" in record.getMessage()
            for record in caplog.records
        ),
        "SC-008 the tatonnement warning was logged": not any(
            "Tatonnement did not converge" in record.getMessage() for record in caplog.records
        ),
    }
    return [name for name, passed in checks.items() if not passed]


def test_diagnosis_scenario(diagnosis_world, caplog):
    """SC-001 (a)-(e) and SC-008 on the diagnosis world, run six ticks.

    Pins the correct outcome of the model in this world: food is a free
    good (price `MIN_PRICE`), newborns do not produce, money is conserved
    and founders keep their cash.

    Checks (b) and (d) never failed on the old code at this scale (the money
    supply and the founders' cash only broke at the diagnosis scale): they
    guard against regression only; the red-on-old-code checks are (a), (c)
    and (e).
    """
    simulation, children = diagnosis_world
    child_ids = [child.id for child in children]
    caplog.set_level(logging.DEBUG)

    observed = _run_ticks(simulation, child_ids)

    assert _failed_checks(simulation, child_ids, observed, caplog) == []


class ClearingRecorder:
    """Per (tick, zone) record of what the clearing of `subsistence` saw and decided.

    The economy tick keeps no trace of the branch that fixed a price, the
    supply and the gap behind it, or the output value it valued, so the
    acceptance measurements observe the three calls that carry them
    (`_clear_zone_market`, `clearing_prices`, `partition_output_value`)
    and let the real code run unchanged.

    One record per zone clearing: tick, zone, prices, branches, S (supply
    of subsistence), G (sum of the gaps), C_b (cash of the buyers with a
    gap), eps, p_base, Q (zone production of subsistence) and V (zone
    output value at the clearing prices).
    """

    GOOD = "subsistence"

    def __init__(self):
        self.records: list[dict] = []

    @contextmanager
    def attached(self):
        real_zone_market = engine._clear_zone_market
        real_clearing = engine.clearing_prices
        real_partition = engine.partition_output_value

        def zone_market(inventories, goods, old_prices, base_prices, zone_name, tick):
            self.records.append({"tick": tick, "zone": zone_name})
            return real_zone_market(inventories, goods, old_prices, base_prices, zone_name, tick)

        def clearing(inventories, goods, current_prices, base_prices=None):
            prices, branches = real_clearing(inventories, goods, current_prices, base_prices)
            self.records[-1].update(
                self._supply_and_gap(inventories, goods, base_prices or {}),
                prices=prices,
                branches=branches,
            )
            return prices, branches

        def partition(zone_production, *args, **kwargs):
            record = self.records[-1]
            record["Q"] = zone_production.get(self.GOOD, 0.0)
            record["V"] = sum(
                quantity * record["prices"].get(good, 0.0)
                for good, quantity in zone_production.items()
            )
            return real_partition(zone_production, *args, **kwargs)

        with (
            mock.patch.object(engine, "_clear_zone_market", side_effect=zone_market),
            mock.patch.object(engine, "clearing_prices", side_effect=clearing),
            mock.patch.object(engine, "partition_output_value", side_effect=partition),
        ):
            yield

    def _supply_and_gap(self, inventories, goods, base_prices) -> dict:
        essential = {good["code"] for good in goods if good["is_essential"]}
        eps = next(good for good in goods if good["code"] == self.GOOD)["price_elasticity"]
        gaps = [
            max(0.0, SUBSISTENCE_NEED_PER_AGENT - inv["holdings"].get(self.GOOD, 0.0))
            for inv in inventories
        ]
        return {
            "S": sum(_agent_offers(inv, essential).get(self.GOOD, 0.0) for inv in inventories),
            "G": sum(gaps),
            "C_b": sum(inv["cash_amount"] for inv, gap in zip(inventories, gaps) if gap > 0),
            "eps": eps,
            "p_base": base_prices.get(self.GOOD, 1.0),
        }

    def branch_of(self, record) -> ClearingBranch:
        return record["branches"][self.GOOD]

    def price_of(self, record) -> float:
        return record["prices"][self.GOOD]


def _print_series(label, recorder, money_by_tick):
    """One line per (tick, zone) with every figure the acceptance reads."""
    print(f"\n{label}")
    for record in recorder.records:
        branches = {good: branch.value for good, branch in record["branches"].items()}
        print(
            f"tick={record['tick']} zone={record['zone']} V={record['V']:.6g} "
            f"M={money_by_tick[record['tick']]:.6g} S={record['S']:.6g} G={record['G']:.6g} "
            f"prices={record['prices']} branches={branches}"
        )


# Spec SC-013: the world of roles outside the five-role map, 100 + 100.
UNMAPPED_ROLES = ["villager", "citizen"]
UNMAPPED_FOUNDER_COUNT = 200
# Spec SC-013(c): money supply moves by at most 5% per tick.
MAX_MONEY_SUPPLY_STEP = 0.05
# Spec FR-002: agents of at least this age produce.
PRODUCING_AGE_YEARS = 10


def _subsistence_ceiling_violations(recorder) -> list[dict]:
    """Ceiling clearings whose supply exceeds G * 100^(-eps), the necessary condition.

    The cap is `MAX_PRICE_RATIO` = 100 times the anchor, and the essential
    demand at the cap is at most G * 100^(-eps) (spec Fondamenti), so a
    ceiling with more supply than that cannot come from the demand.
    """
    return [
        record
        for record in recorder.records
        if recorder.branch_of(record) is ClearingBranch.CEILING
        and record["S"] > record["G"] * 100 ** (-record["eps"])
    ]


@pytest.mark.django_db
def test_unmapped_roles_world(capsys):
    """SC-013: a world of unmapped roles (acceptance measurement, spec D-10).

    Not a regression test: the thresholds are fixed by the spec and a
    failure here is a result for the Trinity, never a threshold to move.
    """
    simulation = build_peasant_world(n_founders=UNMAPPED_FOUNDER_COUNT, roles=UNMAPPED_ROLES)
    initialize_economy(simulation, "pre_industrial")
    recorder = ClearingRecorder()

    with recorder.attached():
        observed = _run_ticks(simulation, child_ids=[])

    money_by_tick = {tick: o["money_supply"] for tick, o in observed.items()}
    with capsys.disabled():
        _print_series("SC-013 series", recorder, money_by_tick)

    producing = EconomicLedger.objects.filter(simulation=simulation, transaction_type="production")
    assert set(producing.values_list("good_category__code", flat=True)) == {"subsistence"}
    assert set(producing.values_list("to_agent_id", flat=True)) == set(
        simulation.agents.values_list("id", flat=True)
    )
    assert len(recorder.records) == LAST_TICK * ZONE_COUNT
    assert _subsistence_ceiling_violations(recorder) == []
    shortage_share = sum(
        recorder.branch_of(record) in (ClearingBranch.NO_SUPPLY, ClearingBranch.CEILING)
        for record in recorder.records
    ) / len(recorder.records)
    assert shortage_share == 0
    steps = [
        abs(money_by_tick[tick] - money_by_tick[tick - 1]) / money_by_tick[tick - 1]
        for tick in range(2, LAST_TICK + 1)
    ]
    with capsys.disabled():
        print(f"SC-013 largest money supply step (ticks 2-6): {max(steps):.6%}")
    assert max(steps) <= MAX_MONEY_SUPPLY_STEP


# Spec SC-014: one zone in a shortage of food that lasts six ticks.
SHORTAGE_FARMERS = 20
SHORTAGE_HUNGRY = 180
# Relative tolerance of SC-014 (a) and (b): `brentq` stops ln p at xtol = 1e-9.
CLEARING_RELATIVE_TOLERANCE = 1e-8
# Absolute tolerance of SC-014 (c).
MONEY_ABSOLUTE_TOLERANCE = 1e-9


def build_shortage_world() -> tuple:
    """(simulation, hungry agent ids): one zone, no government, no loans.

    The hungry agents hold no food and do not produce (they are passed to
    the economy as non-producing, the way children are), so the farmers'
    surplus stays under the sum of the gaps.
    """
    simulation = build_peasant_world(
        n_founders=SHORTAGE_FARMERS + SHORTAGE_HUNGRY,
        roles=["farmer"],
        zone_count=1,
        with_government=False,
    )
    initialize_economy(simulation, "pre_industrial")
    agent_ids = list(simulation.agents.order_by("id").values_list("id", flat=True))
    hungry_ids = agent_ids[SHORTAGE_FARMERS:]
    for inventory in AgentInventory.objects.filter(agent_id__in=hungry_ids):
        inventory.holdings = {}
        inventory.save(update_fields=["holdings"])
    return simulation, frozenset(hungry_ids)


def _interior_price_bound(record) -> float:
    """SC-014 (a): min(C_b / S, p_base (G / S)^(1/eps)); the second term needs eps > 0."""
    cash_bound = record["C_b"] / record["S"]
    if record["eps"] == 0:
        return cash_bound
    return min(cash_bound, record["p_base"] * (record["G"] / record["S"]) ** (1 / record["eps"]))


def _run_shortage(simulation, hungry_ids, recorder) -> dict[int, float]:
    """Six ticks of `process_economy_tick_new`; money supply by tick (0 = before)."""
    currency = Currency.objects.get(simulation=simulation, is_primary=True)
    money = {0: currency.total_supply}
    with recorder.attached():
        for tick in range(1, LAST_TICK + 1):
            engine.process_economy_tick_new(simulation, tick, non_producing_agent_ids=hungry_ids)
            currency.refresh_from_db()
            money[tick] = currency.total_supply
    return money


@pytest.mark.django_db
def test_essential_shortage_money_creation(capsys):
    """SC-014: in a food shortage the price and the money created stay bounded.

    Acceptance measurement of a bound (spec D-10): (c) failing would mean
    another source of money and stops the gate.
    """
    simulation, hungry_ids = build_shortage_world()
    assert not Loan.objects.filter(simulation=simulation).exists()
    recorder = ClearingRecorder()

    money = _run_shortage(simulation, hungry_ids, recorder)

    with capsys.disabled():
        _print_series("SC-014 series", recorder, money)
        for record in recorder.records:
            print(
                f"tick={record['tick']} C_b={record['C_b']:.6g} Q={record['Q']:.6g} "
                f"p={recorder.price_of(record):.9g} branch={recorder.branch_of(record).value}"
            )

    assert len(recorder.records) == LAST_TICK
    assert all(record["S"] < record["G"] for record in recorder.records), "precondition S < G"
    interior = [
        record
        for record in recorder.records
        if recorder.branch_of(record) is ClearingBranch.INTERIOR_ROOT
    ]
    assert interior, "no interior root: bounds (a) and (b) would be vacuous"
    for record in interior:
        assert recorder.price_of(record) <= _interior_price_bound(record) * (
            1 + CLEARING_RELATIVE_TOLERANCE
        )
        created = record["Q"] * recorder.price_of(record)
        assert created <= record["Q"] * _interior_price_bound(record) + (
            CLEARING_RELATIVE_TOLERANCE * created
        )
    for record in recorder.records:
        assert money[record["tick"]] - money[record["tick"] - 1] <= (
            record["V"] + MONEY_ABSOLUTE_TOLERANCE
        )


def _ledger_rows(simulation) -> list[tuple]:
    """Every ledger row with agents and goods by name, in insertion order.

    Names, not ids: two runs live in two simulations, so their ids differ.
    The insertion order is part of what SC-010 compares: it must not follow
    the ids (it did, through a `set` of agent ids in the tax step).
    """
    rows = EconomicLedger.objects.filter(simulation=simulation).select_related(
        "from_agent", "to_agent", "good_category", "currency"
    )
    return [
        (
            row.tick,
            row.from_agent and row.from_agent.name,
            row.to_agent and row.to_agent.name,
            row.currency.code,
            row.good_category and row.good_category.code,
            row.quantity,
            row.unit_price,
            row.total_amount,
            row.transaction_type,
        )
        for row in rows.order_by("id")
    ]


@contextmanager
def _rng_keyed_by_seed_only():
    """Draw the initialization RNG from the seed alone, not from the row id.

    The economy RNG is keyed by (simulation id, seed, tick, phase)
    (`economy/rng.py`, R7-RNG-1), so two simulation rows never share a
    stream and "the same seed" can only be compared with the id pinned.
    The initial cash draw is the only RNG use on the economy tick path;
    pricing, clearing and settlement run unpatched.
    """
    real_rng = get_seeded_rng
    with mock.patch(
        "epocha.apps.economy.initialization.get_seeded_rng",
        side_effect=lambda simulation, tick, phase: real_rng(
            SimpleNamespace(id=0, seed=simulation.seed), tick, phase
        ),
    ):
        yield


def _run_diagnosis_world() -> tuple:
    simulation, children = build_diagnosis_world()
    observed = _run_ticks(simulation, [child.id for child in children])
    return observed, _ledger_rows(simulation)


def _run_shortage_world() -> tuple:
    """The SC-014 world, whose clearing takes the interior-root branch."""
    simulation, hungry_ids = build_shortage_world()
    money = _run_shortage(simulation, hungry_ids, ClearingRecorder())
    return (money, _market_prices(simulation)), _ledger_rows(simulation)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "run_world",
    [_run_diagnosis_world, _run_shortage_world],
    ids=["diagnosis-world", "shortage-world"],
)
def test_seeded_runs_are_bit_identical(run_world):
    """SC-010: two runs of a world with the same seed agree bit for bit.

    Prices, money supply, cash and every ledger row are compared with `==`
    on the stored floats, not with a tolerance: determinism is exact or it
    is not determinism. The diagnosis world is the SC-001 fixture; it clears
    every good as a free good or without supply, so the shortage world
    (interior root, `brentq` at work) is run too, or the root finder would
    never be exercised.
    """
    with _rng_keyed_by_seed_only():
        first_observed, first_ledger = run_world()
        second_observed, second_ledger = run_world()

    assert first_ledger, "the run produced no ledger rows: the comparison would be vacuous"
    assert first_observed == second_observed
    assert first_ledger == second_ledger
