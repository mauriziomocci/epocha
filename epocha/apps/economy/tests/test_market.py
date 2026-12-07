"""Tests for the per-good market clearing of one zone.

Source: Walras (1874) for the clearing condition D(p) = S; Brent (1973)
for the root finder.
"""

import pytest

from epocha.apps.economy import market
from epocha.apps.economy.market import (
    ClearingBranch,
    clearing_prices,
    collect_supply_and_demand,
    execute_trades,
)


def _agent(agent_id, holdings, cash=0.0, good="subsistence"):
    return {
        "agent_id": agent_id,
        "holdings": {good: holdings} if holdings else {},
        "cash_amount": cash,
        "is_hoarding": False,
    }


def _buyers(count, *, holdings, cash, good="subsistence", first_id=1):
    return [_agent(first_id + i, holdings, cash, good) for i in range(count)]


def _seller(supply, *, good="subsistence", reserve=1.0, agent_id=10_000):
    """An agent whose offer of ``good`` is ``supply`` (holding = reserve + supply)."""
    return _agent(agent_id, reserve + supply, 0.0, good)


ESSENTIAL = [{"code": "subsistence", "is_essential": True, "price_elasticity": 0.3}]
LUXURY = [{"code": "luxury", "is_essential": False, "price_elasticity": 1.0}]


class TestClearingDirection:
    """Principles of the old tatonnement tests, on the clearing function:
    the price moves toward the excess and stays positive."""

    def test_shortage_raises_price_above_base(self):
        inventories = _buyers(10, holdings=0.0, cash=100.0) + [_seller(4.0)]
        prices, _ = clearing_prices(
            inventories, ESSENTIAL, {"subsistence": 3.0}, {"subsistence": 3.0}
        )
        assert prices["subsistence"] > 3.0

    def test_excess_supply_lowers_price(self):
        inventories = _buyers(2, holdings=0.0, cash=100.0) + [_seller(50.0)]
        prices, _ = clearing_prices(
            inventories, ESSENTIAL, {"subsistence": 3.0}, {"subsistence": 3.0}
        )
        assert 0.0 < prices["subsistence"] < 3.0

    def test_interior_price_clears_the_market(self):
        inventories = _buyers(10, holdings=0.0, cash=100.0) + [_seller(4.0)]
        base = {"subsistence": 3.0}
        prices, branches = clearing_prices(inventories, ESSENTIAL, base, base)
        assert branches["subsistence"] == ClearingBranch.INTERIOR_ROOT
        supply, demand, _ = collect_supply_and_demand(inventories, ESSENTIAL, prices, base)
        assert demand["subsistence"] == pytest.approx(supply["subsistence"], rel=1e-6)

    def test_each_good_moves_toward_its_own_excess(self):
        buyers = [
            {
                "agent_id": i,
                "holdings": {},
                "cash_amount": 100.0,
                "is_hoarding": False,
            }
            for i in range(10)
        ]
        seller = {
            "agent_id": 10_000,
            "holdings": {"subsistence": 5.0, "luxury": 500.0},
            "cash_amount": 0.0,
            "is_hoarding": False,
        }
        start = {"subsistence": 3.0, "luxury": 50.0}
        prices, _ = clearing_prices(buyers + [seller], ESSENTIAL + LUXURY, start, start)
        assert prices["subsistence"] > 3.0  # shortage of the essential good
        assert prices["luxury"] < 50.0  # luxury supply far above the budgets

    def test_zero_supply_keeps_the_previous_price(self):
        """Replaces the epsilon-floor test: no supply, no market, price unchanged."""
        inventories = _buyers(10, holdings=0.0, cash=100.0)
        prices, branches = clearing_prices(
            inventories, ESSENTIAL, {"subsistence": 3.0}, {"subsistence": 3.0}
        )
        assert prices["subsistence"] == 3.0
        assert branches["subsistence"] == ClearingBranch.NO_SUPPLY

    def test_prices_never_negative_in_a_flooded_market(self):
        inventories = [_agent(1, 0.0, 10.0), _seller(1000.0)]
        prices, _ = clearing_prices(
            inventories, ESSENTIAL, {"subsistence": 0.1}, {"subsistence": 0.1}
        )
        assert prices["subsistence"] > 0.0

    def test_no_supply_price_is_not_bumped_from_an_inflated_start(self):
        """Old MKT-6 case: previous 150, base 1, no supply, demand 50: price stays 150.

        The ceiling anchoring of the old zero-supply bump is tested in
        ``test_ceiling_anchored_to_base_price_not_previous``.
        """
        inventories = _buyers(50, holdings=0.0, cash=100.0)
        prices, branches = clearing_prices(
            inventories, ESSENTIAL, {"subsistence": 150.0}, {"subsistence": 1.0}
        )
        assert prices["subsistence"] == 150.0
        assert branches["subsistence"] == ClearingBranch.NO_SUPPLY


