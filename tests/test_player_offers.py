"""Received offers are read per roster slot, not from the market listing."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class PlayerOffersApiTests(unittest.TestCase):
    def test_player_offers_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value=[{"id": "offer-1", "money": 3_500_000}])

        result = client.player_offers("017854553", "124760919")

        self.assertEqual(result, [{"id": "offer-1", "money": 3_500_000}])
        client.get.assert_called_once_with(
            "/v1/competition/1/league/017854553/playerTeam/124760919/offer?x-lang=es"
        )

    def test_player_offers_empty_when_no_offers(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value=[])

        self.assertEqual(client.player_offers("league-1", "roster-4"), [])
