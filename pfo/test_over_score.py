"""Testy sdileneho OVER SCORE (over_score.py) - matematika, parsovani 90 min / REG60,
chybejici data, cache jednoho behu, technicke chyby API a rozhodovani pri shode.
Spousti je PFO CI: python -m unittest discover -s pfo -p 'test_*.py' -v"""
import json
import math
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import over_score as o  # noqa: E402

VECTORS = json.loads((ROOT / "over_score_vectors.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
NOW_TS = int(NOW.timestamp())
DAY = 86400


def T(lam, k):
    """Nezavisly vypocet P(Poisson(lam) >= k) pro kontrolu."""
    return 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k))


def rec(i, ts, season, home, away, hg, ag, league=100):
    return {"id": i, "ts": ts, "league": league, "season": season, "home": home, "away": away, "hg": hg, "ag": ag}


def football(fid, ts, league, season, home, away, hg, ag, status="FT", rnd="Regular Season - 5", extratime=None):
    return {"fixture": {"id": fid, "timestamp": ts, "status": {"short": status}},
            "league": {"id": league, "season": season, "round": rnd},
            "teams": {"home": {"id": home}, "away": {"id": away}},
            "goals": {"home": hg + (extratime or (0, 0))[0], "away": ag + (extratime or (0, 0))[1]},
            "score": {"fulltime": {"home": hg, "away": ag}, "extratime": {"home": None, "away": None}}}


def hockey(gid, ts, league, season, home, away, periods, scores, status="FT", stage="Regular Season"):
    p = dict(zip(("first", "second", "third"), periods)) if periods else {}
    return {"id": gid, "timestamp": ts, "status": {"short": status}, "stage": stage, "week": None,
            "league": {"id": league, "season": season}, "teams": {"home": {"id": home}, "away": {"id": away}},
            "periods": dict(p, overtime=None, penalties=None), "scores": {"home": scores[0], "away": scores[1]}}


class MathTests(unittest.TestCase):
    def test_weights(self):
        self.assertEqual([w for _, w in o.WEIGHTS], [0.30, 0.25, 0.20, 0.15, 0.10])
        self.assertAlmostEqual(sum(w for _, w in o.WEIGHTS), 1.0, places=12)
        self.assertEqual(o.SAMPLE, 5)
        self.assertEqual((o.FOOTBALL["over_goals"], o.HOCKEY["over_goals"]), (3, 6))

    def test_poisson_over(self):
        for lam, k in ((0.5, 3), (2.6, 3), (3.2, 3), (5.9, 6), (7.5, 6)):
            self.assertAlmostEqual(o.poisson_over(lam, k), T(lam, k), places=12)
        self.assertEqual(o.poisson_over(0, 3), 0.0)
        self.assertAlmostEqual(o.poisson_over(3.2, 3), 1 - 9.32 * math.exp(-3.2), places=12)

    def test_neutral_goals_is_inverse(self):
        for p0, k in ((0.35, 3), (0.6, 3), (0.85, 3), (0.3, 6), (0.55, 6), (0.9221, 6)):
            lam0 = o.neutral_goals(p0, k)
            self.assertAlmostEqual(o.poisson_over(lam0, k), p0, places=12)
        # fotbal: liga s 50 % Over 2.5 ~ 2.674 golu/zapas; hokej: 55 % Over 5.5 REG60 ~ 5.973 golu/zapas
        self.assertAlmostEqual(o.neutral_goals(0.5, 3), 2.67406, places=4)
        self.assertAlmostEqual(o.neutral_goals(0.55, 6), 5.97316, places=4)

    def test_shrink_and_score_key(self):
        self.assertEqual(o.shrink(3, 5, 0.6), 0.6)
        self.assertAlmostEqual(o.shrink(1, 2, 0.6), (1 + 3 * 0.6) / 5)
        self.assertEqual(o.shrink(7, 10, 0.1), 0.7)               # vic nez 5 zapasu (sezona) = cisty prumer
        self.assertAlmostEqual(o.shrink(0, 0, 0.42), 0.42, places=12)
        self.assertEqual(o.score_key(61.6859004), 61685900)
        self.assertEqual(o.score_key(50.0000004), o.score_key(49.9999996))   # rozdil pod 1e-6 = shoda


