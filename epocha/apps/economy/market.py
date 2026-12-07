"""Per-good market clearing of one zone.

Each zone has a local market. Every good is cleared on its own: the price
of a good is the root of D(p) = S, with D the aggregate demand re-evaluated
at each candidate price and S the aggregate offer (Walras 1874). The
discretionary demand of a non-essential good is zero below a threshold
(``_MIN_DISCRETIONARY_QUANTITY``, 0.01 per agent), so D can be discontinuous
and a root may not exist; the price then stops at the jump, with |D - S| at
most that threshold per agent.
``scipy.optimize.brentq`` documents a continuous f as its requirement.

Why separable partial equilibria. Cash sits outside the goods markets: each
agent brings to the market a nominal budget fixed before clearing, and no
demand depends on the price of another good. The system is a set of
partial equilibria, one per good, each with an excess demand that does not
increase in its own price. It is not a Walrasian general equilibrium and
Walras' law does not hold (the value of the offers does not finance the
demands of the same tick); nothing here claims that it does.

Why the root is computed directly. In the adjustment rule of Walras (1874)
the price rises when the demand valued at the announced price exceeds the
offer and falls otherwise, so the excess demand z(p) = D(p) - S is a
function of the price and is re-evaluated at every step. For one good with
z non-increasing and a root p* (z > 0 below p*, z < 0 above), p* is the only
rest point of every process that follows the sign rule. The continuous
process dp/dt = k z(p), k > 0, converges: L(p) = (p - p*)^2 has
dL/dt = 2 k (p - p*) z(p) < 0 for every p != p*. The discrete process
p <- p + k z(p) converges only with a small enough step (near p* the
condition is k < 2 / |z'(p*)|), which is why the old loop needed a step
cap. The root is therefore found directly (``_clear_good``), without an
adjustment rate or the risk of oscillating; the root finder is bounded
(Brent's method, at most ``_CLEARING_MAXITER`` iterations). Where the
demand has a flat stretch at the level S every price of the stretch is a
root. For the essential good the lowest is taken (``MIN_PRICE``); for any
other good the price is a deterministic point of the stretch, chosen by
Brent's method.

Why Scarf (1960) does not apply. His examples of global instability are
general-equilibrium exchange economies with complementary goods, where the
demand of each good depends on the prices of the others. Those cross
effects do not exist here by construction of the demand, so that instability
cannot arise. The reference becomes relevant again only if a work item
introduces cross-price effects (for example a full demand system such as
Deaton and Muellbauer 1980).

The free good. When the offer exceeds the demand at every admitted price
the rule lowers the price while there is a price to lower: the good clears
at ``MIN_PRICE``, a declared numerical floor and not a model value. The
essential good has an internal price only in shortage.

Demand. The essential demand is a constant-elasticity curve above the base
price, capped by the physical gap and by the cash of the agent
(``_essential_quantity``); the elasticity is a tunable heuristic, the
attribution of its value to Houthakker and Taylor (1970) is not verified.
The discretionary demand is a bounded share of cash. The offer is perfectly
inelastic and has no reserve price: whoever offers sells at any price.

When the ceiling binds. ``MAX_PRICE_RATIO`` times the base price is a
numerical guard, not a model parameter. For the essential good, without
cash constraints, the shortage branch applies only if G * 100^(-eps) >= S
(G the sum of the gaps, eps the elasticity); for a non-essential good,
without buyers at the cap of 5 units, when the closed-form price
sum(b_i) / S reaches 100 times the base price. With no supply the ceiling
does not enter: the price stays unchanged.

Value of production. The output value V of the zone is valued at the
clearing prices, the ceiling included. Where the supply is null the
retained production is valued at the unchanged price of the previous tick.
A price reached at the ceiling in one tick therefore persists into a later
tick with null supply, and the output retained then is valued at the
ceiling without an exchange; the bound Q * 100 * p_base per tick still holds
(decision D-10, D-07-E-7 of the spec of the newborn price defects).

Root finder: Brent (1973), ``scipy.optimize.brentq``.
"""

from __future__ import annotations

import math
from enum import StrEnum

from scipy.optimize import brentq

