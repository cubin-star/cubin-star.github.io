import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_tips as g  # noqa: E402

NOW = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)

# Puvodni tips.json (commit 21a46e8) - presne bajty, ktere cte produkcni aplikace.
ORIGINAL = (
    '[\n  {\n    "league": "Ekstraklasa",\n    "match": "Legia Warszawa - Lech Poznan",\n'
    '    "kickoff": "2026-10-25T17:30:00+01:00",\n    "tip": "Over 2.5",\n    "odds": "1.70"\n  },\n'
    '  {\n    "league": "Liga II",\n    "match": "Viitorul \u015eelimb\u0103r - ASA Targu Mures",\n'
    '    "kickoff": "2026-10-25T10:00:00+01:00",\n    "tip": "Over 2.5",\n    "odds": "1.78"\n  }\n]'
)


def fixture(fid, league_id, kickoff, status="NS", name="League", country="Spain", rnd="Regular Season - 10",
            home="Home", away="Away"):
    return {"fixture": {"id": fid, "timestamp": int(kickoff.timestamp()), "status": {"short": status}},
            "league": {"id": league_id, "name": name, "country": country, "round": rnd},
            "teams": {"home": {"name": home}, "away": {"name": away}}}


def odds_response(*odds, bet_id=5, value="Over 2.5"):
    return [{"bookmakers": [{"id": i, "bets": [{"id": bet_id, "values": [{"value": value, "odd": o}]}]}
                            for i, o in enumerate(odds, 1)]}]


def league(league_id, over, played=100):
    return {"league_id": league_id, "country": "C", "league": f"L{league_id}", "played": played, "over": over}


class FormatTests(unittest.TestCase):
    def test_dumps_matches_original_bytes(self):
        self.assertEqual(g.dumps_tips(json.loads(ORIGINAL)).encode("utf-8"), ORIGINAL.encode("utf-8"))

    def test_to_tip_format_winter_and_summer(self):
        pick = {"league": "Liga II", "home": "A", "away": "B", "median": Decimal("1.745"),
                "kickoff": datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc)}
        self.assertEqual(g.to_tip(pick), {"league": "Liga II", "match": "A - B",
                                          "kickoff": "2026-12-18T18:00:00+01:00", "tip": "Over 2.5", "odds": "1.75"})
        pick["kickoff"] = datetime(2026, 7, 1, 17, 0, tzinfo=timezone.utc)
        self.assertEqual(g.to_tip(pick)["kickoff"], "2026-07-01T19:00:00+02:00")
        self.assertEqual(list(g.to_tip(pick)), ["league", "match", "kickoff", "tip", "odds"])

    def test_empty_output(self):
        self.assertEqual(g.dumps_tips([]), "[]")


class OddsTests(unittest.TestCase):
    def check(self, *odds):
        return g.evaluate_odds(g.over25_odds(odds_response(*odds)))

    def test_boundaries_before_rounding(self):
        self.assertEqual(self.check("1.70", "1.70", "1.70")[0], Decimal("1.70"))
        self.assertEqual(self.check("2.00", "2.00", "2.00")[0], Decimal("2.00"))
        self.assertIsNone(self.check("1.69", "1.695", "1.70")[0])
        self.assertIsNone(self.check("1.695", "1.695", "1.695")[0])
        self.assertIsNone(self.check("2.004", "2.004", "2.004")[0])

    def test_even_count_median(self):
        self.assertEqual(self.check("1.60", "1.80", "1.90", "2.10")[0], Decimal("1.85"))

    def test_min_three_bookmakers(self):
        self.assertEqual(self.check("1.80", "1.80"), (None, "mene nez 3 bookmakeri"))

    def test_one_odd_per_bookmaker_and_only_bet5_over25(self):
        resp = [{"bookmakers": [
            {"id": 1, "bets": [{"id": 5, "values": [{"value": "Over 2.5", "odd": "1.80"}]}]},
            {"id": 1, "bets": [{"id": 5, "values": [{"value": "Over 2.5", "odd": "1.90"}]}]},
            {"id": 2, "bets": [{"id": 6, "values": [{"value": "Over 2.5", "odd": "1.90"}]}]},
            {"id": 3, "bets": [{"id": 5, "values": [{"value": "Over 2.25", "odd": "1.90"}]}]},
            {"id": 4, "bets": [{"id": 5, "values": [{"value": "Over 2.5", "odd": "abc"}]}]},
        ]}]
        self.assertEqual(g.over25_odds(resp), {1: Decimal("1.80")})