class ComputeTests(unittest.TestCase):
    """Rucne spocitany priklad (stejny jako prvni vektor a OVER_SCORE.md)."""

    def setUp(self):
        self.case = VECTORS["compute"][0]
        c = self.case
        self.r = o.compute(c["k"], c["p0"], c["home"], c["away"], c["season"], c["matches"], c["h2h"], c["now"])

    def test_all_five_metrics_by_hand(self):
        p0, lam0 = 0.6, o.neutral_goals(0.6, 3)
        m = self.r["metrics"]
        # M1: domaci doma (5 zapasu S+S-1: O,U,O,O,U = 3/5), host venku (4 zapasy: U,O,O,O = 3 + 1 neutralni)
        self.assertAlmostEqual(m["venue"], 100 * (3 / 5 + (3 + 0.6) / 5) / 2, places=9)
        self.assertAlmostEqual(m["venue"], 66.0, places=9)
        # M2: poslednich 5 bez ohledu na prostredi - domaci 3+2+0+4+4 = 13, host 1+4+5+3+6 = 19 golu
        self.assertAlmostEqual(m["form"], 100 * T((13 / 5 + 19 / 5) / 2, 3), places=9)
        # M3: jen sezona S - domaci 3/5, host 2/3 + 2 neutralni
        self.assertAlmostEqual(m["season_over"], 100 * (3 / 5 + (2 + 2 * p0) / 5) / 2, places=9)
        # M4: jen sezona S - domaci 13/5, host (10 + 2 * lambda0) / 5
        self.assertAlmostEqual(m["season_goals"], 100 * T((13 / 5 + (10 + 2 * lam0) / 5) / 2, 3), places=9)
        # M5: H2H stejne souteze pred vyberem - 1 Over z 2 + 3 neutralni (budouci zapas ignorovan)
        self.assertAlmostEqual(m["h2h"], 100 * (1 + 3 * p0) / 5, places=9)
        expected = 0.30 * m["venue"] + 0.25 * m["form"] + 0.20 * m["season_over"] + 0.15 * m["season_goals"] + 0.10 * m["h2h"]
        self.assertAlmostEqual(self.r["score"], expected, places=9)
        self.assertEqual(self.r["samples"], {"home_home": 5, "away_away": 4, "home_last": 5, "away_last": 5,
                                             "home_season": 5, "away_season": 3, "h2h": 2})

    def test_future_and_older_seasons_ignored(self):
        c = self.case
        clean = [m for m in c["matches"] if m["id"] not in (13, 14)]
        r = o.compute(c["k"], c["p0"], c["home"], c["away"], c["season"], clean, c["h2h"], c["now"])
        self.assertEqual(r["score"], self.r["score"])

    def test_metrics_in_range(self):
        for case in VECTORS["compute"]:
            r = o.compute(case["k"], case["p0"], case["home"], case["away"], case["season"], case["matches"], case["h2h"], case["now"])
            self.assertTrue(all(0 <= v <= 100 for v in r["metrics"].values()), case["name"])
            self.assertTrue(0 <= r["score"] <= 100)

    def test_shared_vectors(self):
        for case in VECTORS["compute"]:
            r = o.compute(case["k"], case["p0"], case["home"], case["away"], case["season"], case["matches"], case["h2h"], case["now"])
            e = case["expected"]
            self.assertAlmostEqual(r["score"], e["score"], places=9, msg=case["name"])
            self.assertEqual(r["key"], e["key"], case["name"])
            self.assertEqual(r["samples"], e["samples"], case["name"])
            for name, value in e["metrics"].items():
                self.assertAlmostEqual(r["metrics"][name], value, places=9, msg=case["name"] + " " + name)
        for v in VECTORS["poisson_over"]:
            self.assertAlmostEqual(o.poisson_over(v["lam"], v["k"]), v["value"], places=12)
        for v in VECTORS["neutral_goals"]:
            self.assertAlmostEqual(o.neutral_goals(v["p0"], v["k"]), v["lambda0"], places=9)


