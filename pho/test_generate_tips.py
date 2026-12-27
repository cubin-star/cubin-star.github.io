import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_tips as g  # noqa: E402
import over_score  # noqa: E402

NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parent.parent

# Puvodni hokey.json (commit 7cccd0f6, 2026-11-01) - presne bajty, ktere cte produkcni aplikace.
ORIGINAL = (
    '[\n  {\n    "league": "Liiga",\n    "match": "Tappara vs Hameenlinna",\n    "tip": "Over 5.5",\n'
    '    "odds": "2.16"\n  },\n  {\n    "league": "Hockey Allsvenskan",\n    "match": "Vasteras vs S\u00f6dert\u00e4lje",\n'
    '    "tip": "Over 5.5",\n    "odds": "2.15"\n  }\n]'
)
ORIGINAL_EMPTY = "[]"  # commit bcf0650d (2026-11-16)


def game(gid, league_id, kickoff, status="NS", name="League", country="Sweden", week="20",
         home="Home", away="Away", **extra):
    data = {"id": gid, "date": kickoff.isoformat(), "timestamp": int(kickoff.timestamp()), "timezone": "UTC",
            "week": week, "status": {"long": "Not Started", "short": status},
            "country": {"id": 1, "name": country}, "league": {"id": league_id, "name": name, "type": "League", "season": 2026},
            "teams": {"home": {"id": 1, "name": home}, "away": {"id": 2, "name": away}}}
    data.update(extra)
    return data


def odds_response(*odds, bet_id=52, value="Over 5.5"):
    return [{"bookmakers": [{"id": i, "name": f"B{i}", "bets": [{"id": bet_id, "name": "Over/Under (Reg Time)",
                                                                  "values": [{"value": value, "odd": o}]}]}
                            for i, o in enumerate(odds, 1)]}]


def league(league_id, over, played=100):
    return {"rank": 0, "league_id": league_id, "country": "C", "league": f"L{league_id}", "played": played, "over": over}


def passing_scorer(calls=None, margin=1.0):
    """Vsichni kandidati souteze maji shodne skore hranice + margin (shoda -> puvodni poradi);
    margin < 0 = nikdo hranici nesplni."""
    def scorer(lg, cands):
        if calls is not None:
            calls.append((lg["league_id"], [c["game_id"] for c in cands]))
        base = over_score.compute(6, lg["over"] / lg["played"], None, None, None, [], [], 0)
        score = over_score.required_score(lg) + margin
        return [dict(base, score=score, key=over_score.score_key(score)) for _ in cands]
    return scorer


def score_map(scores, calls=None):
    """Scorer s pevnym skore podle game_id."""
    def scorer(lg, cands):
        if calls is not None:
            calls.append((lg["league_id"], [c["game_id"] for c in cands]))
        base = over_score.compute(6, lg["over"] / lg["played"], None, None, None, [], [], 0)
        return [dict(base, score=scores[c["game_id"]], key=over_score.score_key(scores[c["game_id"]])) for c in cands]
    return scorer


def teams(home_id, home, away_id, away):
    return {"home": {"id": home_id, "name": home}, "away": {"id": away_id, "name": away}}


def finished(gid, league_id, kickoff, home_id, away_id, periods, status="FT"):
    """Odehrany zapas API-Hockey s tretinami (REG60) a celkovym skore vcetne OT."""
    h = sum(int(p.split("-")[0]) for p in periods)
    a = sum(int(p.split("-")[1]) for p in periods)
    extra = 1 if status in ("AOT", "AP") else 0
    return game(gid, league_id, kickoff, status=status, teams=teams(home_id, "x", away_id, "y"),
                periods={"first": periods[0], "second": periods[1], "third": periods[2],
                         "overtime": "1-0" if status == "AOT" else None, "penalties": "1-0" if status == "AP" else None},
                scores={"home": h + extra, "away": a})


