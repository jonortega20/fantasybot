"""Direct offers use playerTeamId; league-market entries remain regular bids."""

import io
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

from fantasybot import cli
from fantasybot.api import FantasyClient, FantasyError


class DirectOfferApiTests(unittest.TestCase):
    def test_direct_offer_path_and_body(self):
        client = object.__new__(FantasyClient)
        client.post = mock.Mock(return_value={"id": "offer-1"})

        result = client.make_direct_offer("league-1", "player-team-7", 1_200_000)

        self.assertEqual(result, {"id": "offer-1"})
        client.post.assert_called_once_with(
            "/v1/competition/1/league/league-1/market/direct-offer?x-lang=es",
            {"playerId": "player-team-7", "money": 1_200_000},
        )


class DirectOfferCliTests(unittest.TestCase):
    def _client(self, entry):
        client = mock.Mock()
        client.default_ids.return_value = ("league-1", "team-1")
        client.market.return_value = [entry]
        client.make_direct_offer.return_value = {"id": "offer-1"}
        client.make_bid.return_value = {"id": "bid-1"}
        return client

    def test_offer_resolves_market_id_to_player_team_id(self):
        entry = {
            "id": "market-9",
            "discr": "marketPlayerTeam",
            "playerMaster": {"nickname": "Recio"},
            "playerTeam": {"playerTeamId": "roster-4"},
        }
        client = self._client(entry)
        args = types.SimpleNamespace(market_id="market-9", amount=1_758_812)

        with mock.patch.object(cli, "FantasyClient", return_value=client), \
             mock.patch.object(cli.events, "emit"), redirect_stdout(io.StringIO()):
            cli.cmd_offer(args)

        client.make_direct_offer.assert_called_once_with(
            "league-1", "roster-4", 1_758_812)
        client.make_bid.assert_not_called()

    def test_bid_auto_routes_manager_listing_to_offer(self):
        entry = {
            "id": "market-9",
            "discr": "marketPlayerTeam",
            "playerMaster": {"nickname": "Recio"},
            "playerTeam": {"playerTeamId": "roster-4"},
        }
        client = self._client(entry)
        args = types.SimpleNamespace(market_id="market-9", amount=1_758_812)

        with mock.patch.object(cli, "FantasyClient", return_value=client), \
             mock.patch.object(cli.events, "emit"), redirect_stdout(io.StringIO()):
            cli.cmd_bid(args)

        client.make_direct_offer.assert_called_once()
        client.make_bid.assert_not_called()

    def test_offer_rejects_league_market_listing(self):
        entry = {
            "id": "market-1",
            "discr": "marketPlayerLeague",
            "playerMaster": {"nickname": "Free agent"},
        }
        client = self._client(entry)
        args = types.SimpleNamespace(market_id="market-1", amount=500_000)

        with mock.patch.object(cli, "FantasyClient", return_value=client), \
             self.assertRaisesRegex(FantasyError, "use `bid`"):
            cli.cmd_offer(args)


if __name__ == "__main__":
    unittest.main()