class TestClearingPrices:
    """Per-good clearing price: the root of D(p) = S (spec FR-008, FR-009).

    Source: Walras (1874) for the clearing condition; Brent (1973) for the
    root finder. Branches: no supply, free good, ceiling, interior root.
    """

    def _clear(self, inventories, goods, prices, base_prices):
        return clearing_prices(inventories, goods, prices, base_prices)

    def test_essential_shortage_clears_at_cash_over_supply(self):
        """SC-004: 10 buyers (gap 1, cash 6), supply 4, base 3: price 60 / 4 = 15."""
        inventories = _buyers(10, holdings=0.0, cash=6.0) + [_seller(4.0)]
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": 3.0}, {"subsistence": 3.0}
        )
        assert prices["subsistence"] == pytest.approx(15.0, rel=1e-6)
        assert branches["subsistence"] == ClearingBranch.INTERIOR_ROOT

    @pytest.mark.parametrize(
        ("supply", "expected_price", "expected_branch"),
        [
            (0.99, 0.99 ** (-1 / 0.3), ClearingBranch.INTERIOR_ROOT),
            (0.26, 0.26 ** (-1 / 0.3), ClearingBranch.INTERIOR_ROOT),
            (0.2, 100.0, ClearingBranch.CEILING),
        ],
    )
    def test_mild_shortage_with_rich_buyers(self, supply, expected_price, expected_branch):
        """SC-015 (a)-(c): 10 buyers, gap 0.1, cash 100, base 1, eps 0.3."""
        inventories = _buyers(10, holdings=0.9, cash=100.0) + [_seller(supply)]
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": 1.0}
        )
        assert prices["subsistence"] == pytest.approx(expected_price, rel=1e-8)
        assert branches["subsistence"] == expected_branch

    def test_supply_equal_to_the_sum_of_gaps_is_free_good(self):
        """SC-015 (d): 8 buyers with gap 0.125 (exact in binary), supply 1.0."""
        inventories = _buyers(8, holdings=0.875, cash=100.0) + [_seller(1.0)]
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": 1.0}
        )
        assert prices["subsistence"] == market.MIN_PRICE
        assert branches["subsistence"] == ClearingBranch.FREE_GOOD

    @pytest.mark.parametrize("with_buyers", [True, False], ids=["demand", "no-demand"])
    def test_no_supply_keeps_previous_price(self, with_buyers):
        """SC-003 (a): supply 0, with or without demand: price unchanged, no trade."""
        inventories = _buyers(10, holdings=0.0, cash=100.0) if with_buyers else []
        previous = {"subsistence": 3.0}
        prices, branches = self._clear(inventories, ESSENTIAL, previous, {"subsistence": 3.0})
        assert prices["subsistence"] == 3.0
        assert branches["subsistence"] == ClearingBranch.NO_SUPPLY
        supply, demand, orders = collect_supply_and_demand(
            inventories, ESSENTIAL, prices, {"subsistence": 3.0}
        )
        assert execute_trades(orders, prices, supply, demand) == []

    def test_no_supply_keeps_a_previous_price_at_the_ceiling(self):
        """Characterization pin: a ceiling price persists into a null-supply tick.

        The no-supply branch returns the previous price whatever its value, so
        a price reached at 100 times the base price in one tick is carried
        unchanged into the next. Retained output is then valued at that price
        without an exchange (documented in the market module docstring and in
        whitepaper section 4.8).
        """
        base_price = 3.0
        ceiling = 100 * base_price
        inventories = _buyers(10, holdings=0.0, cash=100.0)
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": ceiling}, {"subsistence": base_price}
        )
        assert prices["subsistence"] == 300.0
        assert branches["subsistence"] == ClearingBranch.NO_SUPPLY

    def test_flat_essential_demand_equal_to_supply_is_free_good(self):
        """SC-003: gaps 0.5 and 0.25, supply 0.75, a zero-cash buyer with gap 0.5."""
        inventories = [
            _agent(1, 0.5, 100.0),
            _agent(2, 0.75, 100.0),
            _agent(3, 0.5, 0.0),
            _seller(0.75),
        ]
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": 1.0}
        )
        assert prices["subsistence"] == market.MIN_PRICE
        assert branches["subsistence"] == ClearingBranch.FREE_GOOD

    def test_ceiling_anchored_to_base_price_not_previous(self):
        """MKT-6 rule, moved: previous 150, base 1, deep shortage: ceiling 100, not 15000."""
        inventories = _buyers(10, holdings=0.0, cash=1e6) + [_seller(0.1)]
        prices, branches = self._clear(
            inventories, ESSENTIAL, {"subsistence": 150.0}, {"subsistence": 1.0}
        )
        assert prices["subsistence"] == pytest.approx(100.0, abs=1e-9)
        assert branches["subsistence"] == ClearingBranch.CEILING

    def _demand_at(self, inventories, goods, price, base_prices):
        _, demand, _ = collect_supply_and_demand(inventories, goods, {"luxury": price}, base_prices)
        return demand.get("luxury", 0.0)

    def test_non_essential_closed_form(self):
        """SC-002: 1,000 buyers with budgets 10..19, supply 50: price sum(b) / S."""
        inventories = [_agent(i, 0.0, 100.0 + (i % 10) * 10.0, "luxury") for i in range(1000)]
        inventories.append(_seller(50.0, good="luxury", reserve=0.0))
        base = {"luxury": 100.0}
        prices, _ = self._clear(inventories, LUXURY, {"luxury": 100.0}, base)
        expected = sum(10.0 + (i % 10) for i in range(1000)) / 50.0
        assert prices["luxury"] == pytest.approx(expected, rel=1e-6)
        assert abs(self._demand_at(inventories, LUXURY, prices["luxury"], base) - 50.0) <= 50e-6

    def test_non_essential_with_capped_buyers(self):
        """SC-002, second fixture: 100 buyers capped at 5 units at the root."""
        inventories = [_agent(i, 0.0, 100.0 + (i % 10) * 10.0, "luxury") for i in range(900)]
        inventories += [_agent(900 + i, 0.0, 10_000.0, "luxury") for i in range(100)]
        inventories.append(_seller(700.0, good="luxury", reserve=0.0))
        base = {"luxury": 100.0}
        prices, _ = self._clear(inventories, LUXURY, {"luxury": 100.0}, base)
        assert abs(self._demand_at(inventories, LUXURY, prices["luxury"], base) - 700.0) <= 700e-6

    def test_flat_non_essential_stretch_is_deterministic(self):
        """Two capped buyers (10 units up to p = 100) and supply 10: a flat stretch of roots."""
        inventories = [
            _agent(1, 0.0, 5_000.0, "luxury"),
            _agent(2, 0.0, 5_000.0, "luxury"),
            _agent(3, 0.0, 5.0, "luxury"),
            _seller(10.0, good="luxury", reserve=0.0),
        ]
        base = {"luxury": 100.0}
        first, _ = self._clear(inventories, LUXURY, {"luxury": 100.0}, base)
        second, _ = self._clear(inventories, LUXURY, {"luxury": 100.0}, base)
        assert first == second
        assert abs(self._demand_at(inventories, LUXURY, first["luxury"], base) - 10.0) <= 10e-6

    def test_discontinuous_demand_tolerance(self):
        """One agent crosses the 0.01-unit threshold at the root: gap bounded by the jump."""
        inventories = [
            _agent(1, 0.0, 5.0, "luxury"),
            _seller(0.005, good="luxury", reserve=0.0),
        ]
        base = {"luxury": 100.0}
        prices, _ = self._clear(inventories, LUXURY, {"luxury": 100.0}, base)
        residual = abs(self._demand_at(inventories, LUXURY, prices["luxury"], base) - 0.005)
        assert residual <= 0.01 + 1e-6 * 0.005

    def test_negative_elasticity_raises_through_clearing(self):
        goods = [{"code": "subsistence", "is_essential": True, "price_elasticity": -0.1}]
        inventories = _buyers(2, holdings=0.0, cash=10.0) + [_seller(1.0)]
        with pytest.raises(ValueError, match="subsistence"):
            self._clear(inventories, goods, {"subsistence": 1.0}, {"subsistence": 1.0})

    @pytest.mark.parametrize("base_price", [0.0, -1.0])
    def test_non_positive_base_price_raises_through_clearing(self, base_price):
        inventories = _buyers(2, holdings=0.0, cash=10.0) + [_seller(1.0)]
        with pytest.raises(ValueError, match="subsistence"):
            self._clear(inventories, ESSENTIAL, {"subsistence": 1.0}, {"subsistence": base_price})