class FormatTests(unittest.TestCase):
    def test_dumps_matches_original_bytes(self):
        self.assertEqual(g.dumps_tips(json.loads(ORIGINAL)).encode("utf-8"), ORIGINAL.encode("utf-8"))

    def test_empty_matches_original_bytes(self):
        self.assertEqual(g.dumps_tips([]), ORIGINAL_EMPTY)

    def test_to_tip_contract(self):
        pick = {"league": "Hockey Allsvenskan", "home": "Vasteras", "away": "S\u00f6dert\u00e4lje", "median": Decimal("2.145"),
                "kickoff": NOW, "league_id": 49, "game_id": 1}
        tip = g.to_tip(pick)
        self.assertEqual(list(tip), ["league", "match", "tip", "odds"])
        self.assertEqual(tip, json.loads(ORIGINAL)[1])
        self.assertTrue(all(isinstance(v, str) for v in tip.values()))

    def test_odds_rounding_two_decimals(self):
        base = {"league": "L", "home": "A", "away": "B"}
        self.assertEqual(g.to_tip(dict(base, median=Decimal("1.8")))["odds"], "1.80")
        self.assertEqual(g.to_tip(dict(base, median=Decimal("1.745")))["odds"], "1.75")
        self.assertEqual(g.to_tip(dict(base, median=Decimal("1.935")))["odds"], "1.94")
        self.assertEqual(g.to_tip(dict(base, median=Decimal("2.00")))["odds"], "2.00")

    def test_written_file_is_utf8_lf_without_trailing_newline(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "hokey.json"
            g.write_tips(path, json.loads(ORIGINAL))
            self.assertEqual(path.read_bytes(), ORIGINAL.encode("utf-8"))
            self.assertNotIn(b"\r", path.read_bytes())

    def test_repository_hokey_json_has_original_shape(self):
        data = json.loads((ROOT / "hokey.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        self.assertLessEqual(len(data), 2)
        for item in data:
            self.assertEqual(list(item)[:4], ["league", "match", "tip", "odds"])
            self.assertTrue(set(item) <= {"league", "match", "tip", "odds", "qualified15", "qualified13"})
            self.assertIn(" vs ", item["match"])


class OddsTests(unittest.TestCase):
    def check(self, *odds):
        return g.evaluate_odds(g.over55_odds(odds_response(*odds)))

    def test_boundaries_before_rounding(self):
        self.assertEqual(self.check("1.70", "1.70", "1.70"), (Decimal("1.70"), "vyhovuje"))
        self.assertEqual(self.check("2.00", "2.00", "2.00"), (Decimal("2.00"), "vyhovuje"))
        self.assertEqual(self.check("1.69", "1.70", "2.50")[0], Decimal("1.70"))
        self.assertEqual(self.check("1.40", "2.00", "2.01")[0], Decimal("2.00"))
        self.assertEqual(self.check("1.69", "1.695", "1.70"), (None, "median < 1.70"))
        self.assertEqual(self.check("1.695", "1.695", "1.695"), (None, "median < 1.70"))
        self.assertEqual(self.check("1.69", "1.70")[1], "mene nez 3 bookmakeri")
        self.assertEqual(self.check("1.69", "1.70", "1.70", "1.71"), (Decimal("1.70"), "vyhovuje"))
        self.assertEqual(self.check("1.69", "1.70", "1.70", "1.69"), (None, "median < 1.70"))   # median 1.695
        self.assertEqual(self.check("2.00", "2.01", "2.01", "2.00"), (None, "median > 2.00"))   # median 2.005
        self.assertEqual(self.check("2.004", "2.004", "2.004"), (None, "median > 2.00"))
        self.assertEqual(self.check("2.01", "2.01", "2.01"), (None, "median > 2.00"))

    def test_even_count_median(self):
        self.assertEqual(self.check("1.60", "1.80", "1.90", "2.10")[0], Decimal("1.85"))

    def test_min_three_distinct_bookmakers(self):
        self.assertEqual(self.check("1.80", "1.80"), (None, "mene nez 3 bookmakeri"))
        self.assertEqual(self.check(), (None, "bez kurzu Over 5.5 (bet 52)"))
        same_bookmaker = [{"bookmakers": [{"id": 7, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": o}]}]}
                                          for o in ("1.80", "1.85", "1.90")]}]
        self.assertEqual(g.over55_odds(same_bookmaker), {7: Decimal("1.80")})
        self.assertEqual(g.evaluate_odds(g.over55_odds(same_bookmaker)), (None, "mene nez 3 bookmakeri"))
        split = [{"bookmakers": [{"id": 1, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "1.80"}]}]}]},
                 {"bookmakers": [{"id": 1, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "1.90"}]}]},
                                 {"id": 2, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "1.90"}]}]}]}]
        self.assertEqual(g.over55_odds(split), {1: Decimal("1.80"), 2: Decimal("1.90")})

    def test_only_reg60_bet52_over55(self):
        resp = [{"bookmakers": [
            {"id": 1, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "1.80"}]}]},
            {"id": 2, "bets": [{"id": 4, "values": [{"value": "Over 5.5", "odd": "1.90"}]}]},      # vcetne prodlouzeni
            {"id": 3, "bets": [{"id": 52, "values": [{"value": "Over 5.25", "odd": "1.70"},
                                                     {"value": "Over 5.75", "odd": "1.95"},
                                                     {"value": "Under 5.5", "odd": "1.85"},
                                                     {"value": "Over 6.5", "odd": "2.60"}]}]},
            {"id": 4, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "abc"}]}]},
            {"id": 5, "bets": [{"id": 52, "values": [{"value": "Over 5.5", "odd": "1.00"}]}]},
            {"id": 6, "bets": [{"id": "52", "values": [{"value": "Over 5.5", "odd": "1.85"}]}]},
            {"id": 7, "bets": [{"id": 4, "values": [{"value": "Over 5.5", "odd": "2.40"}]},
                               {"id": 52, "values": [{"value": " Over 5.5 ", "odd": " 1.95 "}]}]},
        ]}]
        self.assertEqual(g.over55_odds(resp), {1: Decimal("1.80"), 7: Decimal("1.95")})

    def test_real_api_hockey_shape(self):
        # Zkraceny tvar skutecne odpovedi /odds?game=428950&bet=52 (Zurich - Bern, 2026-12-18).
        lines = lambda o: [{"value": "Over 5.25", "odd": "1.74"}, {"value": "Over 5.5", "odd": o},
                           {"value": "Under 5.5", "odd": "1.83"}, {"value": "Over 5.75", "odd": "2.06"}]
        resp = [{"league": {"id": 51}, "country": {"name": "Switzerland"}, "game": {"id": 428950},
                 "bookmakers": [{"id": bid, "name": name, "bets": [{"id": 52, "name": "Over/Under (Reg Time)", "values": lines(o)}]}
                                for bid, name, o in ((20, "Marathon", "1.90"), (29, "BetVictor", "1.91"),
                                                     (7, "Pncl", "1.96"), (8, "1xBet", "1.98"))]}]
        odds = g.over55_odds(resp)
        self.assertEqual(odds, {20: Decimal("1.90"), 29: Decimal("1.91"), 7: Decimal("1.96"), 8: Decimal("1.98")})
        med, reason = g.evaluate_odds(odds)
        self.assertEqual((med, reason), (Decimal("1.935"), "vyhovuje"))
        self.assertEqual(g.to_tip({"league": "National League", "home": "Zurich", "away": "Bern", "median": med}),
                         {"league": "National League", "match": "Zurich vs Bern", "tip": "Over 5.5", "odds": "1.94"})


