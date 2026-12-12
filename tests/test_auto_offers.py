"""Hard spending guardrails and conservative direct-offer planning."""

import io
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from fantasybot import cli, config, execute
from fantasybot.api import FantasyError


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
        self.assertEqual(execute.plan_offers({"teamMoney": 20_000_000}, report,
                                             max_operation=2_000_000), [])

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

    def test_market_failure_blocks_offers_and_exhausts_spendable_budget(self):
        report = {
            "gaps": {"MED": 1},
            "suggestions": {"MED": [
                _candidate("Hugo", "m2", "pt2", "MED", 1_100_000),
            ]},
        }
        client = mock.Mock()
        client.market.side_effect = FantasyError("market unavailable")

        result = execute.sync_offers(
            client, "L", {"teamMoney": 10_000_000}, report, dry_run=False,
            reserve=5_000_000)

        client.make_direct_offer.assert_not_called()
        self.assertTrue(result["failed"])
        self.assertEqual(result["committed"], 5_000_000)

    def test_offer_with_unknown_amount_fails_closed(self):
        client = mock.Mock()
        client.market.return_value = [
            {"id": "m1", "offer": {"status": "pending"}},
        ]

        result = execute.sync_offers(
            client, "L", {"teamMoney": 10_000_000}, None, dry_run=False,
            reserve=5_000_000)

        client.make_direct_offer.assert_not_called()
        self.assertTrue(result["failed"])
        self.assertEqual(result["committed"], 5_000_000)

    def test_existing_offer_counts_against_reserve_before_new_offer(self):
        report = {
            "gaps": {"MED": 1},
            "suggestions": {"MED": [
                _candidate("New", "m2", "pt2", "MED", 1_000_000),
            ]},
        }
        client = mock.Mock()
        client.market.return_value = [
            {"id": "m1", "offer": {"money": 1_500_000, "status": "pending"}},
            {"id": "m2"},
        ]

        result = execute.sync_offers(
            client, "L", {"teamMoney": 7_000_000}, report, dry_run=False,
            reserve=5_000_000)

        client.make_direct_offer.assert_not_called()
        self.assertEqual(result["committed"], 1_500_000)

    def test_existing_commitments_also_protect_bids_when_offers_disabled(self):
        client = mock.Mock()
        client.market.return_value = [
            {"id": "m1", "offer": {"money": 1_500_000, "status": "pending"}},
        ]
        operation = {"market_id": "m2", "nombre": "Flip", "buy_price": 1_000_000,
                     "margin_pct": 10, "via": "SISTEMA"}
        with mock.patch.object(execute, "_system_flips", return_value=[operation]), \
             mock.patch.object(execute.state, "load_bids", return_value={}):
            result = execute.act(
                client, "L", "T", {"teamMoney": 7_000_000}, None, set(),
                include_offers=False, reserve=5_000_000)

        self.assertEqual(result["bids"]["placed"], [])
        self.assertEqual(result["offers"]["committed"], 1_500_000)


class DefaultBidBehaviourTests(unittest.TestCase):
    def test_default_limits_still_bid_a_typical_flip_with_the_whole_balance(self):
        # Real flips cost ~10M. With no explicit --reserve/--max-operation the agent
        # must bid exactly as before the guardrails existed.
        client = mock.Mock()
        client.market.return_value = []
        operation = {"market_id": "m2", "nombre": "Flip", "buy_price": 10_000_000,
                     "margin_pct": 12, "via": "SISTEMA"}
        with mock.patch.object(execute, "_system_flips", return_value=[operation]), \
             mock.patch.object(execute.state, "load_bids", return_value={}):
            result = execute.act(
                client, "L", "T", {"teamMoney": 10_500_000}, None, set())

        self.assertEqual([b["nombre"] for b in result["bids"]["placed"]], ["Flip"])
        self.assertEqual(result["offers"]["placed"], [])


class AutoOfferCliDefaultsTests(unittest.TestCase):
    def test_agent_keeps_offers_off_by_default(self):
        args = cli.build_parser().parse_args(["agent", "--execute"])
        self.assertFalse(args.offers)
        self.assertEqual(args.reserve, 0)
        self.assertIsNone(args.max_operation)

    def test_agent_enables_offers_explicitly(self):
        args = cli.build_parser().parse_args(["agent", "--execute", "--offers"])
        self.assertTrue(args.offers)

    def test_agent_rejects_negative_monetary_guardrails(self):
        parser = cli.build_parser()
        for option in ("--reserve", "--max-operation"):
            with self.subTest(option=option), redirect_stderr(io.StringIO()), \
                 self.assertRaises(SystemExit):
                parser.parse_args(["agent", option, "-1"])


class GuardrailConfigTests(unittest.TestCase):
    def test_environment_guardrails_enforce_bounds(self):
        cases = [
            ("FANTASYBOT_MIN_RESERVE", "-1", {}),
            ("FANTASYBOT_MAX_OPERATION", "-1", {}),
            ("FANTASYBOT_MIN_START_PROB", "101", {"maximum": 100}),
            ("FANTASYBOT_MIN_START_PROB", "not-a-number", {"maximum": 100}),
        ]
        for name, value, bounds in cases:
            with self.subTest(name=name, value=value), \
                 mock.patch.dict("os.environ", {name: value}), \
                 self.assertRaises(ValueError):
                config._guardrail_int(name, 0, **bounds)


class IncompleteSquadAgentTests(unittest.TestCase):
    def test_missing_goalkeeper_still_plans_goalkeeper_offer(self):
        candidate = _candidate("Keeper", "m1", "pt1", "POR", 1_000_000)
        report = {
            "events": {"first_run": False, "removed": [], "added": [],
                       "money_delta": 0},
            "money": 10_000_000,
            "matchday": {},
            "lineup": {"formation": None, "changed": False, "watch": [],
                       "note": "No goalkeeper in the squad."},
            "flips": [], "sells": [], "gaps": {"POR": 1},
            "clause_targets": [], "reminders": [], "tasks": [],
            "needs": {"gaps": {"POR": 1}, "suggestions": {"POR": [candidate]}},
        }
        client = mock.Mock()
        client.default_ids.return_value = ("L", "T")
        client.team.return_value = {"teamMoney": 10_000_000, "players": []}
        client.market.return_value = [{"id": "m1"}]
        args = types.SimpleNamespace(days=None, json=False, execute=False, offers=True,
                                     reserve=5_000_000, max_operation=2_000_000)

        with mock.patch.object(cli, "FantasyClient", return_value=client), \
             mock.patch.object(cli.agent_mod, "review", return_value=report), \
             mock.patch.object(cli.agent_mod, "league_allows_premium_formations",
                               return_value=False), \
             mock.patch.object(cli.agent_mod, "_current_lineup",
                               return_value=(set(), None, None)), \
             mock.patch.object(cli.lineup_opt, "optimize",
                               side_effect=ValueError("No goalkeeper in the squad.")), \
             mock.patch.object(cli.execute_mod, "_system_flips", return_value=[]), \
             mock.patch.object(cli.events, "emit"), redirect_stdout(io.StringIO()) as out:
            cli.cmd_agent(args)

        self.assertIn("Lineup: skipped", out.getvalue())
        self.assertIn("Offer 1,000,000 for Keeper", out.getvalue())


if __name__ == "__main__":
    unittest.main()