class TestExecuteTrades:
    """MKT-2: realized trade volume must conserve quantity.

    Source: in any market-clearing model (Walras 1874; Shoven & Whalley
    1992), realized trade of a good equals min(aggregate supply, aggregate
    demand), rationed across the short side so that sum(buyer purchases) ==
    sum(seller sales) == the cleared quantity. Pre-fix, execute_trades
    matched every buyer against every seller without decrementing running
    totals, so aggregate matched volume scaled with N*M instead of being
    capped at min(supply, demand).
    """

    def test_execute_trades_conserves_quantity(self):
        agent_orders = [
            {"agent_id": "b1", "offers": {}, "wants": {"wheat": 10.0}},
            {"agent_id": "b2", "offers": {}, "wants": {"wheat": 20.0}},
            {"agent_id": "b3", "offers": {}, "wants": {"wheat": 5.0}},
            {"agent_id": "s1", "offers": {"wheat": 15.0}, "wants": {}},
            {"agent_id": "s2", "offers": {"wheat": 10.0}, "wants": {}},
        ]
        total_supply = {"wheat": 25.0}
        total_demand = {"wheat": 35.0}
        equilibrium_prices = {"wheat": 2.0}

        trades = execute_trades(agent_orders, equilibrium_prices, total_supply, total_demand)

        total_traded = sum(t["quantity"] for t in trades)
        assert abs(total_traded - min(25.0, 35.0)) < 0.01

        sold_per_seller: dict[str, float] = {}
        bought_per_buyer: dict[str, float] = {}
        for t in trades:
            seller_id, buyer_id, qty = t["seller_id"], t["buyer_id"], t["quantity"]
            sold_per_seller[seller_id] = sold_per_seller.get(seller_id, 0.0) + qty
            bought_per_buyer[buyer_id] = bought_per_buyer.get(buyer_id, 0.0) + qty

        # No seller sells more than it offered.
        assert sold_per_seller.get("s1", 0.0) <= 15.0 + 1e-6
        assert sold_per_seller.get("s2", 0.0) <= 10.0 + 1e-6
        # No buyer buys more than it wanted.
        assert bought_per_buyer.get("b1", 0.0) <= 10.0 + 1e-6
        assert bought_per_buyer.get("b2", 0.0) <= 20.0 + 1e-6
        assert bought_per_buyer.get("b3", 0.0) <= 5.0 + 1e-6

    def test_execute_trades_short_side_rationing(self):
        """Excess demand rations every buyer to demand_ratio of its want;
        excess supply rations every seller to supply_ratio of its offer.

        Two sellers (and two buyers) per good are required to expose the
        pre-fix N*M duplication: with only one seller, the buggy double
        loop degenerates to N*1 and accidentally matches the correct
        target, hiding the defect (verified while designing this test).
        With two counterparties per side, running-totals matching is the
        only way to hit the exact target volumes below.
        """
        agent_orders = [
            {"agent_id": "b1", "offers": {}, "wants": {"wheat": 10.0, "wine": 4.0}},
            {"agent_id": "b2", "offers": {}, "wants": {"wheat": 30.0, "wine": 4.0}},
            {"agent_id": "s1", "offers": {"wheat": 12.0, "wine": 6.0}, "wants": {}},
            {"agent_id": "s2", "offers": {"wheat": 8.0, "wine": 4.0}, "wants": {}},
        ]
        total_supply = {"wheat": 20.0, "wine": 10.0}
        total_demand = {"wheat": 40.0, "wine": 8.0}
        equilibrium_prices = {"wheat": 1.0, "wine": 1.0}

        trades = execute_trades(agent_orders, equilibrium_prices, total_supply, total_demand)

        bought: dict[tuple[str, str], float] = {}
        sold: dict[tuple[str, str], float] = {}
        for t in trades:
            bought[(t["buyer_id"], t["good_code"])] = (
                bought.get((t["buyer_id"], t["good_code"]), 0.0) + t["quantity"]
            )
            sold[(t["seller_id"], t["good_code"])] = (
                sold.get((t["seller_id"], t["good_code"]), 0.0) + t["quantity"]
            )

        # wheat: demand(40) > supply(20) -> traded=20, demand_ratio=0.5,
        # supply_ratio=1.0. Each buyer keeps exactly half its want; each
        # seller sells its whole offer (sum of offers == supply == traded).
        assert abs(bought.get(("b1", "wheat"), 0.0) - 5.0) < 0.01
        assert abs(bought.get(("b2", "wheat"), 0.0) - 15.0) < 0.01
        assert abs(sold.get(("s1", "wheat"), 0.0) - 12.0) < 0.01
        assert abs(sold.get(("s2", "wheat"), 0.0) - 8.0) < 0.01

        # wine: supply(10) > demand(8) -> traded=8, demand_ratio=1.0,
        # supply_ratio=0.8. Both buyers are fully served; each seller
        # sells exactly 80% of its offer.
        assert abs(bought.get(("b1", "wine"), 0.0) - 4.0) < 0.01
        assert abs(bought.get(("b2", "wine"), 0.0) - 4.0) < 0.01
        assert abs(sold.get(("s1", "wine"), 0.0) - 4.8) < 0.01
        assert abs(sold.get(("s2", "wine"), 0.0) - 3.2) < 0.01