# Offers below this quantity are no market (branch NO_SUPPLY) and a price is
# never divided by less than this.
EPSILON = 0.001
# Ceiling of the clearing price relative to the base price of the good: a
# numerical guard, not a model parameter. A 100x price represents
# hyperinflation and should trigger crisis events rather than further price
# escalation. It binds only in a deep shortage (see the module docstring).
# Tunable design parameter.
MAX_PRICE_RATIO = 100.0
# Minimum absolute price: the clearing price of a free good (offer above the
# demand at every price). A numerical floor, not a model value. Tunable
# design parameter.
MIN_PRICE = 0.01
# Discretionary quantity threshold: at or below it the want is dropped to
# zero (the test is a strict `>`, so exactly this value is dropped too). It
# makes aggregate demand discontinuous, see the module docstring, and bounds
# the clearing error at this quantity per agent. A numerical cutoff with no
# empirical source: a tunable tolerance, kept at its pre-existing value.
_MIN_DISCRETIONARY_QUANTITY = 0.01
# Subsistence need per agent per essential good per tick.
# Extracted on 2026-04-18 as part of the Demography Plan 1 integration
# contract (see docs/superpowers/specs/2026-04-18-demography-design-it.md).
# Shared with demography/context.py:compute_subsistence_threshold.
SUBSISTENCE_NEED_PER_AGENT: float = 1.0
# Maximum discretionary demand per agent per good per tick.
# Without a cap, low prices combined with high cash produce absurd
# demand quantities (e.g. cash=5000, price=0.02 => 25000 units).
# 5 units is a reasonable upper bound for a non-essential good in
# one tick. Tunable design parameter.
_MAX_DISCRETIONARY_DEMAND = 5.0
# Fraction of cash an agent allocates to discretionary (non-essential)
# spending per tick, BEFORE splitting across individual goods. Bounds
# total discretionary spend at cash * _DISCRETIONARY_SPEND_FRACTION
# regardless of how many non-essential goods exist in the template
# (MKT-5 fix: pre-fix this fraction was applied independently to EACH
# non-essential good against the agent's FULL cash, so total spend
# across K goods could reach ~0.1*K*cash, exceeding cash). Tunable
# design parameter; no theoretical derivation for the specific value.
_DISCRETIONARY_SPEND_FRACTION = 0.1
# Floor applied to price_elasticity when it is used as a budget-share
# weight (see _discretionary_budget_shares), preventing a
# near-zero-elasticity good from claiming an unboundedly large share.
# Tunable design parameter.
_MIN_PRICE_ELASTICITY = 0.1


def _discretionary_budget_shares(non_essential_cats: list[dict]) -> dict[str, float]:
    """Split the per-agent discretionary budget across non-essential goods.

    Shares are weighted by inverse price elasticity: share_i =
    (1/e_i) / sum_j(1/e_j), so shares sum to exactly 1 and a good with
    lower elasticity (more necessity-like, per the demand heterogeneity
    documented in Houthakker & Taylor 1970; attribution not verified, the
    elasticity values are tunable heuristics) claims a proportionally
    larger, more stable slice of the budget.

    This is a documented heuristic, NOT a solved Marshallian demand
    system. price_elasticity is the dimensionless own-price response
    dQ/dP * P/Q (e.g. constant-elasticity demand Q = A*P^(-e)); using
    it here as an inverse-weight on budget SHARES (rather than as a
    divisor on quantity, MKT-5's original defect) keeps it dimensionally
    sane without requiring a full numerical solve of a constant-elasticity
    demand system under a joint budget constraint. A full treatment would
    jointly estimate cross-price and income elasticities via e.g. an
    Almost Ideal Demand System (Deaton & Muellbauer 1980); what is lost
    here is that heterogeneity in demand response is approximated by a
    single static weight instead of a solved equilibrium allocation.

    Shares summing to 1 is what guarantees total discretionary spend is
    bounded at cash * _DISCRETIONARY_SPEND_FRACTION regardless of how
    many non-essential goods the template defines.
    """
    if not non_essential_cats:
        return {}
    inverse_elasticities = {
        cat["code"]: 1.0 / max(cat.get("price_elasticity", 1.0), _MIN_PRICE_ELASTICITY)
        for cat in non_essential_cats
    }
    total_inverse_elasticity = sum(inverse_elasticities.values())
    return {
        code: inv_elasticity / total_inverse_elasticity
        for code, inv_elasticity in inverse_elasticities.items()
    }