class FilterTests(unittest.TestCase):
    def test_filters(self):
        t = NOW + timedelta(hours=5)
        fixtures = [
            fixture(1, 10, t),
            fixture(2, 10, t, status="1H"),
            fixture(3, 10, NOW + timedelta(hours=25)),
            fixture(4, 10, NOW - timedelta(minutes=1)),
            fixture(5, 99, t),
            fixture(6, 10, t, country="Ukraine"),
            fixture(7, 10, t, name="Liga Women"),
            fixture(8, 10, t, name="Copa del Rey"),
            fixture(9, 10, t, rnd="Promotion Play-offs - Final"),
            fixture(10, 10, t, name="Primavera 1"),
            fixture(11, 10, NOW + timedelta(hours=24), home="Jong Ajax"),
        ]
        stats = {}
        result = g.filter_fixtures(fixtures, {10}, NOW, stats)
        self.assertEqual([c["fixture_id"] for c in result[10]], [1, 11])
        self.assertEqual(stats, {"postupuje ke kurzum": 2, "stav neni NS": 1, "mimo 24h okno": 2,
                                 "soutez mimo zebricek": 1, "vyloucena zeme": 1, "vyloucena soutez": 3,
                                 "play-off / vyrazovaci kolo": 1})


class SelectionTests(unittest.TestCase):
    def run_select(self, ranking, by_league, odds_by_fixture):
        calls = []

        def fetch(fid):
            calls.append(fid)
            return g.over25_odds(odds_response(*odds_by_fixture.get(fid, [])))
        picks = g.select(ranking, by_league, fetch, {}, log=lambda *_: None)
        return picks, calls

    def cand(self, fid, league_id, hours):
        return {"fixture_id": fid, "league_id": league_id, "league": f"L{league_id}", "country": "C",
                "round": "", "home": "H", "away": "A", "kickoff": NOW + timedelta(hours=hours)}

    def test_ranking_order_one_per_league_stop_after_two(self):
        ranking = [league(1, 80), league(2, 70), league(3, 60)]
        by_league = {1: [self.cand(11, 1, 2), self.cand(12, 1, 3), self.cand(13, 1, 1)],
                     2: [self.cand(21, 2, 2)], 3: [self.cand(31, 3, 2)]}
        odds = {11: ["1.90"] * 3, 12: ["1.95"] * 3, 13: ["1.95"] * 3, 21: ["1.75"] * 3, 31: ["1.80"] * 3}
        picks, calls = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["fixture_id"] for p in picks], [13, 21])  # shoda medianu -> drivejsi vykop
        self.assertNotIn(31, calls)

    def test_skips_league_without_valid_odds(self):
        ranking = [league(1, 80), league(2, 70), league(3, 60)]
        by_league = {1: [self.cand(11, 1, 2)], 2: [self.cand(21, 2, 2)], 3: [self.cand(31, 3, 2)]}
        odds = {11: ["2.20"] * 3, 21: ["1.80", "1.80"], 31: ["1.80"] * 3}
        picks, _ = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["fixture_id"] for p in picks], [31])

    def test_no_match(self):
        picks, _ = self.run_select([league(1, 80)], {1: [self.cand(11, 1, 2)]}, {11: ["1.50"] * 5})
        self.assertEqual(picks, [])


class RankingTests(unittest.TestCase):
    def test_order_exact_fraction_then_played_then_id(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            path.write_text(json.dumps({"leagues": [
                league(5, 50, 100), league(4, 105, 135), league(3, 105, 135), league(2, 21, 30),
                league(1, 66, 100), league(6, 67, 100), league(7, 20, 29)]}), encoding="utf-8")
            self.assertEqual([l["league_id"] for l in g.load_ranking(path)], [3, 4, 2, 6, 1, 5])

    def test_repository_ranking(self):
        ranking = g.load_ranking()
        self.assertGreater(len(ranking), 400)
        self.assertEqual(len({l["league_id"] for l in ranking}), len(ranking))
        for l in ranking:
            self.assertGreaterEqual(l["played"], 30)
            self.assertNotIn(l["country"].lower(), g.EXCLUDED_COUNTRIES)
            self.assertIsNone(g.EXCLUDED_LEAGUE.search(l["league"]), l["league"])


class FailureTests(unittest.TestCase):
    def test_api_failure_keeps_only_not_started_tips(self):
        old = [{"league": "A", "match": "a - b", "kickoff": "2020-01-01T10:00:00+01:00", "tip": "Over 2.5", "odds": "1.80"},
               {"league": "B", "match": "c - d", "kickoff": "2999-01-01T10:00:00+01:00", "tip": "Over 2.5", "odds": "1.90"}]
        with tempfile.TemporaryDirectory() as d:
            tips = Path(d) / "tips.json"
            tips.write_text(g.dumps_tips(old), encoding="utf-8")

            class FailingApi(g.Api):
                def get(self, path, params):
                    self.count += 1
                    raise g.ApiError("HTTP 500 (po 3 pokusech)")

            with mock.patch.object(g, "TIPS_FILE", tips), mock.patch.object(g, "Api", FailingApi), \
                    mock.patch.dict("os.environ", {"API_FOOTBALL_KEY1": "test", "DRY_RUN": ""}), \
                    mock.patch("builtins.print"):
                self.assertEqual(g.main([]), 1)
            self.assertEqual(json.loads(tips.read_text(encoding="utf-8")), [old[1]])

    def test_prune_started(self):
        tips = [{"kickoff": "2026-12-18T07:30:00+01:00"}, {"kickoff": "2026-12-18T07:31:00+01:00"}, {"x": 1}]
        self.assertEqual(g.prune_started(tips, NOW), [tips[1]])


if __name__ == "__main__":
    unittest.main()