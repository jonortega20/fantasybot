"""player_in_league request path."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class PlayerInLeagueApiTests(unittest.TestCase):
    def test_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value={})

        client.player_in_league("017854553", "3090")

        client.get.assert_called_once_with("/v1/competition/1/player/3090/league/017854553?x-lang=es")