class MissingDataTests(unittest.TestCase):
    def test_no_history_is_neutral_league_baseline(self):
        for p0, k in ((0.85, 3), (0.35, 3), (0.55, 6)):
            r = o.compute(k, p0, 1, 2, 2026, [], [], NOW_TS)
            self.assertAlmostEqual(r["score"], 100 * p0, places=6)
            for v in r["metrics"].values():
                self.assertAlmostEqual(v, 100 * p0, places=6)

    def test_missing_h2h_only_moves_h2h_metric_to_neutral(self):
        c = VECTORS["compute"][0]
        r = o.compute(c["k"], c["p0"], c["home"], c["away"], c["season"], c["matches"], [], c["now"])
        self.assertAlmostEqual(r["metrics"]["h2h"], 60.0, places=9)
        self.assertEqual(r["samples"]["h2h"], 0)

    def test_neutral_does_not_favour_or_penalise(self):
        """Tym bez historie = prumerny tym souteze: kandidat s nadprumernou historii vyhraje,
        s podprumernou prohraje, s prumernou (p0) remizuje."""
        p0, k = 0.6, 3
        empty = o.compute(k, p0, 1, 2, 2026, [], [], NOW_TS)["score"]
        overs = [rec(i, NOW_TS - i * DAY, 2026, 1, 2, 3, 1) for i in range(1, 6)]
        unders = [rec(i, NOW_TS - i * DAY, 2026, 1, 2, 1, 0) for i in range(1, 6)]
        self.assertGreater(o.compute(k, p0, 1, 2, 2026, overs, overs, NOW_TS)["score"], empty)
        self.assertLess(o.compute(k, p0, 1, 2, 2026, unders, unders, NOW_TS)["score"], empty)

    def test_one_match_history_is_shrunk_not_extreme(self):
        one = [rec(1, NOW_TS - DAY, 2026, 1, 2, 5, 4)]
        r = o.compute(3, 0.5, 1, 2, 2026, one, one, NOW_TS)
        self.assertAlmostEqual(r["metrics"]["venue"], 100 * (1 + 4 * 0.5) / 5, places=9)
        self.assertLess(r["score"], 70)


class ParseTests(unittest.TestCase):
    def test_football_uses_90_minutes(self):
        ft = o.parse_football(football(1, 100, 39, 2026, 1, 2, 2, 1))
        self.assertEqual((ft["hg"], ft["ag"]), (2, 1))
        aet = o.parse_football(football(2, 100, 39, 2026, 1, 2, 1, 1, status="AET", extratime=(1, 0)))
        self.assertEqual(aet["hg"] + aet["ag"], 2)                         # po prodlouzeni 3, za 90 min 2 = Under
        pen = o.parse_football(football(3, 100, 39, 2026, 1, 2, 1, 1, status="PEN"))
        self.assertEqual(pen["hg"] + pen["ag"], 2)

    def test_football_invalid_or_unfinished_skipped(self):
        for status in ("NS", "1H", "HT", "PST", "CANC", "ABD", "AWD", "WO", "SUSP", "TBD"):
            self.assertIsNone(o.parse_football(football(1, 100, 39, 2026, 1, 2, 2, 1, status=status)), status)
        broken = football(1, 100, 39, 2026, 1, 2, 2, 1)
        broken["score"]["fulltime"] = {"home": None, "away": None}
        self.assertIsNone(o.parse_football(broken))
        self.assertIsNone(o.parse_football(football(1, 100, 39, 2026, 1, 2, 2, 1, rnd="Relegation Play-offs")))
        self.assertIsNone(o.parse_football(football(1, 100, 39, 2026, 1, 1, 2, 1)))
        self.assertIsNone(o.parse_football("x"))

    def test_hockey_reg60_without_ot_and_shootout(self):
        ft = o.parse_hockey(hockey(1, 100, 57, 2025, 1, 2, ["2-1", "1-1", "1-0"], (4, 2)))
        self.assertEqual(ft["hg"] + ft["ag"], 6)
        aot = o.parse_hockey(hockey(2, 100, 57, 2025, 1, 2, ["1-1", "1-1", "0-0"], (3, 2), status="AOT"))
        self.assertEqual((aot["hg"], aot["ag"]), (2, 2))                    # 5 golu s OT, REG60 jen 4 = Under
        ap = o.parse_hockey(hockey(3, 100, 57, 2025, 1, 2, ["2-2", "1-1", "0-0"], (4, 3), status="AP"))
        self.assertEqual(ap["hg"] + ap["ag"], 6)                             # najezdy se nepocitaji
        as_dict = o.parse_hockey(hockey(4, 100, 57, 2025, 1, 2, [{"home": 1, "away": 0}] * 3, (3, 0)))
        self.assertEqual((as_dict["hg"], as_dict["ag"]), (3, 0))

    def test_hockey_without_periods(self):
        self.assertEqual(o.parse_hockey(hockey(1, 100, 57, 2025, 1, 2, None, (4, 3)))["hg"], 4)       # FT = 60 min
        self.assertIsNone(o.parse_hockey(hockey(2, 100, 57, 2025, 1, 2, None, (4, 3), status="AOT")))  # REG60 nezname
        self.assertIsNone(o.parse_hockey(hockey(3, 100, 57, 2025, 1, 2, ["1-1", None, "0-0"], (3, 2), status="AP")))
        for status in ("NS", "P1", "OT", "PST", "CANC", "ABD", "AW"):
            self.assertIsNone(o.parse_hockey(hockey(4, 100, 57, 2025, 1, 2, ["1-1", "1-1", "1-1"], (3, 3), status=status)))
        self.assertIsNone(o.parse_hockey(hockey(5, 100, 57, 2025, 1, 2, ["1-1", "1-1", "1-1"], (3, 3), stage="Play Offs")))