def _resolve_anchors(
    codes: list[str],
    current_prices: dict[str, float],
    base_prices: dict[str, float] | None,
) -> dict[str, float]:
    """Reference price per good: template base price, else start-of-tick price, else 1.0.

    The MKT-6 rule (prefer the template's calibrated reference over this
    tick's starting price, so the reference does not drift across ticks),
    kept in one place for every caller that needs an anchor. A non-positive
    anchor is refused by good code (``ValueError``), as a negative elasticity is.
    """
    base_prices = base_prices or {}
    anchors = {code: base_prices.get(code, current_prices.get(code, 1.0)) for code in codes}
    for code, anchor in anchors.items():
        if anchor <= 0:
            raise ValueError(
                f"Good {code!r} has a non-positive base price ({anchor}): the "
                "demand response (p / p_base) and the clearing bracket "
                "(log of the ceiling) are undefined."
            )
    return anchors


def _agent_offers(inv: dict, essential_codes: set[str]) -> dict[str, float]:
    """Price-independent supply of one agent.

    A hoarding agent offers nothing. Otherwise it offers every holding
    above the subsistence reserve (essential goods) or the whole holding
    (non-essential goods).
    """
    if inv.get("is_hoarding", False):
        return {}
    offers: dict[str, float] = {}
    for good_code, qty in inv["holdings"].items():
        reserve = SUBSISTENCE_NEED_PER_AGENT if good_code in essential_codes else 0.0
        surplus = max(0.0, qty - reserve)
        if surplus > 0:
            offers[good_code] = surplus
    return offers


def _essential_quantity(category: dict, inv: dict, price: float, anchor: float) -> float:
    """Desired quantity of an essential good at ``price``.

    d_i(p) = min(g_i * min(1, (p / p_base)^(-eps)), c_i / p)  (spec FR-007,
    decision D-07-E-5), with g_i the gap under SUBSISTENCE_NEED_PER_AGENT,
    c_i the cash, p_base the anchor and eps the good's price_elasticity.
    Constant-elasticity demand above p_base, never above the physical gap
    (no stockpiling demand in the model) and never above what the agent
    can pay. eps is a tunable heuristic: the attribution of 0.3 to
    Houthakker and Taylor (1970) is not verified. _MIN_PRICE_ELASTICITY is
    not applied here (it floors the budget-share weights only).
    """
    elasticity = category.get("price_elasticity", 1.0)
    if elasticity < 0:
        raise ValueError(
            f"Essential good {category['code']!r} has a negative price_elasticity "
            f"({elasticity}): demand would grow with price and the clearing root "
            "would not be unique."
        )
    gap = max(0.0, SUBSISTENCE_NEED_PER_AGENT - inv["holdings"].get(category["code"], 0.0))
    price = max(price, EPSILON)
    price_response = 1.0 if price <= anchor else (price / anchor) ** -elasticity
    return min(gap * price_response, inv.get("cash_amount", 0.0) / price)


def _discretionary_quantity(
    code: str, inv: dict, offers: dict[str, float], price: float, budget_share: float
) -> float:
    """Desired quantity of a non-essential good: a bounded share of cash."""
    # R3-2 fix (Round 3 re-audit, run wf_af84ed13-dc3): an agent must not
    # project discretionary demand for a good it is itself offering this
    # tick -- the matching sweep could pair the agent with itself, a wash
    # trade that nets to zero on its inventory but inflates the measured
    # transaction volume and hence velocity. An agent wanting to keep such
    # goods simply hoards them. Documented trade-off (Round 4 re-audit):
    # the skip also removes this agent's contribution to the good's NET
    # excess demand, and the skipped per-good budget share is dropped for
    # the tick rather than reallocated -- both accepted, as the pre-fix
    # signal was inflated by demand that could only settle against itself.
    if code in offers:
        return 0.0
    # The per-good spend is capped at _MAX_DISCRETIONARY_DEMAND * price,
    # which can only reduce spend below the allocated share, never exceed
    # it, so total spend across all non-essential goods never exceeds
    # cash * _DISCRETIONARY_SPEND_FRACTION (MKT-5 fix).
    budget = inv.get("cash_amount", 0.0) * _DISCRETIONARY_SPEND_FRACTION * budget_share
    quantity = min(_MAX_DISCRETIONARY_DEMAND, budget / max(price, EPSILON))
    return quantity if quantity > _MIN_DISCRETIONARY_QUANTITY else 0.0


