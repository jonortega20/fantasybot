"""EXECUTION layer: turns decisions into real actions.

Autonomy authorized by the user:
  - Lineup: applies the best lineup (reversible, no spending).
  - Bid/cancel in market: places bids on profitable flips and pulls those that no
    longer apply (reversible until market close), within hard spending limits.
  - Direct offers: OFF unless asked for (``agent --execute --offers``), because they
    reach other managers of the league; then only for safe candidates that fill
    actual squad gaps.
  - Buyouts: NOT automatic (irreversible spending) → left as an alert/task.

Everything runs through `dry_run`: if True, it only returns the PLAN without
touching anything.
"""

from . import config, events, state
from .api import FantasyError
from .strategy import flip
from .strategy.lineup import payload_ids

# Position name (as used in `best["missing"]`) → Spanish abbreviation for the copy.
_POS_ABBREV = {"goalkeeper": "POR", "defender": "DEF", "midfield": "MED", "striker": "DEL"}


def _norm_id(x):
    """Compare ids across int/str/None uniformly (the captain is a string in the payload,
    but the current lineup may hand it back as an int, or None when unset)."""
    return None if x is None else str(x)


def describe_missing(missing):
    """Format a `best["missing"]` dict ({"midfield": 1, ...}) as Spanish slot text.

    e.g. {"midfield": 1} -> "1 MED"; {"defender": 2, "midfield": 1} -> "2 DEF, 1 MED".
    Ordered POR/DEF/MED/DEL so the phrasing is stable regardless of dict order.
    """
    order = ["goalkeeper", "defender", "midfield", "striker"]
    parts = [f"{missing[pos]} {_POS_ABBREV[pos]}" for pos in order if missing.get(pos)]
    return ", ".join(parts)


def apply_lineup(client, team_id, best, current_ids, dry_run=True,
                 current_coach=None, current_captain=None):
    """Applies the optimal lineup if it differs from the current one.

    Fielding the best available XI beats leaving a worse one, so a partial (incomplete)
    lineup is still applied — but when `best["incomplete"]`, the emitted event flags it as
    a problem (which line is short) instead of reporting a clean "lineup applied", so the
    user is told to sign a player for the empty slot.

    PREMIUM: the payload may also carry a `coach`/`captain` (see lineup.optimize). A captain
    (or coach) change with the SAME XI must still count as "changed", or we would never PUT
    the new captain. So the comparison also checks coach/captain against the current lineup's
    (`current_coach`/`current_captain`, from agent._current_lineup) — but ONLY when the payload
    actually carries that field (non-premium payloads have neither, so this is a no-op there
    and behaviour stays byte-identical).
    """
    new_ids = payload_ids(best)
    incomplete = bool(best.get("incomplete"))
    missing = best.get("missing") or {}
    payload = best["payload"]
    # Premium extras only participate when present in the payload (gated on premium upstream).
    coach_same = ("coach" not in payload) or (
        _norm_id(payload.get("coach")) == _norm_id(current_coach))
    captain_same = ("captain" not in payload) or (
        _norm_id(payload.get("captain")) == _norm_id(current_captain))
    if new_ids == current_ids and coach_same and captain_same:
        return {"action": "lineup", "changed": False,
                "incomplete": incomplete, "missing": missing}
    has_extras = any(k in payload for k in ("coach", "captain", "bench"))
    premium_stripped = False
    if not dry_run:
        # PREMIUM extras (coach/captain/bench) use a to-be-live-confirmed PUT format. If the
        # API rejects it, a working XI still beats a rejected PUT — retry WITHOUT the extras.
        # A non-premium payload (no extras) has nothing to strip, so its failure re-raises as
        # before (a real error we must not swallow).
        try:
            client.update_lineup(team_id, payload)
        except Exception:
            base = {k: v for k, v in payload.items()
                    if k not in ("coach", "captain", "bench")}
            if base != payload:
                client.update_lineup(team_id, base)   # premium extras dropped, XI still set
                premium_stripped = True               # ...so we must NOT claim we set them
            else:
                raise
        d, m, f = best["formation"]
        if incomplete:
            desc = describe_missing(missing)
            title = f"⚠️ Alineación INCOMPLETA {d}-{m}-{f}: falta(n) {desc} sin cubrir"
        else:
            title = f"Lineup {d}-{m}-{f} applied"
        events.emit("lineup", title, detail={"score": best.get("total")})
    # premium_applied tells the caller whether the coach/captain ACTUALLY made it to LaLiga,
    # so it never reports a captain/coach it silently had to drop (honest paid-user panels).
    return {"action": "lineup", "changed": True, "applied": not dry_run,
            "formation": best["formation"], "incomplete": incomplete, "missing": missing,
            "premium_applied": has_extras and not premium_stripped}


