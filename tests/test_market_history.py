"""market_history request path."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class MarketHistoryApiTests(unittest.TestCase):
    def test_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value={})

        client.market_history("017854553")

        client.get.assert_called_once_with("/v1/competition/1/league/017854553/market/history?x-lang=es")
