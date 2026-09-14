"""Hard spending guardrails and conservative direct-offer planning."""

import unittest
from unittest import mock

from fantasybot import cli, execute


def _candidate(name, mid, ptid, pos, price, prob=70, available=True):
    return {
        "nombre": name, "market_id": mid, "player_team_id": ptid,
        "player_id": f"p-{mid}", "via": "PUJA", "price": price,
        "valor": price, "max_bid": price, "prob": prob,
        "disponible": available,
    }


class AutoOfferPlanTests(unittest.TestCase):
    def test_selects_one_safe_offer_per_missing_slot(self):
        report = {
            "gaps": {"DEF": 1, "MED": 1},
            "suggestions": {
                "DEF": [_candidate("Recio", "m1", "pt1", "DEF", 1_750_000)],
                "MED": [_candidate("Hugo", "m2", "pt2", "MED", 1_100_000)],
            },
        }
        plan = execute.plan_offers({"teamMoney": 10_000_000}, report)
        self.assertEqual([p["nombre"] for p in plan], ["Recio", "Hugo"])

    def test_skips_low_probability_unavailable_and_expensive_players(self):
        report = {
            "gaps": {"DEF": 3},
            "suggestions": {"DEF": [
                _candidate("Bench", "m1", "pt1", "DEF", 500_000, prob=40),
                _candidate("Injured", "m2", "pt2", "DEF", 500_000, available=False),
                _candidate("Expensive", "m3", "pt3", "DEF", 2_500_000),
            ]},
        }
        self.assertEqual(execute.plan_offers({"teamMoney": 20_000_000}, report), [])

    def test_reserve_caps_total_spending(self):
        report = {
            "gaps": {"DEF": 2},
            "suggestions": {"DEF": [
                _candidate("A", "m1", "pt1", "DEF", 1_500_000),
                _candidate("B", "m2", "pt2", "DEF", 1_500_000),
            ]},
        }
        plan = execute.plan_offers({"teamMoney": 7_000_000}, report,
                                   reserve=5_000_000)
        self.assertEqual([p["nombre"] for p in plan], ["A"])

    def test_sync_sends_player_team_id(self):
        report = {
            "gaps": {"MED": 1},
            "suggestions": {"MED": [
                _candidate("Hugo", "m2", "pt2", "MED", 1_100_000),
            ]},
        }
        client = mock.Mock()
        client.market.return_value = [{"id": "m2"}]
        result = execute.sync_offers(client, "L", {"teamMoney": 10_000_000},
                                     report, dry_run=False)
        client.make_direct_offer.assert_called_once_with("L", "pt2", 1_100_000)
        self.assertEqual(result["committed"], 1_100_000)


class AutoOfferCliDefaultsTests(unittest.TestCase):
    def test_agent_enables_offers_by_default(self):
        args = cli.build_parser().parse_args(["agent", "--execute"])
        self.assertTrue(args.offers)

    def test_agent_can_disable_offers_explicitly(self):
        args = cli.build_parser().parse_args(["agent", "--execute", "--no-offers"])
        self.assertFalse(args.offers)


if __name__ == "__main__":
    unittest.main()
