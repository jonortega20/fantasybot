"""calendar request path."""

import unittest
from unittest import mock

from fantasybot.api import FantasyClient


class CalendarApiTests(unittest.TestCase):
    def test_path(self):
        client = object.__new__(FantasyClient)
        client.get = mock.Mock(return_value={})

        client.calendar(18)

        client.get.assert_called_once_with("/v1/competition/1/calendar?weekNumber=18&x-lang=es")