def _system_flips(client, league_id):
    """Profitable SYSTEM flips (a single pass over market + trends)."""
    return [o for o in flip.opportunities(client, league_id)
            if o["via"] == "SISTEMA" and o["margin_pct"] > 0]


def plan_bids(client, league_id, team, ops=None, committed=0,
              reserve=0, max_operation=None):
    """What to bid on: profitable SYSTEM flips that fit the balance, by margin.

    SYSTEM only (auction). Buyouts are outside the scope of autonomy.
    """
    money = team["teamMoney"]
    if ops is None:
        ops = _system_flips(client, league_id)
    # The live market is the truth about what already has money on it, not the local
    # file. The file only remembers THIS bot's bids: anything placed from the app or
    # by hand is invisible to it, and the bot re-proposes players that already carry
    # a bid. Reading `bid`/`offer` off each listing catches them all.
    already = set(state.load_bids())
    try:
        for el in client.market(league_id):
            if el.get("bid") or el.get("offer"):
                already.add(str(el.get("id")))
    except Exception:
        pass          # without the market, the local file is still better than nothing
    plan = []
    for o in ops:
        if str(o["market_id"]) in already:
            continue  # money is already on that player
        if max_operation is not None and o["buy_price"] > max_operation:
            continue  # a single speculative flip must respect the hard cap
        if committed + o["buy_price"] > max(0, money - reserve):
            continue  # keep the configured cash cushion untouched
        plan.append({"market_id": o["market_id"], "nombre": o["nombre"],
                     "amount": o["buy_price"], "margin_pct": o["margin_pct"]})
        committed += o["buy_price"]
    return plan


def sync_bids(client, league_id, team, dry_run=True, committed=0,
              reserve=config.AUTO_MIN_RESERVE,
              max_operation=config.AUTO_MAX_OPERATION):
    """Places new bids from the plan and cancels those that no longer apply."""
    ops = _system_flips(client, league_id)   # a single pass, reused below
    plan = plan_bids(client, league_id, team, ops, committed=committed,
                     reserve=reserve, max_operation=max_operation)
    bids = state.load_bids()
    valid_ids = {o["market_id"] for o in ops}

    placed, cancelled = [], []
    # cancel bids whose target is no longer profitable
    for mid, info in list(bids.items()):
        if mid not in valid_ids:
            if not dry_run:
                try:
                    client.cancel_bid(league_id, mid, info["bid_id"])
                except Exception:
                    pass
                bids.pop(mid, None)
                events.emit("cancel", f"Bid cancelled: {info.get('nombre', mid)}",
                            detail="no longer profitable")
            cancelled.append(info.get("nombre", mid))
    # place new bids
    for b in plan:
        if not dry_run:
            resp = client.make_bid(league_id, b["market_id"], b["amount"])
            bid_id = resp.get("id") if isinstance(resp, dict) else None
            bids[b["market_id"]] = {"bid_id": bid_id, "amount": b["amount"],
                                    "nombre": b["nombre"]}
            events.emit("bid", f"Bid {b['amount']:,} for {b['nombre']}",
                        detail={"margin": f"{b['margin_pct']}%"})
        placed.append(b)

    if not dry_run:
        state.save_bids(bids)
    return {"action": "bids", "placed": placed, "cancelled": cancelled,
            "applied": not dry_run,
            "committed": sum(b["amount"] for b in placed)}


def plan_offers(team, needs_report, reserve=config.AUTO_MIN_RESERVE,
                max_operation=config.AUTO_MAX_OPERATION,
                min_prob=config.AUTO_MIN_START_PROB, committed=0):
    """Pick conservative direct offers that fill actual squad gaps.

    One offer is selected per missing slot, at the current market value (the
    minimum LaLiga accepts). Unknown/low starting probability, unavailable
    players, league-market auctions and amounts above the hard limits are skipped.
    """
    if not needs_report:
        return []
    money = team["teamMoney"]
    spendable = max(0, money - reserve)
    plan = []
    gaps = needs_report.get("gaps") or {}
    suggestions = needs_report.get("suggestions") or {}
    for pos, missing in gaps.items():
        selected = 0
        for c in suggestions.get(pos, []):
            if selected >= missing:
                break
            prob = c.get("prob")
            if (c.get("via") != "PUJA" or not c.get("player_team_id")
                    or not c.get("disponible") or prob is None or prob < min_prob):
                continue
            amount = max(c.get("price") or 0, c.get("valor") or 0)
            if not amount or (max_operation is not None and amount > max_operation):
                continue
            if amount > (c.get("max_bid") or amount):
                continue
            if committed + amount > spendable:
                continue
            plan.append({
                "market_id": c["market_id"],
                "player_team_id": c["player_team_id"],
                "player_id": c.get("player_id"),
                "nombre": c["nombre"],
                "pos": pos,
                "amount": amount,
                "prob": prob,
            })
            committed += amount
            selected += 1
    return plan