class FakeSource:
    """Falesne API historie: zaznamenava volani, umi chybu i neplatnou odpoved."""

    def __init__(self, seasons=None, pairs=None, error=None):
        self.seasons, self.pairs, self.error, self.calls = seasons or {}, pairs or {}, error, []

    def season(self, league_id, season):
        self.calls.append(("season", league_id, season))
        if self.error:
            raise self.error
        return self.seasons.get((league_id, season), [])

    def h2h(self, league_id, home, away):
        self.calls.append(("h2h", home, away))
        if self.error:
            raise self.error
        return self.pairs.get(frozenset((home, away)), [])


def fb_history(src, max_requests=None):
    return o.History(o.FOOTBALL, src.season, src.h2h, NOW, max_requests)


def full_season(league, season, teams, start, rounds=6):
    """Kazdy tym odehraje doma i venku aspon `rounds` zapasu pred NOW (3:1 = Over)."""
    out, fid = [], start
    for r in range(rounds):
        for i, h in enumerate(teams):
            a = teams[(i + r + 1) % len(teams)]
            if a != h:
                fid += 1
                out.append(football(fid, NOW_TS - (fid % 997 + 1) * 3600, league, season, h, a, 3, 1))
    return out


class HistoryTests(unittest.TestCase):
    LEAGUE = {"league_id": 100, "over": 60, "played": 100}

    def cands(self, *pairs, season=2026):
        return [{"season": season, "home_id": h, "away_id": a} for h, a in pairs]

    def test_season_and_h2h_fetched_once_per_run(self):
        src = FakeSource({(100, 2026): full_season(100, 2026, [1, 2, 3, 4], 1000)})
        h = fb_history(src)
        o.score_league(h, self.LEAGUE, self.cands((1, 2), (3, 4)))
        o.score_league(h, self.LEAGUE, self.cands((2, 1), (3, 4)))
        self.assertEqual(src.calls, [("season", 100, 2026), ("h2h", 1, 2), ("h2h", 3, 4)])
        self.assertEqual(h.requests, 3)

    def test_previous_season_only_when_current_is_short(self):
        src = FakeSource({(100, 2026): full_season(100, 2026, [1, 2, 3, 4], 1000, rounds=2)})
        o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))
        self.assertIn(("season", 100, 2025), src.calls)
        self.assertEqual(src.calls.count(("season", 100, 2025)), 1)

    def test_h2h_request_skipped_when_seasons_contain_five(self):
        many = [football(i, NOW_TS - i * DAY, 100, 2026, 1 if i % 2 else 2, 2 if i % 2 else 1, 2, 2) for i in range(1, 7)]
        src = FakeSource({(100, 2026): full_season(100, 2026, [1, 2, 3, 4], 1000) + many})
        o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))
        self.assertNotIn(("h2h", 1, 2), src.calls)
        self.assertIn(("h2h", 3, 4), src.calls)

    def test_other_leagues_seasons_and_future_ignored(self):
        mixed = [football(1, NOW_TS - DAY, 999, 2026, 1, 2, 9, 9), football(2, NOW_TS - DAY, 100, 2024, 1, 2, 9, 9),
                 football(3, NOW_TS + DAY, 100, 2026, 1, 2, 9, 9)]
        src = FakeSource({(100, 2026): mixed}, {frozenset((1, 2)): mixed})
        r = o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))
        m = r[0]["metrics"]
        for name in ("venue", "form", "season_over", "season_goals"):
            self.assertAlmostEqual(m[name], 60.0, places=6, msg=name)       # jina liga/sezona/budoucnost ignorovany
        # H2H smi pouzit starsi sezonu stejne souteze (1 Over + 4 neutralni), ne jinou ligu ani budouci zapas
        self.assertAlmostEqual(m["h2h"], 100 * (1 + 4 * 0.6) / 5, places=9)
        self.assertEqual(r[0]["samples"]["h2h"], 1)

    def test_empty_history_is_neutral_not_error(self):
        src = FakeSource()
        r = o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))
        self.assertEqual([round(x["score"], 6) for x in r], [60.0, 60.0])

    def test_missing_ids_or_season_neutral_without_requests(self):
        src = FakeSource()
        r = o.score_league(fb_history(src), self.LEAGUE,
                           [{"season": None, "home_id": 1, "away_id": 2}, {"season": 2026, "home_id": None, "away_id": 2}])
        self.assertEqual(src.calls, [])
        self.assertEqual([round(x["score"], 6) for x in r], [60.0, 60.0])

    def test_technical_error_propagates_never_zero(self):
        class ApiError(Exception):
            pass
        src = FakeSource(error=ApiError("HTTP 500 (po 3 pokusech)"))
        with self.assertRaises(ApiError):
            o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))
        for bad in (None, {"errors": "x"}, "text"):
            src = FakeSource({(100, 2026): bad})
            with self.assertRaisesRegex(ValueError, "neplatna odpoved"):
                o.score_league(fb_history(src), self.LEAGUE, self.cands((1, 2), (3, 4)))

    def test_request_cap(self):
        src = FakeSource()
        with self.assertRaisesRegex(RuntimeError, "limit 2"):
            o.score_league(fb_history(src, max_requests=2), self.LEAGUE, self.cands((1, 2), (3, 4), (5, 6)))

    def test_hockey_history_reg60(self):
        games = [hockey(i, NOW_TS - i * DAY, 57, 2025, 1 if i % 2 else 2, 2 if i % 2 else 1,
                        ["1-1", "1-1", "0-0"], (3, 2), status="AOT") for i in range(1, 6)]
        src = FakeSource({(57, 2025): games})
        h = o.History(o.HOCKEY, src.season, src.h2h, NOW)
        r = o.score_league(h, {"league_id": 57, "over": 50, "played": 100}, [{"season": 2025, "home_id": 1, "away_id": 2},
                                                                              {"season": 2025, "home_id": 3, "away_id": 4}])
        self.assertEqual(r[0]["metrics"]["h2h"], 0.0)                     # 5x 2:2 v REG60 = 5x Under 5.5
        self.assertNotIn(("h2h", 1, 2), src.calls)

    def test_hockey_all_five_metrics_use_reg60(self):
        # REG60 2:2 (4 goly), s prodlouzenim / najezdy 3:2 (5 golu): zadna metrika nesmi videt OT ani SO.
        pairs = [(1, 9), (9, 2), (1, 8), (8, 2), (1, 7), (7, 2), (1, 6), (6, 2), (1, 5), (5, 2), (3, 1), (2, 4)]
        games = [hockey(i, NOW_TS - i * DAY, 57, 2025, h, a, ["1-1", "1-1", "0-0"], (3, 2), status="AP" if i % 2 == 0 else "AOT")
                 for i, (h, a) in enumerate(pairs, 1)]
        h2h = [hockey(100 + i, NOW_TS - (20 + i) * DAY, 57, 2024, 1, 2, ["1-1", "1-1", "0-0"], (3, 2), status="AOT")
               for i in range(5)]
        src = FakeSource({(57, 2025): games, (57, 2024): []}, {frozenset((1, 2)): h2h})
        h = o.History(o.HOCKEY, src.season, src.h2h, NOW)
        r = o.score_league(h, {"league_id": 57, "over": 55, "played": 100}, [{"season": 2025, "home_id": 1, "away_id": 2},
                                                                              {"season": 2025, "home_id": 3, "away_id": 4}])[0]
        self.assertEqual(r["samples"], {"home_home": 5, "away_away": 5, "home_last": 5, "away_last": 5,
                                        "home_season": 6, "away_season": 6, "h2h": 5})
        m = r["metrics"]
        self.assertEqual((m["venue"], m["season_over"], m["h2h"]), (0.0, 0.0, 0.0))
        self.assertAlmostEqual(m["form"], 100 * o.poisson_over(4, 6), places=9)
        self.assertAlmostEqual(m["season_goals"], 100 * o.poisson_over(4, 6), places=9)
        self.assertAlmostEqual(r["score"], 0.40 * 100 * o.poisson_over(4, 6), places=9)