class TestCollectSupplyAndDemandDiscretionary:
    """MKT-5: discretionary (non-essential) demand must be budget-constrained.

    Source: price elasticity of demand is the dimensionless response
    dQ/dP * P/Q (e.g. constant-elasticity demand Q = A*P^(-e)); it is not
    a divisor on quantity. Pre-fix, discretionary demand was computed
    independently per non-essential good on the agent's FULL cash, so total
    spend across K non-essential goods could reach ~0.1*K*cash, exceeding
    cash with no cross-good budget constraint.
    """

    def test_discretionary_demand_respects_budget(self):
        good_categories = [
            {"code": "wine", "is_essential": False, "price_elasticity": 0.5},
            {"code": "jewelry", "is_essential": False, "price_elasticity": 2.0},
            {"code": "art", "is_essential": False, "price_elasticity": 5.0},
        ]
        agent_inventories = [
            {
                "agent_id": 1,
                "holdings": {},
                "cash_amount": 1000.0,
                "is_hoarding": False,
            }
        ]
        market_prices = {"wine": 10.0, "jewelry": 50.0, "art": 200.0}

        _, _, agent_orders = collect_supply_and_demand(
            agent_inventories, good_categories, market_prices
        )

        wants = agent_orders[0]["wants"]
        total_spend = sum(qty * market_prices[code] for code, qty in wants.items())
        budget = 1000.0 * market._DISCRETIONARY_SPEND_FRACTION
        assert total_spend <= budget + 1e-6