class FilterTests(unittest.TestCase):
    def test_filters(self):
        t = NOW + timedelta(hours=5)
        games = [
            game(1, 10, t),
            game(2, 10, t, status="P1"),
            game(3, 10, t, status="PST"),
            game(4, 10, NOW + timedelta(hours=24, seconds=1)),
            game(5, 10, NOW),
            game(6, 99, t),
            game(7, 10, t, country="Russia"),
            game(8, 10, t, country="Belarus"),
            game(9, 10, t, country="Ukraine"),
            game(10, 10, t, name="SDHL Women"),
            game(11, 10, t, name="J20 Nationell"),
            game(12, 10, t, name="U20 Elit"),
            game(13, 10, t, name="Junior League"),
            game(14, 10, t, name="Spengler Cup"),
            game(15, 10, t, name="Club Friendlies"),
            game(16, 10, t, name="Liga Reserve"),
            game(17, 10, t, week="Play Offs"),
            game(18, 10, t, week="1/4 Final"),
            game(19, 10, t, week="Relegation Qualification"),
            game(20, 10, t, name="Liiga Play-offs"),
            game(21, 10, t, away=""),
            game(22, 10, t, timestamp=None),
            game(23, 0, t),
            game(24, 10, NOW + timedelta(hours=24), home="Djurgarden J"),
            game(25, 10, t, week=None, stage="Play Offs"),
        ]
        stats = {}
        result = g.filter_games(games, {10}, NOW, stats)
        self.assertEqual(list(result), [10])
        self.assertEqual([c["game_id"] for c in result[10]], [1, 24])
        self.assertEqual(result[10][1]["kickoff"], NOW + timedelta(hours=24))
        self.assertEqual(stats, {"postupuje ke kurzum": 2, "stav neni NS": 2, "mimo 24h okno": 2,
                                 "soutez mimo zebricek": 1, "vyloucena zeme": 3, "vyloucena soutez": 8,
                                 "play-off / vyrazovaci kolo": 4, "chybi tymy": 1, "neplatny vykop": 1,
                                 "neplatne ID": 1})

    def test_country_normalisation(self):
        for name in ("Russia", " russia ", "RUSSIA", "Belarus", "Ukraine", "Russian-Federation",
                     "Republic of Belarus"):
            self.assertTrue(g.is_excluded_country(name), name)
        for code in ("RU", "BY", "UA", " ru ", "by"):
            self.assertTrue(g.is_excluded_country("World", code), code)
        for name, code in (("Czech-Republic", "CZ"), ("New-Zealand", "NZ"), ("Kazakhstan", "KZ"), ("Asia", None),
                           ("United-Kingdom", "GB"), ("Sweden", "SE")):
            self.assertFalse(g.is_excluded_country(name, code), name)

    def test_fetch_games_uses_both_utc_dates_and_deduplicates(self):
        calls = []

        class FakeApi:
            def get(self, path, params):
                calls.append((path, params))
                return {"response": [game(1, 10, NOW), game(2, 10, NOW)] if params["date"] == "2026-12-19"
                        else [game(2, 10, NOW), game(3, 10, NOW)]}
        self.assertEqual([x["id"] for x in g.fetch_games(FakeApi(), NOW)], [1, 2, 3])
        self.assertEqual(calls, [("games", {"date": "2026-12-19", "timezone": "UTC"}),
                                 ("games", {"date": "2026-12-20", "timezone": "UTC"})])


def with_country(gm, name, code):
    gm["country"] = {"id": 1, "name": name, "code": code, "flag": None}
    return gm