def _desired_quantity(
    category: dict,
    inv: dict,
    offers: dict[str, float],
    price: float,
    anchor: float,
    budget_share: float,
) -> float:
    """Quantity one agent wants of one good at ``price`` (single sizing rule)."""
    if category["is_essential"]:
        return _essential_quantity(category, inv, price, anchor)
    return _discretionary_quantity(category["code"], inv, offers, price, budget_share)


def collect_supply_and_demand(
    agent_inventories: list[dict],
    good_categories: list[dict],
    market_prices: dict[str, float],
    base_prices: dict[str, float] | None = None,
) -> tuple[dict[str, float], dict[str, float], dict[str, list]]:
    """Collect supply and demand from all agents in a zone.

    Supply: agents offer holdings above subsistence reserve
    (``_agent_offers``). Demand: one rule per agent and good
    (``_desired_quantity``). Essential goods follow the price-elastic,
    cash-bounded demand of decision D-07-E-5; non-essential goods get a
    budget-constrained demand -- each agent allocates cash *
    _DISCRETIONARY_SPEND_FRACTION across all non-essential goods (split by
    _discretionary_budget_shares), so total discretionary spend never
    exceeds that budget regardless of how many non-essential goods exist
    (MKT-5 fix).

    Orders are sized at ``market_prices``, which callers set to the prices
    the trades settle at. The engine's affordability guard (MKT-7) stays
    as a defence for the cross-good overspend: an agent's essential and
    discretionary wants are each bounded by its cash, not their sum.

    Args:
        agent_inventories: list of dicts with keys: agent_id, holdings,
            cash_amount, is_hoarding (bool).
        good_categories: list of dicts with keys: code, is_essential,
            price_elasticity.
        market_prices: prices the orders are sized at.
        base_prices: reference price per good for the essential demand
            curve; falls back to ``market_prices`` (MKT-6 rule).

    Returns:
        (total_supply, total_demand, agent_orders) where agent_orders
        is a list of {agent_id, offers: {good: qty}, wants: {good: qty}}.
    """
    essential_codes = {g["code"] for g in good_categories if g["is_essential"]}
    shares = _discretionary_budget_shares([g for g in good_categories if not g["is_essential"]])
    anchors = _resolve_anchors([g["code"] for g in good_categories], market_prices, base_prices)

    total_supply: dict[str, float] = {}
    total_demand: dict[str, float] = {}
    agent_orders: list[dict] = []
    for inv in agent_inventories:
        offers = _agent_offers(inv, essential_codes)
        wants: dict[str, float] = {}
        for cat in good_categories:
            code = cat["code"]
            quantity = _desired_quantity(
                cat, inv, offers, market_prices.get(code, 1.0), anchors[code], shares.get(code, 0.0)
            )
            if quantity > 0:
                wants[code] = quantity
        for code, quantity in offers.items():
            total_supply[code] = total_supply.get(code, 0.0) + quantity
        for code, quantity in wants.items():
            total_demand[code] = total_demand.get(code, 0.0) + quantity
        agent_orders.append({"agent_id": inv["agent_id"], "offers": offers, "wants": wants})

    return total_supply, total_demand, agent_orders


# Numerical guards of the clearing root finder, not model parameters (spec
# D-09). The root is searched on x = ln p; xtol is the absolute tolerance on
# x, i.e. a relative error of about 1e-9 on the price. maxiter = 96 bounds
# the evaluations of the aggregate demand per good at 2 (the branch checks)
# + (maxiter + 2) (brentq evaluates both ends again) = 100.
_CLEARING_XTOL_LN_PRICE = 1e-9
_CLEARING_MAXITER = 96


class ClearingBranch(StrEnum):
    """Which rule decided the clearing price of one good (spec FR-009)."""

    NO_SUPPLY = "no_supply"
    FREE_GOOD = "free_good"
    CEILING = "ceiling"
    INTERIOR_ROOT = "interior_root"