class TestEssentialDemand:
    """Essential demand d_i(p) = min(g_i * min(1, (p/p_base)^(-eps)), c_i/p).

    Spec FR-007 and decision D-07-E-5. eps = 0.3 is a tunable heuristic
    (the attribution to Houthakker and Taylor 1970 is not verified).
    """

    GOODS = [{"code": "subsistence", "is_essential": True, "price_elasticity": 0.3}]

    def _want(self, *, holdings, cash, price, goods=None, **kwargs):
        inventories = [
            {
                "agent_id": 1,
                "holdings": {"subsistence": holdings},
                "cash_amount": cash,
                "is_hoarding": False,
            }
        ]
        _, total_demand, orders = collect_supply_and_demand(
            inventories, goods or self.GOODS, {"subsistence": price}, **kwargs
        )
        assert total_demand.get("subsistence", 0.0) == orders[0]["wants"].get("subsistence", 0.0)
        return orders[0]["wants"].get("subsistence", 0.0)

    def test_essential_want_is_price_elastic_above_base(self):
        want = self._want(holdings=0.5, cash=100.0, price=2.0, base_prices={"subsistence": 1.0})
        assert want == pytest.approx(0.5 * 2.0**-0.3, abs=1e-12)

    def test_essential_want_is_cash_bounded(self):
        want = self._want(holdings=0.5, cash=0.1, price=1.0, base_prices={"subsistence": 1.0})
        assert want == pytest.approx(0.1, abs=1e-12)

    def test_essential_want_is_flat_below_base(self):
        """Guard of the flat part: below p_base the want is the whole gap."""
        want = self._want(holdings=0.5, cash=100.0, price=0.5, base_prices={"subsistence": 1.0})
        assert want == pytest.approx(0.5, abs=1e-12)

    def test_negative_elasticity_of_an_essential_good_raises(self):
        goods = [{"code": "subsistence", "is_essential": True, "price_elasticity": -0.1}]
        with pytest.raises(ValueError, match="subsistence"):
            self._want(
                holdings=0.5,
                cash=100.0,
                price=2.0,
                goods=goods,
                base_prices={"subsistence": 1.0},
            )

    @pytest.mark.parametrize("base_price", [0.0, -1.0])
    def test_non_positive_base_price_of_an_essential_good_raises(self, base_price):
        with pytest.raises(ValueError, match="subsistence"):
            self._want(
                holdings=0.5,
                cash=100.0,
                price=2.0,
                base_prices={"subsistence": base_price},
            )

    def test_anchor_falls_back_to_start_of_tick_price(self):
        """Guard of the MKT-6 fallback: no base_prices, anchor = price, term 1."""
        want = self._want(holdings=0.5, cash=100.0, price=4.0)
        assert want == pytest.approx(0.5, abs=1e-12)