def _pending_amount(action):
    """Return money committed by a live bid/offer, or None if it is unknowable."""
    if not action:
        return 0
    if not isinstance(action, dict):
        return None
    status = str(action.get("status") or "pending").lower()
    if status in {"accepted", "cancelled", "canceled", "rejected", "expired"}:
        return 0
    for key in ("money", "offerMoney", "amount"):
        if action.get(key) is not None:
            try:
                return max(0, int(action[key]))
            except (TypeError, ValueError):
                return None
    return None


def sync_offers(client, league_id, team, needs_report, dry_run=True,
                reserve=config.AUTO_MIN_RESERVE,
                max_operation=config.AUTO_MAX_OPERATION,
                min_prob=config.AUTO_MIN_START_PROB, enabled=True):
    """Send direct offers selected by :func:`plan_offers`.

    Listings that already carry our live ``offer`` are skipped. Offers are not
    automatically raised or cancelled; the other manager retains the final say.
    """
    try:
        live = {str(el.get("id")): el for el in client.market(league_id)}
    except (FantasyError, OSError):
        # Without the live state we cannot detect duplicates or know how much is
        # already committed. Block every new financial action for this run.
        return {"action": "offers", "placed": [], "skipped": [],
                "applied": False, "committed": max(0, team["teamMoney"] - reserve),
                "failed": True}

    committed = 0
    for entry in live.values():
        amounts = [_pending_amount(entry.get(kind)) for kind in ("bid", "offer")]
        if any(amount is None for amount in amounts):
            return {"action": "offers", "placed": [], "skipped": [],
                    "applied": False,
                    "committed": max(0, team["teamMoney"] - reserve),
                    "failed": True}
        committed += max(amounts)

    plan = (plan_offers(team, needs_report, reserve, max_operation, min_prob,
                        committed=committed) if enabled else [])
    placed, skipped = [], []
    for offer in plan:
        entry = live.get(str(offer["market_id"]))
        if entry and _pending_amount(entry.get("offer")):
            skipped.append(offer["nombre"])
            continue
        if not dry_run:
            client.make_direct_offer(league_id, offer["player_team_id"], offer["amount"])
            events.emit("offer", f"Offer {offer['amount']:,} for {offer['nombre']}",
                        detail={"position": offer["pos"], "starter_prob": offer["prob"]})
        placed.append(offer)
    return {"action": "offers", "placed": placed, "skipped": skipped,
            "applied": enabled and not dry_run,
            "committed": committed + sum(o["amount"] for o in placed),
            "failed": False}


def act(client, league_id, team_id, team, best, current_ids, dry_run=True,
        current_coach=None, current_captain=None, needs_report=None,
        include_offers=False, reserve=config.AUTO_MIN_RESERVE,
        max_operation=config.AUTO_MAX_OPERATION,
        min_prob=config.AUTO_MIN_START_PROB):
    """Execute (or plan) the autonomous lineup, offer and bid actions.

    `current_coach`/`current_captain` (premium) let apply_lineup detect a captain/coach
    change that leaves the XI unchanged; None (non-premium/default) keeps today's behaviour.
    """
    # Always inspect live commitments, even when direct offers are disabled, so
    # existing bids/offers cannot make newly planned bids break the reserve.
    offers = sync_offers(client, league_id, team, needs_report, dry_run,
                         reserve, max_operation, min_prob, enabled=include_offers)
    bids = sync_bids(client, league_id, team, dry_run,
                     committed=offers["committed"], reserve=reserve,
                     max_operation=max_operation)
    return {
        "lineup": (apply_lineup(client, team_id, best, current_ids, dry_run,
                                 current_coach=current_coach,
                                 current_captain=current_captain)
                    if best is not None else
                    {"action": "lineup", "changed": False, "skipped": True}),
        "offers": offers,
        "bids": bids,
        "guardrails": {"reserve": reserve, "max_operation": max_operation,
                       "min_start_prob": min_prob},
    }
