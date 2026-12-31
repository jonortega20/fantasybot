"""Market-value history is keyed by playerMaster id."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class MarketValueHistoryApiTests(unittest.TestCase):
    def test_market_value_history_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value=[{"marketValue": 5_000_000}])

        result = client.market_value_history("680")

        self.assertEqual(result, [{"marketValue": 5_000_000}])
        client.get.assert_called_once_with(
            "/v1/competition/1/player/680/market-value?x-lang=es"
        )