class TestSettlementDeterminismUnits:
    """Round 3 re-audit findings R3-MON-NEW-1 / R3-MKT-8 / R3-2
    (run wf_af84ed13-dc3): the goods loop of execute_trades iterated a
    set of str keys (hash-seed nondeterministic order), and an agent
    could be matched against itself for a good it both offered and
    wanted, inflating measured transaction volume (wash trade)."""

    def test_execute_trades_iterates_goods_in_sorted_order(self):
        goods = ["gamma", "alpha", "delta", "beta", "zeta", "epsilon"]
        agent_orders = [
            {
                "agent_id": 1,
                "offers": {},
                "wants": dict.fromkeys(goods, 1.0),
            },
            {
                "agent_id": 2,
                "offers": dict.fromkeys(goods, 1.0),
                "wants": {},
            },
        ]
        prices = dict.fromkeys(goods, 1.0)
        supply = dict.fromkeys(goods, 1.0)
        demand = dict.fromkeys(goods, 1.0)

        trades = execute_trades(agent_orders, prices, supply, demand)

        trade_goods = [t["good_code"] for t in trades]
        assert trade_goods == sorted(trade_goods)

    def test_agent_does_not_demand_good_it_offers(self):
        # R3-2: an agent offering its luxury holdings must not also
        # project discretionary demand for the same good -- the
        # two-pointer sweep could then match the agent against itself,
        # a wash trade that nets to zero on inventory but inflates
        # transaction volume and hence measured velocity.
        good_categories = [
            {"code": "luxury", "is_essential": False, "price_elasticity": 2.0},
        ]
        agent_inventories = [
            {
                "agent_id": 1,
                "holdings": {"luxury": 5.0},
                "cash_amount": 100.0,
                "is_hoarding": False,
            }
        ]
        market_prices = {"luxury": 10.0}

        _, _, agent_orders = collect_supply_and_demand(
            agent_inventories, good_categories, market_prices
        )

        assert "luxury" in agent_orders[0]["offers"]
        assert "luxury" not in agent_orders[0]["wants"]
