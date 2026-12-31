"""standing request path."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class StandingApiTests(unittest.TestCase):
    def test_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value={})

        client.standing("017854553")

        client.get.assert_called_once_with("/v1/competition/1/leagues/017854553/standing?x-lang=es")