class ExclusionTests(unittest.TestCase):
    AGE_AND_YOUTH = (
        "J18 Region", "J18 Allsvenskan", "J20 Nationell", "J20 SuperElit", "J-20 Elit", "j20", "U16 SM-sarja",
        "U17 Liga", "U18 Elit", "U20 SM-sarja", "U-20 Elit", "U 20 Top", "U - 20 Elit", "u-18", "U23 League", "Under 20 League",
        "Under-18", "18U AAA", "20-U", "U20-Elit", "World Championship U20", "World Junior Championship",
        "Extraliga juniorů", "Extraliga dorostu", "Extraliga juniorov", "Extraliga dorastu", "Junior League",
        "Juniors", "Jr. A", "Nuorten SM-liiga", "DNL", "WHL", "OHL", "QMJHL", "LHJMQ", "USHL", "NAHL", "BCHL",
        "MHL", "NCAA", "NCAA Division I", "U Sports", "ACHA", "College Hockey", "University League",
        "Youth Olympic Games", "Hockey Academy League", "Ungdom", "Jugend Liga", "Elite Espoirs",
    )
    WOMEN_NAMES = (
        "SDHL", "PWHL", "NWHL", "PHF", "EWHL", "SWHL A", "DEBL", "ZhHL", "Damettan", "Division 1 Dam",
        "Naisten Liiga", "Naiset Mestis", "Women's League", "Elite Women", "Womens Championship",
        "World Championship Women", "Frauen Bundesliga", "Damen Bundesliga", "Dames", "Ladies League",
        "Kvinner", "Kvindeligaen", "Ekstraliga Kobiet", "Extraliga žen", "Extraliga ženy", "Extraliga žien",
        "Ligue Féminine", "IHL Femminile", "Liga Femenina", "Liga Mujeres", "Girls Hockey",
    )
    SENIOR_NAMES = (
        "Extraliga", "Chance Liga", "1. Liga", "2. Liga - East", "Tipsport Liga", "Liiga", "Mestis", "SHL",
        "Hockey Allsvenskan", "HockeyEttan Norra", "Division 1", "DEL", "DEL 2", "Oberliga South",
        "National League", "MySports League", "ICE Hockey League", "Alps Hockey League", "NHL", "AHL", "ECHL",
        "SPHL", "FPHL", "Metal Ligaen", "Fjordkraft-ligaen", "Ligue Magnus", "D1", "Elite League",
        "Championship", "Asia League", "Erste Liga", "Polish Hockey League",
    )

    def test_age_categories_and_youth_leagues_excluded(self):
        for name in self.AGE_AND_YOUTH:
            self.assertTrue(g.is_excluded_league(name), name)

    def test_women_leagues_excluded(self):
        for name in self.WOMEN_NAMES:
            self.assertTrue(g.is_excluded_league(name), name)

    def test_russian_belarusian_league_names_excluded_as_extra_safety(self):
        for name in ("KHL", "VHL", "KHL - Play Offs", "MHL"):
            self.assertTrue(g.is_excluded_league(name), name)

    def test_senior_men_leagues_not_excluded(self):
        for name in self.SENIOR_NAMES:
            self.assertFalse(g.is_excluded_league(name), name)

    def test_youth_and_women_teams(self):
        for name in ("Frolunda J20", "Lulea Dam", "Sparta U20", "Kometa Women", "HV71 J18", "Djurgarden Damer",
                     "Brynäs U-18", "Linkoping Ladies"):
            self.assertTrue(g.is_youth_or_women_team(name), name)
        for name in ("Frölunda", "Lulea", "Djurgarden J", "HC Dukla Jihlava", "Amsterdam Tigers", "JYP",
                     "HC Kometa Brno", "Rögle BK", "EHC Biel-Bienne", "Team 21", "HK 32 Liptovsky Mikulas"):
            self.assertFalse(g.is_youth_or_women_team(name), name)

    def test_filter_excludes_youth_women_by_league_and_team(self):
        t = NOW + timedelta(hours=5)
        games = [
            game(1, 10, t, name="Extraliga"),
            game(2, 10, t, name="J20 Nationell"),
            game(3, 10, t, name="U-20 Elit"),
            game(4, 10, t, name="J18 Region"),
            game(5, 10, t, name="SDHL"),
            game(6, 10, t, name="Extraliga žen"),
            game(7, 10, t, name="Extraliga", home="Frolunda J20"),
            game(8, 10, t, name="Extraliga", away="Lulea Dam"),
            game(9, 10, t, name="Extraliga", home="Sparta U 20"),
        ]
        stats = {}
        result = g.filter_games(games, {10}, NOW, stats)
        self.assertEqual([c["game_id"] for c in result[10]], [1])
        self.assertEqual(stats, {"postupuje ke kurzum": 1, "vyloucena soutez": 5, "zenske / mladeznicke tymy": 3})

    def test_russia_belarus_excluded_by_country_not_league_name(self):
        t = NOW + timedelta(hours=5)
        games = [
            with_country(game(1, 10, t, name="Extraliga"), "Russia", "RU"),
            with_country(game(2, 10, t, name="Extraleague"), "Belarus", "BY"),
            with_country(game(3, 10, t, name="Championship"), "Russian-Federation", None),
            with_country(game(4, 10, t, name="Championship"), "", "RU"),
            with_country(game(5, 10, t, name="Championship"), "Republic-of-Belarus", None),
            with_country(game(6, 10, t, name="Liga"), "Ukraine", "UA"),
            with_country(game(7, 10, t, name="Championship"), "Kazakhstan", "KZ"),
            with_country(game(8, 10, t, name="Extraliga"), "Czech-Republic", "CZ"),
        ]
        stats = {}
        result = g.filter_games(games, {10}, NOW, stats)
        self.assertEqual([c["game_id"] for c in result[10]], [7, 8])
        self.assertEqual(stats, {"postupuje ke kurzum": 2, "vyloucena zeme": 6})

    def test_ranking_rows_excluded_by_country_or_youth_women_name(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            path.write_text(json.dumps({"leagues": [
                dict(league(1, 90), country="Russia", league="Liga"),
                dict(league(2, 90), country="Belarus", league="Extraleague"),
                dict(league(3, 90), country="Sweden", league="J20 Nationell"),
                dict(league(4, 90), country="Sweden", league="SDHL"),
                dict(league(5, 90), country="Czech-Republic", league="Extraliga juniorů"),
                dict(league(6, 50), country="Sweden", league="SHL")]}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual([l["league_id"] for l in g.load_ranking(path)], [6])


class SelectionTests(unittest.TestCase):
    def run_select(self, ranking, by_league, odds_by_game, scorer=None, tally=None):
        calls = []

        def fetch(gid):
            calls.append(gid)
            return g.over55_odds(odds_response(*odds_by_game.get(gid, [])))
        self.scored = []
        self.lines = []
        picks = g.select(ranking, by_league, fetch, {}, log=self.lines.append, scorer=scorer or passing_scorer(self.scored),
                         tally=tally)
        g.assert_picks(picks)
        return picks, calls

    def cand(self, gid, league_id, hours):
        return {"game_id": gid, "league_id": league_id, "league": f"L{league_id}", "country": "C",
                "round": "", "home": "H", "away": "A", "kickoff": NOW + timedelta(hours=hours)}

    def test_two_picks_ranking_order_one_per_league_stop_after_two(self):
        ranking = [league(1, 80), league(2, 70), league(3, 60)]
        by_league = {1: [self.cand(11, 1, 2), self.cand(12, 1, 3), self.cand(13, 1, 1)],
                     2: [self.cand(21, 2, 2)], 3: [self.cand(31, 3, 2)]}
        odds = {11: ["1.90"] * 3, 12: ["1.95"] * 3, 13: ["1.80"] * 3, 21: ["1.75"] * 3, 31: ["1.99"] * 3}
        picks, calls = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["game_id"] for p in picks], [12, 21])  # shoda OVER SCORE -> nejvyssi median
        self.assertEqual([p["position"] for p in picks], [1, 2])
        self.assertEqual(calls, [13, 11, 12, 21])                    # 3. soutez uz se nedotazuje
        self.assertEqual(self.scored, [(1, [13, 11, 12]), (2, [21])])  # i jediny vyhovujici zapas se hodnoti

    def test_highest_over_score_beats_highest_odds(self):
        ranking = [league(1, 30)]                                    # min. 34 -> 40.000001 vyhovuje
        by_league = {1: [self.cand(11, 1, 1), self.cand(12, 1, 2), self.cand(13, 1, 3)]}
        odds = {11: ["1.99"] * 3, 12: ["1.71"] * 3, 13: ["1.80", "1.80"]}

        def scorer(lg, cands):
            self.seen = [c["game_id"] for c in cands]
            return [dict(over_score.compute(6, 0.8, None, None, None, [], [], 0), key=key, score=key / 1e6)
                    for key in (40_000_000 if c["game_id"] == 11 else 40_000_001 for c in cands)]
        picks, _ = self.run_select(ranking, by_league, odds, scorer)
        self.assertEqual(self.seen, [11, 12])
        self.assertEqual(picks[0]["game_id"], 12)
        self.assertEqual(g.to_tip(picks[0])["odds"], "1.71")

    def test_highest_median_tie_earlier_kickoff_then_lower_id(self):
        ranking = [league(1, 80)]
        by_league = {1: [self.cand(15, 1, 3), self.cand(14, 1, 3), self.cand(13, 1, 2), self.cand(12, 1, 1)]}
        odds = {15: ["1.90"] * 3, 14: ["1.90"] * 3, 13: ["1.90"] * 3, 12: ["1.85"] * 3}
        picks, _ = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["game_id"] for p in picks], [13])
        by_league = {1: [self.cand(15, 1, 3), self.cand(14, 1, 3)]}
        picks, _ = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["game_id"] for p in picks], [14])

    def test_max_one_game_per_league(self):
        ranking = [league(1, 80), league(2, 70)]
        by_league = {1: [self.cand(11, 1, 1), self.cand(12, 1, 2), self.cand(13, 1, 3)]}
        picks, _ = self.run_select(ranking, by_league, {11: ["1.80"] * 3, 12: ["1.85"] * 3, 13: ["1.90"] * 3})
        self.assertEqual([p["game_id"] for p in picks], [13])

    def test_one_pick_without_relaxing(self):
        ranking = [league(1, 80), league(2, 70), league(3, 60), league(4, 50)]
        by_league = {1: [self.cand(11, 1, 2)], 2: [self.cand(21, 2, 2)], 3: [self.cand(31, 3, 2)], 4: [self.cand(41, 4, 2)]}
        odds = {11: ["2.20"] * 3, 21: ["1.80", "1.80"], 31: ["1.80"] * 3, 41: ["1.69", "1.695", "1.70"]}
        picks, calls = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["game_id"] for p in picks], [31])
        self.assertEqual(calls, [11, 21, 31, 41])

    def test_no_pick(self):
        picks, _ = self.run_select([league(1, 80)], {1: [self.cand(11, 1, 2)]}, {11: ["1.50"] * 5})
        self.assertEqual(picks, [])
        self.assertEqual(self.scored, [])                            # 0 vyhovujicich -> zadna historie
        picks, calls = self.run_select([league(1, 80)], {}, {})
        self.assertEqual((picks, calls), ([], []))

    def threshold_case(self):
        """Soutez 1 (84 %, min. 88), 2 (38 %, min. 42), 3 (60 %, min. 64), 4 (35 %, min. 39)."""
        ranking = [league(1, 84), league(2, 38), league(3, 60), league(4, 35)]
        by_league = {1: [self.cand(11, 1, 2)], 2: [self.cand(21, 2, 2), self.cand(22, 2, 3)],
                     3: [self.cand(31, 3, 2), self.cand(32, 3, 3)], 4: [self.cand(41, 4, 2)]}
        odds = {11: ["1.95"] * 3, 21: ["1.99"] * 3, 22: ["1.75"] * 3, 31: ["1.80"] * 3, 32: ["1.90"] * 3, 41: ["1.85"] * 3}
        return ranking, by_league, odds

    def test_threshold_skip_and_continue_with_next_league(self):
        ranking, by_league, odds = self.threshold_case()
        tally, scored = over_score.new_tally(), []
        scores = {11: 87.999, 21: 41.0, 22: 42.0, 31: 63.9999995, 32: 50.0, 41: 39.0}
        picks, _ = self.run_select(ranking, by_league, odds, score_map(scores, scored), tally)
        self.assertEqual([p["game_id"] for p in picks], [22, 41])   # 42.0 = hranice (vcetne), 39.0 = hranice
        self.assertEqual(scored, [(1, [11]), (2, [21, 22]), (3, [31, 32]), (4, [41])])
        self.assertEqual(tally, {"leagues": 4, "candidates": 6, "passed": 2, "skipped": 2, "picked": 2})
        log = "\n".join(self.lines)
        self.assertIn("SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 87.9990 (H - A) < pozadovane 88.0000", log)
        self.assertIn("< pozadovane 64.0000", log)                  # 63.9999995 nezaokrouhlene nevyhovuje

    def test_threshold_underfill_without_relaxation(self):
        ranking, by_league, odds = self.threshold_case()
        picks, calls = self.run_select(ranking, by_league, odds, score_map({11: 80.0, 21: 41.9, 22: 30.0, 31: 70.0,
                                                                              32: 60.0, 41: 38.0}))
        self.assertEqual([p["game_id"] for p in picks], [31])
        self.assertEqual(calls, [11, 21, 22, 31, 32, 41])
        picks, _ = self.run_select(ranking, by_league, odds, passing_scorer(margin=-0.001))
        self.assertEqual(picks, [])

    def test_required_above_100_never_passes(self):
        picks, _ = self.run_select([league(1, 97)], {1: [self.cand(11, 1, 2)]}, {11: ["1.90"] * 3}, score_map({11: 100.0}))
        self.assertEqual(picks, [])
        self.assertIn("pozadovane min. OVER SCORE 101.0000", "\n".join(self.lines))

    def test_assert_picks_rejects_same_league(self):
        p = {"league_id": 1, "game_id": 1, "median": Decimal("1.80"), "bookmakers": 3}
        with self.assertRaises(ValueError):
            g.assert_picks([p, dict(p, game_id=2)])