def _aggregate_demand(
    category: dict,
    agents: list[tuple[dict, dict[str, float]]],
    price: float,
    anchor: float,
    budget_share: float,
) -> float:
    """Total quantity wanted of one good at ``price``: D(p), the only place it is evaluated.

    ``agents`` pairs each inventory with its price-independent offers (the
    discretionary rule needs them), so the sum uses the same single sizing
    rule as ``collect_supply_and_demand`` (``_desired_quantity``).
    """
    return sum(
        _desired_quantity(category, inv, offers, price, anchor, budget_share)
        for inv, offers in agents
    )


def _clear_good(
    category: dict,
    supply: float,
    agents: list[tuple[dict, dict[str, float]]],
    previous_price: float,
    anchor: float,
    budget_share: float,
) -> tuple[float, ClearingBranch]:
    """Price at which the demand of one good meets its supply, and the rule that decided it.

    Walras (1874): a market clears at the price where excess demand
    f(p) = D(p) - S is zero. The offer S does not depend on the price
    (anelastic supply), and D is non-increasing in p for the essential good
    (D-07-E-5) and for the discretionary one, so for a single good the root
    on a bounded price interval is found directly, in x = ln p, with
    Brent's method (Brent 1973, ``scipy.optimize.brentq``) instead of an
    iteration whose step size and stopping rule are tuning parameters.
    Branches, in order:

    (a) S < EPSILON: no market, the price is unchanged and D is not evaluated;
    (b) f(ln MIN_PRICE) <= 0: demand does not exceed supply even at the
        floor (a free good): MIN_PRICE, the lowest clearing price;
    (c) f(ln ceiling) >= 0: shortage even at the ceiling: the ceiling,
        MAX_PRICE_RATIO times the anchor, a numerical guard and not a model
        parameter (rationing then shares the supply);
    (d) otherwise the interior root.

    The checks (b) and (c) evaluate the very f that ``brentq`` evaluates at
    the interval ends, so the signs ``brentq`` sees are the ones already
    excluded. ``brentq`` raises ``ValueError`` or ``RuntimeError`` on its own
    and they are not caught: a failure to bracket is a defect, not an outcome.
    """
    if supply < EPSILON:
        return previous_price, ClearingBranch.NO_SUPPLY

    def excess_demand(log_price: float) -> float:
        price = math.exp(log_price)
        return _aggregate_demand(category, agents, price, anchor, budget_share) - supply

    ceiling = anchor * MAX_PRICE_RATIO
    log_floor, log_ceiling = math.log(MIN_PRICE), math.log(ceiling)
    if excess_demand(log_floor) <= 0:
        return MIN_PRICE, ClearingBranch.FREE_GOOD
    if excess_demand(log_ceiling) >= 0:
        return ceiling, ClearingBranch.CEILING
    log_root = brentq(
        excess_demand,
        log_floor,
        log_ceiling,
        xtol=_CLEARING_XTOL_LN_PRICE,
        maxiter=_CLEARING_MAXITER,
    )
    return math.exp(log_root), ClearingBranch.INTERIOR_ROOT


def clearing_prices(
    agent_inventories: list[dict],
    good_categories: list[dict],
    current_prices: dict[str, float],
    base_prices: dict[str, float] | None = None,
) -> tuple[dict[str, float], dict[str, ClearingBranch]]:
    """Clearing price and deciding branch of every good of one zone (spec FR-008, FR-009).

    Each good is a separable partial equilibrium: the offers are collected
    once per agent, the supply of a good is their sum, and the good is
    cleared by ``_clear_good`` against the demand re-evaluated at each
    candidate price. Goods are cleared in sorted code order. The anchor of
    a good is its template base price, else its start-of-tick price
    (``_resolve_anchors``, MKT-6 rule).

    Args:
        agent_inventories: dicts with agent_id, holdings, cash_amount,
            is_hoarding (as ``collect_supply_and_demand``).
        good_categories: dicts with code, is_essential, price_elasticity.
        current_prices: start-of-tick price per good; the unchanged price of
            a good without supply.
        base_prices: template reference price per good.

    Returns:
        (prices, branches), both keyed by the goods of ``current_prices``.
    """
    essential_codes = {g["code"] for g in good_categories if g["is_essential"]}
    categories = {g["code"]: g for g in good_categories}
    shares = _discretionary_budget_shares([g for g in good_categories if not g["is_essential"]])
    codes = sorted(current_prices)
    anchors = _resolve_anchors(codes, current_prices, base_prices)
    agents = [(inv, _agent_offers(inv, essential_codes)) for inv in agent_inventories]

    prices: dict[str, float] = {}
    branches: dict[str, ClearingBranch] = {}
    for code in codes:
        supply = sum(offers.get(code, 0.0) for _, offers in agents)
        prices[code], branches[code] = _clear_good(
            categories[code],
            supply,
            agents,
            current_prices[code],
            anchors[code],
            shares.get(code, 0.0),
        )
    return prices, branches


