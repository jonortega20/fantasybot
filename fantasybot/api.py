"""LALIGA Fantasy API client.

Manages the token (auto-refreshes it before expiry and retries on 401) and
exposes read and write methods. The rest of the project builds on this.
"""

import json
import os
import time
import urllib.error
import urllib.request

from . import auth, config


class FantasyError(Exception):
    pass


class FantasyClient:
    def __init__(self):
        self.tokens = auth.load_tokens()

    # --- token ---
    def _bearer(self) -> str:
        return auth.bearer_token(self.tokens)

    def _is_expiring(self) -> bool:
        exp = auth.jwt_exp(self._bearer())
        if exp is None:
            return False  # if we don't know, the retry on 401 covers us
        return time.time() > (exp - config.TOKEN_EXPIRY_MARGIN)

    def refresh(self):
        self.tokens = auth.refresh(self.tokens)

    # --- requests ---
    def _request(self, method: str, path: str, body=None):
        if self._is_expiring():
            self.refresh()
        return self._do(method, path, body, retry_on_401=True)

    def _do(self, method, path, body, retry_on_401):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"Bearer {self._bearer()}",
            "Accept": "application/json",
            "x-lang": "es",
            "User-Agent": config.USER_AGENT,
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(config.API_BASE + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry_on_401:
                self.refresh()
                return self._do(method, path, body, retry_on_401=False)
            detail = e.read().decode("utf-8", "replace")[:400]
            raise FantasyError(f"{method} {path} -> {e.code}: {detail}")

    def get(self, path):
        return self._request("GET", path)

    def post(self, path, body=None):
        return self._request("POST", path, body)

    def put(self, path, body=None):
        return self._request("PUT", path, body)

    def delete(self, path):
        return self._request("DELETE", path)

    # --- path helpers ---
    def _cmp(self, tail):
        return f"/v1/competition/{config.COMPETITION_ID}{tail}"

    # --- reads ---
    def me(self):
        return self.get("/v4/user/me?x-lang=es")

    def leagues(self):
        return self.get(self._cmp("/leagues?x-lang=es"))

    def default_ids(self):
        """(league_id, team_id) of the league to operate on.

        Defaults to the user's first league, so single-league setups (the OSS self-host
        case) work with no config. Set FANTASYBOT_LEAGUE=<id> to pin a specific league —
        that's how the hosted service drives an account that has several leagues: it runs
        the agent once per league, exporting this var each time. Every command resolves
        ids through here, so one env var steers them all without touching call sites.
        """
        leagues = self.leagues()
        if not leagues:
            raise FantasyError("The user has no leagues.")
        want = os.environ.get("FANTASYBOT_LEAGUE")
        if want:
            for lg in leagues:
                if str(lg["id"]) == str(want):
                    return lg["id"], str(lg["team"]["id"])
            raise FantasyError(f"League {want} is not in this account.")
        lg = leagues[0]
        return lg["id"], str(lg["team"]["id"])

    def team(self, league_id, team_id):
        return self.get(self._cmp(f"/leagues/{league_id}/teams/{team_id}?x-lang=es"))

    def lineup(self, team_id):
        return self.get(self._cmp(f"/teams/{team_id}/lineup?x-lang=es"))

    def market(self, league_id):
        return self.get(self._cmp(f"/league/{league_id}/market?x-lang=es"))

    def league_teams(self, league_id):
        return self.get(self._cmp(f"/leagues/{league_id}/teams?x-lang=es"))

    def league_activity(self, league_id, fetch_all=True, max_pages=100):
        if not fetch_all:
            res = self.get(self._cmp(f"/leagues/{league_id}/activity/0?x-lang=es"))
            return res if isinstance(res, list) else []
        all_acts = []
        for idx in range(max_pages):
            try:
                r = self.get(self._cmp(f"/leagues/{league_id}/activity/{idx}?x-lang=es"))
                if not r or not isinstance(r, list):
                    break
                all_acts.extend(r)
                if len(r) == 0:
                    break
            except (FantasyError, OSError, json.JSONDecodeError) as e:
                if idx == 0:
                    raise
                break
        return all_acts

    def all_players(self):
        """Fetches master list of all players in the competition with past season points and valuations."""
        return self.get(self._cmp("/players?x-lang=es"))

    # --- writes: market ---
    def make_bid(self, league_id, market_id, money):
        return self.post(self._cmp(
            f"/league/{league_id}/market/{market_id}/bid?x-lang=es"), {"money": money})

    def make_direct_offer(self, league_id, player_team_id, money):
        """Offer money for a player owned by another manager.

        Unlike a league-market bid, this endpoint is keyed by the owner's
        ``playerTeamId`` (the roster slot), not by the market listing id.
        """
        return self.post(self._cmp(
            f"/league/{league_id}/market/direct-offer?x-lang=es"),
            {"playerId": player_team_id, "money": money})

    def modify_bid(self, league_id, market_id, bid_id, money):
        return self.put(self._cmp(
            f"/league/{league_id}/market/{market_id}/bid/{bid_id}?x-lang=es"),
            {"money": money})

    def cancel_bid(self, league_id, market_id, bid_id):
        return self.delete(self._cmp(
            f"/league/{league_id}/market/{market_id}/bid/{bid_id}/cancel?x-lang=es"))

    def sell_player(self, league_id, player_id, sale_price):
        return self.post(self._cmp(f"/league/{league_id}/market/sell?x-lang=es"),
                         {"playerId": player_id, "salePrice": sale_price})

    def player_offers(self, league_id, player_team_id):
        """Offers received for one of your listed players.

        The market listing only exposes ``numberOfOffers``; the amount, id and
        expiry of each offer live here, keyed by your ``playerTeamId`` (roster
        slot). Note the camelCase ``playerTeam`` segment — unlike check-shield,
        which uses ``player-team``. Empty list when there are no offers.
        Feed the ``id`` and ``money`` to accept_offer/decline_offer together
        with the listing id. Live-verified 2026-12-31 against a real LALIGA
        offer; response shape (ids anonymised):

            [{"id": "123456789", "money": 3614905, "status": "pending",
              "createdAt": "2026-12-31T22:41:06+01:00",
              "updatedAt": "2026-12-31T22:41:06+01:00",
              "isFromMarket": true,
              "expirationDate": "2027-01-01T22:41:00+01:00"}]
        """
        return self.get(self._cmp(
            f"/league/{league_id}/playerTeam/{player_team_id}/offer?x-lang=es"))

    def accept_offer(self, league_id, market_id, offer_id, money):
        return self.post(self._cmp(
            f"/league/{league_id}/market/{market_id}/offer/{offer_id}/accept?x-lang=es"),
            {"offerMoney": money})

    def decline_offer(self, league_id, market_id, offer_id):
        return self.post(self._cmp(
            f"/league/{league_id}/market/{market_id}/offer/{offer_id}/reject?x-lang=es"))

    def cancel_offer(self, league_id, market_id, offer_id):
        return self.delete(self._cmp(
            f"/league/{league_id}/market/{market_id}/offer/{offer_id}/cancel?x-lang=es"))

    # --- writes: buyout clauses ---
    def pay_buyout_clause(self, league_id, player_id, amount):
        """Buyout: pays the release clause of another manager's player."""
        return self.post(self._cmp(
            f"/league/{league_id}/buyout/{player_id}/pay?x-lang=es"),
            {"buyoutClauseToPay": amount})

    def increase_buyout_clause(self, league_id, player_id, amount):
        """Raises the clause of one of your players to protect them."""
        return self.post(self._cmp(
            f"/league/{league_id}/buyout/{player_id}/increase?x-lang=es"),
            {"buyoutClause": amount})

    # --- shield (blindaje): protect a player from a rival's buyout clause ---
    def check_shield(self, league_id, player_team_id):
        """Whether one of your players is shielded (blindado). Returns null when he is NOT
        shielded, else the shield info. Keyed on the playerTeamId (your roster-slot id)."""
        return self.get(self._cmp(
            f"/league/{league_id}/player-team/{player_team_id}/check-shield?x-lang=es"))

    def shield_player(self, league_id, player_team_id):
        """Shield (blindar) one of your players so a rival can't buy him via his buyout
        clause. FREE — done through a rewarded-ad flow.

        NOTE: like sell_player, LaLiga keys this on the playerTeamId (your roster-slot id),
        NOT the playerMaster id — and the request FIELD is still named `playerId` while its
        VALUE is the playerTeamId (field-name-vs-value mismatch). The exact acceptance —
        whether this PUT succeeds without a real rewarded ad actually being watched — is
        TO-BE-LIVE-CONFIRMED before deploy.
        """
        return self.put(self._cmp(f"/league/{league_id}/shield/player?x-lang=es"),
                        {"playerId": player_team_id, "rewardedAdType": "Blindaje",
                         "rewardedAd": 1})

    # --- writes: lineup ---
    def update_lineup(self, team_id, lineup_data):
        return self.put(self._cmp(f"/teams/{team_id}/lineup?x-lang=es"), lineup_data)