class RankingTests(unittest.TestCase):
    def test_order_exact_fraction_then_played_then_id(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            path.write_text(json.dumps({"leagues": [
                league(5, 50, 100), league(4, 105, 135), league(3, 105, 135), league(2, 21, 30),
                league(1, 66, 100), league(6, 67, 100), league(7, 20, 29),
                dict(league(8, 99, 100), country="Russia"), dict(league(9, 99, 100), league="KHL Play Offs")]}),
                encoding="utf-8")
            self.assertEqual([l["league_id"] for l in g.load_ranking(path)], [3, 4, 2, 6, 1, 5])
            # stejny podil 50 %: vic historickych zapasu ma prednost pred nizsim league ID
            path.write_text(json.dumps({"leagues": [league(11, 30, 60), league(12, 60, 120), league(13, 30, 60)]}),
                            encoding="utf-8")
            self.assertEqual([l["league_id"] for l in g.load_ranking(path)], [12, 11, 13])

    def test_duplicate_or_invalid_rows_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            path.write_text(json.dumps({"leagues": [league(1, 50), league(1, 60)]}), encoding="utf-8")
            self.assertRaises(ValueError, g.load_ranking, path)
            path.write_text(json.dumps({"leagues": [league(1, 101, 100)]}), encoding="utf-8")
            self.assertRaises(ValueError, g.load_ranking, path)

    def test_repository_ranking_is_the_frozen_46_league_reg60_ranking(self):
        doc = json.loads(g.RANKING_FILE.read_text(encoding="utf-8"))
        self.assertEqual(g.RANKING_FILE, ROOT / "acca" / "hockey_league_ranking.json")
        self.assertEqual(doc["source"], "hockey-over55-reg60-all-leagues.csv")
        self.assertEqual(doc["source_sha256"], "029914277d52f2da1fe8e4e33b986009dd101541afd5ee6b25fd58696adc4a71")
        ranking = g.load_ranking()
        self.assertEqual(len(ranking), 46)
        self.assertEqual([l["rank"] for l in ranking], list(range(1, 47)))   # poradi = historicka golovost
        self.assertEqual([l["league_id"] for l in ranking[:3]], [64, 29, 92])  # AIHL, NZIHL, SK 2. Liga
        self.assertEqual(ranking[-1]["league_id"], 47)                          # SHL
        for a, b in zip(ranking, ranking[1:]):
            self.assertGreaterEqual(a["over"] * b["played"], b["over"] * a["played"])
        for l in ranking:
            self.assertGreaterEqual(l["played"], 30)
            self.assertFalse(g.is_excluded_country(l["country"]), l)
            self.assertFalse(g.is_excluded_league(l["league"]), l)
            self.assertFalse(g.is_youth_or_women_team(l["league"]), l)

    def test_audit_all_46_ranking_leagues_are_senior_and_not_ru_by(self):
        # audit zdrojoveho CSV (sloupec "Kod zeme"): zadne RU / BY / UA, zadna zenska ani mladeznicka soutez
        doc = json.loads(g.RANKING_FILE.read_text(encoding="utf-8"))
        leagues = doc["leagues"]
        self.assertEqual(len(leagues), 46)
        countries = {l["country"] for l in leagues}
        self.assertEqual(countries, {
            "Australia", "New-Zealand", "Slovakia", "Spain", "USA", "Germany", "Czech-Republic", "Italy", "Finland",
            "Canada", "Slovenia", "Romania", "Asia", "Latvia", "Austria", "Norway", "Hungary", "Switzerland",
            "Poland", "Kazakhstan", "Sweden", "France", "United-Kingdom", "Denmark"})
        for l in leagues:
            self.assertNotIn(g.norm_country(l["country"]), {"russia", "belarus", "ukraine"}, l)
            self.assertFalse(g.is_excluded_league(l["league"]), l)
        self.assertEqual(len(g.load_ranking()), 46)   # nove filtry neodstranily zadnou soutez zebricku


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]
        self.sleeps = []

        def sleep(s):
            self.sleeps.append(round(s, 3))
            self.clock[0] += s
        patches = [mock.patch.object(g.time, "sleep", sleep),
                   mock.patch.object(g.time, "monotonic", lambda: self.clock[0])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def response(self, body, headers=None):
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps(body).encode("utf-8")
        resp.headers = headers or {}
        return resp

    def test_rate_limiter_spacing_and_key_only_in_header(self):
        seen = []

        def urlopen(request, timeout):
            seen.append((request.full_url, request.get_header("X-apisports-key")))
            return self.response({"errors": [], "response": []},
                                 {"x-ratelimit-requests-remaining": "7000", "x-ratelimit-requests-limit": "7500"})
        api = g.Api("SECRET")
        with mock.patch.object(g.urllib.request, "urlopen", urlopen):
            for _ in range(3):
                api.get("odds", {"game": 1, "bet": 52})
        self.assertEqual(self.sleeps, [g.MIN_INTERVAL, g.MIN_INTERVAL])
        self.assertEqual(seen[0], ("https://v1.hockey.api-sports.io/odds?game=1&bet=52", "SECRET"))
        self.assertNotIn("SECRET", seen[0][0])
        self.assertEqual((api.count, api.remaining_day, api.limit_day), (3, 7000, 7500))
        self.assertLessEqual(60 / g.MIN_INTERVAL, 240)

    def test_http_500_retries_then_error(self):
        def urlopen(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 500, "err", {}, io.BytesIO())
        api = g.Api("k")
        with mock.patch.object(g.urllib.request, "urlopen", urlopen):
            with self.assertRaisesRegex(g.ApiError, r"HTTP 500 \(po 3 pokusech\)"):
                api.get("games", {"date": "2026-12-19"})
        self.assertEqual(api.count, 3)

    def test_http_403_and_body_errors_are_technical_errors(self):
        api = g.Api("k")
        with mock.patch.object(g.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO())):
            self.assertRaisesRegex(g.ApiError, "HTTP 403", api.get, "games", {})
        for body in ({"errors": {"token": "Error/Missing application key"}, "response": []},
                     {"errors": {"requests": "You have reached the request limit for the day"}, "response": []},
                     {"errors": [], "response": None}, ["x"]):
            with mock.patch.object(g.urllib.request, "urlopen", return_value=self.response(body)):
                self.assertRaises(g.ApiError, api.get, "games", {})

    def test_ratelimit_body_error_is_retried(self):
        bodies = [{"errors": {"rateLimit": "Too many requests"}, "response": []}, {"errors": [], "response": [1]}]
        api = g.Api("k")
        with mock.patch.object(g.urllib.request, "urlopen", side_effect=[self.response(b) for b in bodies]):
            self.assertEqual(api.get("games", {})["response"], [1])
        self.assertIn(5, self.sleeps)

    def test_request_cap(self):
        api = g.Api("k")
        api.count = g.MAX_REQUESTS
        self.assertRaisesRegex(g.ApiError, "limit", api.get, "games", {})