def execute_trades(
    agent_orders: list[dict],
    equilibrium_prices: dict[str, float],
    total_supply: dict[str, float],
    total_demand: dict[str, float],
) -> list[dict]:
    """Execute trades at equilibrium prices, conserving traded quantity.

    Realized volume for a good is capped at min(total_supply,
    total_demand) and rationed on the short side: when demand exceeds
    supply, every buyer keeps demand_ratio = traded/demand of its want;
    when supply exceeds demand, every seller gives up supply_ratio =
    traded/supply of its offer (Walras 1874; Shoven & Whalley 1992
    ch. 4). These per-agent rationed volumes are the TARGETS matched
    below -- both sides' targets sum to exactly `traded`.

    Matching uses running totals: a two-pointer sweep decrements each
    buyer's remaining target and the CURRENT seller's remaining target
    as matches are made, advancing to the next seller only once it is
    exhausted (and to the next buyer only once its own target is met).
    This guarantees sum(trade quantities) == traded, and that no
    agent's cumulative matched volume exceeds its own rationed target
    (hence never exceeds its original want/offer, since both ratios are
    <= 1). Pre-fix, the matching re-matched EVERY buyer against EVERY
    seller without decrementing running totals, so aggregate matched
    volume scaled with N*M instead of being capped at `traded` (MKT-2).

    Returns list of trade records with keys: buyer_id, seller_id,
    good_code, quantity, price, total.
    """
    trades: list[dict] = []

    # R3-MKT-8 fix (Round 3 re-audit, run wf_af84ed13-dc3): iterate
    # goods in SORTED order. A plain set of str keys iterates in a
    # PYTHONHASHSEED-dependent order, and the engine's settlement
    # (affordability guard) is order-sensitive, so identically-seeded
    # runs could diverge. Sorting pins a deterministic trade order.
    for good_code in sorted(set(total_supply) | set(total_demand)):
        supply = total_supply.get(good_code, 0.0)
        demand = total_demand.get(good_code, 0.0)
        price = equilibrium_prices.get(good_code, 1.0)

        if supply <= 0 or demand <= 0:
            continue

        # Traded quantity is the minimum of supply and demand
        traded = min(supply, demand)

        # Rationing: if demand > supply, buyers get proportional shares
        demand_ratio = traded / demand if demand > 0 else 0.0
        supply_ratio = traded / supply if supply > 0 else 0.0

        # Rationed per-agent targets. remaining_sell entries are mutable
        # [seller_id, qty] pairs decremented by the sweep below; buyers
        # only need a read-only target since each buyer is visited once.
        buyer_targets = [
            (o["agent_id"], o["wants"].get(good_code, 0.0) * demand_ratio)
            for o in agent_orders
            if o["wants"].get(good_code, 0.0) > 0
        ]
        remaining_sell = [
            [o["agent_id"], o["offers"].get(good_code, 0.0) * supply_ratio]
            for o in agent_orders
            if o["offers"].get(good_code, 0.0) > 0
        ]

        # Two-pointer running-totals sweep: since sum(buyer_targets) ==
        # sum(seller targets) == traded, this consumes both sides exactly.
        seller_idx = 0
        for buyer_id, buy_target in buyer_targets:
            buy_left = buy_target
            while buy_left > EPSILON and seller_idx < len(remaining_sell):
                seller_entry = remaining_sell[seller_idx]
                seller_id, sell_left = seller_entry
                if sell_left <= EPSILON:
                    seller_idx += 1
                    continue
                share = min(buy_left, sell_left)
                trades.append(
                    {
                        "buyer_id": buyer_id,
                        "seller_id": seller_id,
                        "good_code": good_code,
                        "quantity": share,
                        "price": price,
                        "total": share * price,
                    }
                )
                buy_left -= share
                seller_entry[1] -= share
                if seller_entry[1] <= EPSILON:
                    seller_idx += 1

    return trades