class ChooseTests(unittest.TestCase):
    def cand(self, cid, median, hours=1):
        return {"id": cid, "home": f"H{cid}", "away": f"A{cid}", "median": median, "kickoff": NOW_TS + hours * 3600}

    def scorer_by(self, scores):
        calls = []

        def scorer(league, cands):
            calls.append([c["id"] for c in cands])
            return [{"score": scores[c["id"]], "key": o.score_key(scores[c["id"]]), "metrics": dict.fromkeys(
                ("venue", "form", "season_over", "season_goals", "h2h"), 0.0), "samples": dict.fromkeys(
                ("home_home", "away_away", "home_last", "away_last", "home_season", "away_season", "h2h"), 0)} for c in cands]
        scorer.calls = calls
        return scorer

    def test_zero_and_one_candidate_without_scorer(self):
        s = self.scorer_by({})
        self.assertIsNone(o.choose([], s, {}, "id", log=lambda *_: None))
        one = o.choose([self.cand(1, 1.8)], s, {}, "id", log=lambda *_: None)
        self.assertEqual((one["id"], one["over_score"]), (1, None))
        self.assertEqual(s.calls, [])

    def test_highest_score_not_highest_odds(self):
        s = self.scorer_by({1: 70.0, 2: 55.5, 3: 70.1})
        best = o.choose([self.cand(1, 1.99), self.cand(2, 2.00), self.cand(3, 1.71)], s, {}, "id", log=lambda *_: None)
        self.assertEqual(best["id"], 3)
        self.assertEqual(s.calls, [[1, 2, 3]])

    def test_tie_breaks(self):
        s = self.scorer_by({1: 60.0, 2: 60.0000004, 3: 60.0, 4: 60.0})
        best = o.choose([self.cand(1, 1.80), self.cand(2, 1.85)], s, {}, "id", log=lambda *_: None)
        self.assertEqual(best["id"], 2)                                   # shoda skore -> vyssi median
        best = o.choose([self.cand(3, 1.85, hours=2), self.cand(2, 1.85, hours=3)], s, {}, "id", log=lambda *_: None)
        self.assertEqual(best["id"], 3)                                   # -> drivejsi vykop
        best = o.choose([self.cand(4, 1.85, hours=2), self.cand(3, 1.85, hours=2)], s, {}, "id", log=lambda *_: None)
        self.assertEqual(best["id"], 3)                                   # -> nizsi ID

    def test_wrong_result_count(self):
        with self.assertRaises(ValueError):
            o.choose([self.cand(1, 1.8), self.cand(2, 1.8)], lambda league, c: [], {}, "id", log=lambda *_: None)


if __name__ == "__main__":
    unittest.main()