class MainTests(unittest.TestCase):
    """End-to-end beh main() s falesnym API (bez site) nad skutecnym zebrickem."""

    def run_main(self, handler, existing=ORIGINAL, argv=(), env=None):
        with tempfile.TemporaryDirectory() as d:
            tips = Path(d) / "hokey.json"
            tips.write_bytes(existing.encode("utf-8"))
            calls = []

            class FakeApi(g.Api):
                def get(self, path, params):
                    self.count += 1
                    calls.append((path, dict(params)))
                    return handler(path, params)

            environ = {"API_HOCKEY_KEY": "test", "DRY_RUN": ""}
            environ.update(env or {})
            out = io.StringIO()
            with mock.patch.object(g, "TIPS_FILE", tips), mock.patch.object(g, "Api", FakeApi), \
                    mock.patch.dict("os.environ", environ), mock.patch("sys.stdout", out):
                code = g.main(list(argv))
            return code, tips.read_bytes().decode("utf-8"), calls, out.getvalue()

    @staticmethod
    def schedule(odds_by_game, games, seasons=None, h2h=None):
        def handler(path, params):
            if path == "games" and "date" in params:
                return {"errors": [], "response": games if params["date"] == min(
                    datetime.fromtimestamp(x["timestamp"], timezone.utc).date().isoformat() for x in games) else []}
            if path == "games":
                return {"errors": [], "response": (seasons or {}).get((params["league"], params["season"]), [])}
            if path == "games/h2h":
                return {"errors": [], "response": (h2h or {}).get(params["h2h"], [])}
            return {"errors": [], "response": odds_response(*odds_by_game.get(params["game"], []))}
        return handler

    @staticmethod
    def history(calls):
        return [c for c in calls if c[0] == "games/h2h" or (c[0] == "games" and "league" in c[1])]

    def reg60_setup(self):
        """2. Liga (#3, vysoka golovost) i Extraliga (#45, nizka): 2 vyhovujici zapasy, par s golovejsi
        historii REG60 ma nizsi kurz. Par A/B a Kometa/Sparta hraje v historii prodlouzeni (REG60 2:2)."""
        now = datetime.now(timezone.utc).replace(microsecond=0)
        t = now + timedelta(minutes=30)
        games = [
            game(1, 47, t, name="SHL", country="Sweden", home="Lulea", away="Frolunda"),
            game(2, 64, t, name="AIHL", country="Australia", home="Perth", away="Sydney"),
            game(3, 92, t, name="2. Liga", country="Slovakia", teams=teams(31, "A", 32, "B")),
            game(4, 92, t, name="2. Liga", country="Slovakia", teams=teams(33, "C", 34, "D")),
            game(5, 10, t, name="Extraliga", country="Czech-Republic", teams=teams(51, "Kometa", 52, "Sparta")),
            game(7, 10, t + timedelta(minutes=30), name="Extraliga", country="Czech-Republic",
                 teams=teams(53, "Plzen", 54, "Brno")),
        ]
        odds = {3: ["1.95"] * 3, 4: ["1.75"] * 3, 5: ["1.99"] * 3, 7: ["1.71"] * 3}
        seasons = {}
        for lid, under, over, base in ((92, (31, 32), (33, 34), 9000), (10, (51, 52), (53, 54), 9500)):
            hist = []
            for i in range(5):
                ts = now - timedelta(days=4 * (i + 1))
                # "under" par: REG60 5 golu (Under 5.5), s prodlouzenim / najezdy 6 golu (Over by bylo chybne)
                hist += [finished(base + i, lid, ts, under[0], 99, ["2-1", "1-1", "0-0"], status="AOT"),
                         finished(base + 10 + i, lid, ts, 99, under[1], ["1-1", "1-1", "0-1"], status="AP"),
                         finished(base + 20 + i, lid, ts, over[0], 99, ["3-1", "2-1", "1-1"]),
                         finished(base + 30 + i, lid, ts, 99, over[1], ["1-3", "1-2", "1-1"])]
            seasons[(lid, 2026)] = hist
        return games, odds, seasons

    @staticmethod
    def over_seasons(*league_ids):
        """Tym 1 (domaci) 5 domacich a tym 2 (host) 5 venkovnich zapasu s 9 goly REG60 v kazde soutezi."""
        now = datetime.now(timezone.utc).replace(microsecond=0)
        seasons = {}
        for n, lid in enumerate(league_ids):
            hist = []
            for i in range(5):
                ts = now - timedelta(days=4 * (i + 1))
                hist += [finished(20000 + 100 * n + i, lid, ts, 1, 99, ["3-1", "2-1", "1-1"]),
                         finished(20000 + 100 * n + 10 + i, lid, ts, 99, 2, ["1-3", "1-2", "1-1"])]
            seasons[(lid, 2026)] = hist
        return seasons

    def games(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        t = now + timedelta(minutes=30)
        return [
            game(1, 47, t, name="SHL", country="Sweden", home="Lulea", away="Frolunda"),         # #46
            game(2, 64, t, name="AIHL", country="Australia", home="Perth", away="Sydney"),       # #1 bez kurzu v pasmu
            game(3, 92, t, name="2. Liga", country="Slovakia", home="A", away="B"),              # #3
            game(4, 92, t, name="2. Liga", country="Slovakia", home="C", away="D"),
            game(5, 10, t, name="Extraliga", country="Czech-Republic", home="Kometa", away="Sparta"),  # #45
            game(6, 46, t, name="LNHH", country="Spain", home="Jaca", away="Puigcerda"),       # #4 2 bookmakeri
        ]

    def test_two_tips_written_in_original_contract(self):
        odds = {1: ["1.90"] * 3, 2: ["2.10"] * 4, 3: ["1.75"] * 3, 4: ["1.72", "1.95", "1.95"],
                5: ["1.80"] * 3, 6: ["1.80"] * 2}
        code, text, calls, out = self.run_main(self.schedule(odds, self.games(), self.over_seasons(92, 10)))
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(text), [
            {"league": "2. Liga", "match": "C vs D", "tip": "Over 5.5", "odds": "1.95"},
            {"league": "Extraliga", "match": "Kometa vs Sparta", "tip": "Over 5.5", "odds": "1.80"}])
        self.assertEqual(text, g.dumps_tips(json.loads(text)))
        self.assertEqual([c for c in calls if c[0] == "odds"],
                         [("odds", {"game": gid, "bet": 52}) for gid in (2, 3, 4, 6, 5)])
        self.assertNotIn("test", out)
        # 2. Liga: 2 vyhovujici se stejnymi tymy (shoda skore) -> vyssi median; H2H stejne dvojice jen jednou;
        # Extraliga: jediny vyhovujici zapas se take hodnoti (historie + H2H)
        self.assertEqual(self.history(calls), [("games", {"league": 92, "season": 2026}), ("games/h2h", {"h2h": "1-2"}),
                                               ("games", {"league": 10, "season": 2026}), ("games/h2h", {"h2h": "1-2"})])
        self.assertIn("pozadovane min. OVER SCORE 88.0000", out)
        self.assertIn("pozadovane min. OVER SCORE 42.1215", out)
        self.assertIn("OVER SCORE souhrn: hodnocenych soutezi 2 | hodnocenych kandidatu 3 (PASS 3, SKIP 0) | "
                      "preskocenych soutezi 0 | vybranych zapasu 2 | dodatecnych API pozadavku na OVER SCORE 4", out)

    def test_over_score_reg60_in_high_and_low_league(self):
        games, odds, seasons = self.reg60_setup()
        code, text, calls, out = self.run_main(self.schedule(odds, games, seasons))
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(text), [
            {"league": "2. Liga", "match": "C vs D", "tip": "Over 5.5", "odds": "1.75"},
            {"league": "Extraliga", "match": "Plzen vs Brno", "tip": "Over 5.5", "odds": "1.71"}])
        self.assertEqual(text, g.dumps_tips(json.loads(text)))
        self.assertEqual(self.history(calls), [
            ("games", {"league": 92, "season": 2026}),
            ("games/h2h", {"h2h": "31-32"}), ("games/h2h", {"h2h": "33-34"}),
            ("games", {"league": 10, "season": 2026}),
            ("games/h2h", {"h2h": "51-52"}), ("games/h2h", {"h2h": "53-54"})])
        self.assertIn("vybran nejvyssi OVER SCORE", out)
        self.assertRegex(out, r"A - B \| median 1\.95 \| M1 doma/venku 0\.00 .*\| SKIP \| nevybran")      # REG60 5 golu
        self.assertRegex(out, r"C - D \| median 1\.75 \| M1 doma/venku 100\.00 .*\| PASS \| VYBRAN")
        self.assertRegex(out, r"Plzen - Brno \| median 1\.71 \| .*\| PASS \| VYBRAN")
        self.assertIn("preskocenych soutezi 0 | vybranych zapasu 2 | dodatecnych API pozadavku na OVER SCORE 6", out)

    def test_single_candidate_reg60_threshold(self):
        """Jediny vyhovujici zapas se hodnoti: C-D splni min. 88 a je vybran; Kometa-Sparta ma REG60 5 golu
        (s prodlouzenim by byl Over) -> pod min. 42.12 -> Extraliga preskocena, SHL bez kurzu -> 1 tip."""
        games, odds, seasons = self.reg60_setup()
        odds.update({3: ["2.01"] * 3, 7: ["1.71", "1.71"]})
        code, text, calls, out = self.run_main(self.schedule(odds, games, seasons))
        self.assertEqual(code, 0, out)
        self.assertEqual([t["match"] for t in json.loads(text)], ["C vs D"])
        self.assertEqual(self.history(calls), [("games", {"league": 92, "season": 2026}), ("games/h2h", {"h2h": "33-34"}),
                                               ("games", {"league": 10, "season": 2026}), ("games/h2h", {"h2h": "51-52"})])
        self.assertRegex(out, r"Kometa - Sparta \| median 1\.99 \| M1 doma/venku 0\.00 \(5\+5\) .*\| SKIP \| nevybran")
        self.assertIn("-> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE", out)
        self.assertIn("(Kometa - Sparta) < pozadovane 42.1215 (golovost 38.1215 % + 4.0 b.)", out)
        self.assertIn("Vybrano 1/2", out)
        self.assertIn("preskocenych soutezi 1 | vybranych zapasu 1", out)

    def test_history_error_or_invalid_response_keeps_hokey_json(self):
        games, odds, seasons = self.reg60_setup()
        ok = self.schedule(odds, games, seasons)

        def fail_h2h(path, params):
            if path == "games/h2h":
                raise g.ApiError("/games/h2h: HTTP 500 (po 3 pokusech)")
            return ok(path, params)

        def invalid_season(path, params):
            if path == "games" and "league" in params:
                return {"errors": [], "response": None}
            return ok(path, params)

        for handler in (fail_h2h, invalid_season):
            code, text, _, out = self.run_main(handler)
            self.assertEqual((code, text), (1, ORIGINAL))
            self.assertIn("TECHNICKA CHYBA", out)

    def test_one_tip(self):
        code, text, _, out = self.run_main(self.schedule({1: ["1.70", "1.70", "1.70"]}, self.games(), self.over_seasons(47)))
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(text), [{"league": "SHL", "match": "Lulea vs Frolunda", "tip": "Over 5.5", "odds": "1.70"}])

    def test_missing_history_never_passes_threshold(self):
        """Bez historie = neutralni 100 * p0 < p0 + 4 -> soutez preskocena, hokey.json = []."""
        code, text, calls, out = self.run_main(self.schedule({1: ["1.70", "1.70", "1.70"]}, self.games()))
        self.assertEqual((code, text), (0, "[]"), out)
        self.assertIn(("games", {"league": 47, "season": 2025}), self.history(calls))
        self.assertIn("< pozadovane 39.0318 (golovost 35.0318 % + 4.0 b.)", out)

    def test_no_tip_writes_empty_array(self):
        code, text, _, out = self.run_main(self.schedule({}, self.games()))
        self.assertEqual((code, text), (0, "[]"), out)

    def test_no_games_at_all_is_valid_empty_selection(self):
        code, text, calls, out = self.run_main(lambda path, params: {"errors": [], "response": []})
        self.assertEqual((code, text), (0, "[]"), out)
        self.assertEqual([c[0] for c in calls], ["games", "games"])

    def test_dry_run_does_not_write(self):
        code, text, _, out = self.run_main(self.schedule({1: ["1.80"] * 3}, self.games()), argv=["--dry-run"])
        self.assertEqual((code, text), (0, ORIGINAL))
        self.assertIn("DRY-RUN", out)
        code, text, _, _ = self.run_main(self.schedule({1: ["1.80"] * 3}, self.games()), env={"DRY_RUN": "1"})
        self.assertEqual((code, text), (0, ORIGINAL))

    def test_technical_error_keeps_hokey_json_unchanged(self):
        def fail_games(path, params):
            raise g.ApiError("/games: HTTP 500 (po 3 pokusech)")
        games = self.games()

        def fail_odds(path, params):
            if path == "games":
                return {"errors": [], "response": games}
            if params["game"] == 3:
                raise g.ApiError("/odds: URLError (po 3 pokusech)")
            return {"errors": [], "response": odds_response("1.80", "1.80", "1.80")}

        for handler in (fail_games, fail_odds):
            for existing in (ORIGINAL, ORIGINAL_EMPTY):
                code, text, _, out = self.run_main(handler, existing=existing)
                self.assertEqual(code, 1)
                self.assertEqual(text, existing)
                self.assertIn("TECHNICKA CHYBA", out)

    def test_missing_key_is_technical_error(self):
        code, text, calls, out = self.run_main(lambda *_: self.fail("API se nema volat"), env={"API_HOCKEY_KEY": " "})
        self.assertEqual((code, text, calls), (1, ORIGINAL, []))
        self.assertIn("chybi promenna API_HOCKEY_KEY", out)


class WorkflowTests(unittest.TestCase):
    def test_update_tips_workflow(self):
        wf = (ROOT / ".github" / "workflows" / "update-tips.yml").read_text(encoding="utf-8")
        self.assertRegex(wf, r"cron: '0 7 \* \* \*'")
        self.assertEqual(len(re.findall(r"cron:", wf)), 1)
        self.assertIn("API_HOCKEY_KEY: ${{ secrets.API_HOCKEY_KEY }}", wf)
        self.assertIn("python -m unittest discover -s pho -p 'test_*.py' -v", wf)
        self.assertIn("python pho/generate_tips.py", wf)
        self.assertIn("git add hokey.json", wf)
        self.assertNotIn("git add -A", wf)
        self.assertNotIn("scripts/generate_tips.py", wf)


if __name__ == "__main__":
    unittest.main()
