"""current_week request path."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class CurrentWeekApiTests(unittest.TestCase):
    def test_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value={})

        client.current_week()

        client.get.assert_called_once_with("/v1/competition/1/week/current?x-lang=es")
