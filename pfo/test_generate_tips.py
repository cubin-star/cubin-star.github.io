import contextlib
import io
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
import over_score  # noqa: E402

NOW = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)

# Puvodni tips.json (commit 21a46e8) - presne bajty, ktere cte produkcni aplikace.
ORIGINAL = (
    '[\n  {\n    "league": "Ekstraklasa",\n    "match": "Legia Warszawa - Lech Poznan",\n'
    '    "kickoff": "2026-10-25T17:30:00+01:00",\n    "tip": "Over 2.5",\n    "odds": "1.70"\n  },\n'
    '  {\n    "league": "Liga II",\n    "match": "Viitorul \u015eelimb\u0103r - ASA Targu Mures",\n'
    '    "kickoff": "2026-10-25T10:00:00+01:00",\n    "tip": "Over 2.5",\n    "odds": "1.78"\n  }\n]'
)


def fixture(fid, league_id, kickoff, status="NS", name="League", country="Spain", rnd="Regular Season - 10",
            home="Home", away="Away", home_id=None, away_id=None, season=2026, goals=None):
    f = {"fixture": {"id": fid, "timestamp": int(kickoff.timestamp()), "status": {"short": status}},
         "league": {"id": league_id, "name": name, "country": country, "round": rnd, "season": season},
         "teams": {"home": {"name": home, "id": home_id}, "away": {"name": away, "id": away_id}}}
    if goals is not None:
        f["score"] = {"fulltime": {"home": goals[0], "away": goals[1]}}
        f["goals"] = {"home": goals[0], "away": goals[1]}
    return f


def passing_scorer(calls=None, margin=1.0):
    """Vsichni kandidati souteze maji shodne skore hranice + margin (shoda -> rozhoduje median,
    vykop, ID); margin < 0 = nikdo hranici nesplni."""
    def scorer(lg, cands):
        if calls is not None:
            calls.append((lg["league_id"], [c["fixture_id"] for c in cands]))
        base = over_score.compute(3, lg["over"] / lg["played"], None, None, None, [], [], 0)
        score = over_score.required_score(lg) + margin
        return [dict(base, score=score, key=over_score.score_key(score)) for _ in cands]
    return scorer


def score_map(scores, calls=None):
    """Scorer s pevnym skore podle fixture_id."""
    def scorer(lg, cands):
        if calls is not None:
            calls.append((lg["league_id"], [c["fixture_id"] for c in cands]))
        base = over_score.compute(3, lg["over"] / lg["played"], None, None, None, [], [], 0)
        return [dict(base, score=scores[c["fixture_id"]], key=over_score.score_key(scores[c["fixture_id"]])) for c in cands]
    return scorer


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
        self.assertEqual({k: result[10][0][k] for k in ("season", "home_id", "away_id")},
                         {"season": 2026, "home_id": None, "away_id": None})
        with_ids = g.filter_fixtures([fixture(1, 10, t, home_id=7, away_id=8, season=2025)], {10}, NOW, {})
        self.assertEqual({k: with_ids[10][0][k] for k in ("season", "home_id", "away_id")},
                         {"season": 2025, "home_id": 7, "away_id": 8})
        self.assertEqual(stats, {"postupuje ke kurzum": 2, "stav neni NS": 1, "mimo 24h okno": 2,
                                 "soutez mimo zebricek": 1, "vyloucena zeme": 1, "vyloucena soutez": 3,
                                 "play-off / vyrazovaci kolo": 1})


class SelectionTests(unittest.TestCase):
    def run_select(self, ranking, by_league, odds_by_fixture, scorer=None, tally=None):
        calls = []
        self.scored = []
        self.lines = []

        def fetch(fid):
            calls.append(fid)
            return g.over25_odds(odds_response(*odds_by_fixture.get(fid, [])))
        picks = g.select(ranking, by_league, fetch, {}, log=self.lines.append, scorer=scorer or passing_scorer(self.scored),
                         tally=tally)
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
        self.assertEqual([p["fixture_id"] for p in picks], [13, 21])  # shoda skore i medianu -> drivejsi vykop
        self.assertNotIn(31, calls)
        self.assertEqual(self.scored, [(1, [13, 11, 12]), (2, [21])])  # i jediny vyhovujici zapas se hodnoti
        self.assertEqual(picks[1]["over_score_required"], 74.0)

    def test_score_beats_odds_and_scorer_gets_only_qualifying(self):
        ranking = [league(1, 60)]
        by_league = {1: [self.cand(11, 1, 2), self.cand(12, 1, 3), self.cand(13, 1, 4)]}
        odds = {11: ["1.99"] * 3, 12: ["1.71"] * 3, 13: ["2.10"] * 3}
        seen = []

        def scorer(lg, cands):
            seen.append([c["fixture_id"] for c in cands])
            return [over_score.compute(3, 0.8, None, None, None, [], [], 0) | {"key": key, "score": key / 1e6}
                    for key in (50_000_000 if c["fixture_id"] == 11 else 71_000_000 for c in cands)]
        picks, _ = self.run_select(ranking, by_league, odds, scorer)
        self.assertEqual(seen, [[11, 12]])                            # 13 nesplnil kurz -> neni kandidat
        self.assertEqual(picks[0]["fixture_id"], 12)                 # nizsi kurz, vyssi OVER SCORE
        self.assertEqual(g.to_tip(picks[0])["odds"], "1.71")

    def test_skips_league_without_valid_odds(self):
        ranking = [league(1, 80), league(2, 70), league(3, 60)]
        by_league = {1: [self.cand(11, 1, 2)], 2: [self.cand(21, 2, 2)], 3: [self.cand(31, 3, 2)]}
        odds = {11: ["2.20"] * 3, 21: ["1.80", "1.80"], 31: ["1.80"] * 3}
        picks, _ = self.run_select(ranking, by_league, odds)
        self.assertEqual([p["fixture_id"] for p in picks], [31])

    def test_no_match(self):
        picks, _ = self.run_select([league(1, 80)], {1: [self.cand(11, 1, 2)]}, {11: ["1.50"] * 5})
        self.assertEqual(picks, [])
        self.assertEqual(self.scored, [])                             # 0 vyhovujicich -> zadna historie

    def threshold_case(self):
        """Liga 1 (85 %, min. 89), liga 2 (35 %, min. 39), liga 3 (60 %, min. 64), liga 4 (55 %, min. 59)."""
        ranking = [league(1, 85), league(2, 35), league(3, 60), league(4, 55)]
        by_league = {1: [self.cand(11, 1, 2)], 2: [self.cand(21, 2, 2), self.cand(22, 2, 3)],
                     3: [self.cand(31, 3, 2), self.cand(32, 3, 3)], 4: [self.cand(41, 4, 2)]}
        odds = {11: ["1.95"] * 3, 21: ["1.99"] * 3, 22: ["1.75"] * 3, 31: ["1.80"] * 3, 32: ["1.90"] * 3, 41: ["1.85"] * 3}
        return ranking, by_league, odds

    def test_threshold_skip_and_continue_with_next_league(self):
        ranking, by_league, odds = self.threshold_case()
        tally = over_score.new_tally()
        # liga 1: jediny kandidat 88.99 < 89 -> SKIP; liga 2: nejlepsi 40.0 >= 39 (nizsi kurz) -> PASS;
        # liga 3: oba pod 64 -> SKIP; liga 4: jediny 59.0 = hranice -> PASS (2 tipy, konec)
        scores = {11: 88.99, 21: 38.0, 22: 40.0, 31: 63.999, 32: 50.0, 41: 59.0}
        scored = []
        picks, calls = self.run_select(ranking, by_league, odds, score_map(scores, scored), tally)
        self.assertEqual([p["fixture_id"] for p in picks], [22, 41])
        self.assertEqual(scored, [(1, [11]), (2, [21, 22]), (3, [31, 32]), (4, [41])])
        self.assertEqual(tally, {"leagues": 4, "candidates": 6, "passed": 2, "skipped": 2, "picked": 2})
        log = "\n".join(self.lines)
        self.assertIn("SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 88.9900 (H - A) < pozadovane 89.0000", log)
        self.assertIn("SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 63.9990 (H - A) < pozadovane 64.0000", log)
        self.assertEqual(g.to_tip(picks[0])["odds"], "1.75")

    def test_threshold_underfill_without_relaxation(self):
        ranking, by_league, odds = self.threshold_case()
        scores = {11: 88.0, 21: 38.0, 22: 38.9, 31: 63.0, 32: 64.0, 41: 58.999}
        picks, calls = self.run_select(ranking, by_league, odds, score_map(scores))
        self.assertEqual([p["fixture_id"] for p in picks], [32])          # jen 1 tip z 2, nic se neuvolnuje
        self.assertEqual(sorted(calls), [11, 21, 22, 31, 32, 41])
        picks, _ = self.run_select(ranking, by_league, odds, passing_scorer(margin=-0.001))
        self.assertEqual(picks, [])

    def test_required_above_100_never_passes(self):
        picks, _ = self.run_select([league(1, 97)], {1: [self.cand(11, 1, 2)]}, {11: ["1.90"] * 3}, score_map({11: 100.0}))
        self.assertEqual(picks, [])
        self.assertIn("pozadovane min. OVER SCORE 101.0000", "\n".join(self.lines))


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


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def team_history(league_id, home_id, away_id, goals, start, season=2026):
    """5 domacich zapasu tymu home_id a 5 venkovnich zapasu tymu away_id (souper 99) pred NOW."""
    out = []
    for i in range(5):
        ts = NOW - timedelta(days=7 * (i + 1))
        out.append(fixture(start + i, league_id, ts, status="FT", home_id=home_id, away_id=99, season=season, goals=goals))
        out.append(fixture(start + 10 + i, league_id, ts, status="FT", home_id=99, away_id=away_id, season=season, goals=goals))
    return out


class MainOverScoreTests(unittest.TestCase):
    """End-to-end main() s falesnym API (fixtures dne, odds, historie souteze, H2H)."""
    RANKING = [league(1, 85), league(2, 35), league(3, 60)]

    def run_main(self, fixtures, odds, seasons=None, h2h=None, fail_on=None, ranking=None, old_tips=None):
        calls = []

        class FakeApi(g.Api):
            def get(self, path, params):
                self.count += 1
                calls.append((path, dict(params)))
                if fail_on and fail_on(path, params):
                    raise g.ApiError("HTTP 500 (po 3 pokusech)")
                if path == "fixtures" and "date" in params:
                    return {"response": fixtures if params["date"] == NOW.date().isoformat() else []}
                if path == "fixtures":
                    return {"response": (seasons or {}).get((params["league"], params["season"]), [])}
                if path == "fixtures/headtohead":
                    return {"response": (h2h or {}).get(params["h2h"], [])}
                if path == "odds":
                    return {"response": odds_response(*odds.get(params["fixture"], []))}
                raise AssertionError(path)

        with tempfile.TemporaryDirectory() as d:
            tips = Path(d) / "tips.json"
            if old_tips is not None:
                tips.write_text(g.dumps_tips(old_tips), encoding="utf-8")
            with mock.patch.object(g, "TIPS_FILE", tips), mock.patch.object(g, "Api", FakeApi), \
                    mock.patch.object(g, "datetime", FixedDateTime), \
                    mock.patch.object(g, "load_ranking", lambda: list(ranking or self.RANKING)), \
                    mock.patch.dict("os.environ", {"API_FOOTBALL_KEY1": "test", "DRY_RUN": ""}), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                code = g.main([])
            self.log = out.getvalue()
            raw = tips.read_text(encoding="utf-8") if tips.exists() else None
        history = [c for c in calls if c[0] == "fixtures/headtohead" or (c[0] == "fixtures" and "league" in c[1])]
        return code, raw, calls, history

    def match(self, fid, league_id, hours, home_id, away_id):
        return fixture(fid, league_id, NOW + timedelta(hours=hours), home=f"T{home_id}", away=f"T{away_id}",
                       home_id=home_id, away_id=away_id)

    def standard(self):
        """Liga 1 (85 %, min. 89) i liga 2 (35 %, min. 39): dva vyhovujici zapasy, golovejsi par
        (nad hranici) ma NIZSI kurz. Liga 3 (60 %, min. 64) ma take dva vyhovujici zapasy, ale po
        naplneni PICK_COUNT se uz nezpracuje."""
        fixtures = [self.match(101, 1, 3, 1, 2), self.match(102, 1, 4, 3, 4),
                    self.match(201, 2, 3, 11, 12), self.match(202, 2, 4, 13, 14),
                    self.match(301, 3, 3, 21, 22), self.match(302, 3, 4, 23, 24)]
        odds = {101: ["1.72"] * 3, 102: ["1.98"] * 3, 201: ["1.80"] * 3, 202: ["1.99"] * 3,
                301: ["1.90"] * 3, 302: ["1.95"] * 3}
        seasons = {(1, 2026): team_history(1, 1, 2, (4, 2), 1000) + team_history(1, 3, 4, (1, 0), 1100),
                   (2, 2026): team_history(2, 11, 12, (2, 2), 2000) + team_history(2, 13, 14, (0, 0), 2100),
                   (3, 2026): team_history(3, 23, 24, (3, 2), 3000)}
        return fixtures, odds, seasons

    def test_highest_over_score_beats_highest_odds_in_high_and_low_league(self):
        fixtures, odds, seasons = self.standard()
        code, raw, calls, history = self.run_main(fixtures, odds, seasons)
        self.assertEqual(code, 0)
        tips = json.loads(raw)
        self.assertEqual([t["match"] for t in tips], ["T1 - T2", "T11 - T12"])
        self.assertEqual([t["odds"] for t in tips], ["1.72", "1.80"])
        # presne poradi pozadavku: 2x fixtures dne, kurzy ligy 1, historie ligy 1, kurzy ligy 2, historie ligy 2
        self.assertEqual(calls[2:], [
            ("odds", {"fixture": 101, "bet": 5}), ("odds", {"fixture": 102, "bet": 5}),
            ("fixtures", {"league": 1, "season": 2026}),
            ("fixtures/headtohead", {"h2h": "1-2"}), ("fixtures/headtohead", {"h2h": "3-4"}),
            ("odds", {"fixture": 201, "bet": 5}), ("odds", {"fixture": 202, "bet": 5}),
            ("fixtures", {"league": 2, "season": 2026}),
            ("fixtures/headtohead", {"h2h": "11-12"}), ("fixtures/headtohead", {"h2h": "13-14"})])
        self.assertFalse(any(c[1].get("league") == 3 or c[1].get("fixture") in (301, 302) for c in calls))
        self.assertIn("pozadovane min. OVER SCORE 89.0000", self.log)
        self.assertIn("pozadovane min. OVER SCORE 39.0000", self.log)
        self.assertIn("OVER SCORE souhrn: hodnocenych soutezi 2 | hodnocenych kandidatu 4 (PASS 2, SKIP 2) | "
                      "preskocenych soutezi 0 | vybranych zapasu 2 | dodatecnych API pozadavku na OVER SCORE 6", self.log)
        # JSON kontrakt beze zmen
        self.assertEqual(raw, g.dumps_tips(tips))
        for t in tips:
            self.assertEqual(list(t), ["league", "match", "kickoff", "tip", "odds"])
            self.assertEqual(t["tip"], "Over 2.5")

    def test_single_qualifying_candidate_scored_and_passes(self):
        fixtures, odds, seasons = self.standard()
        odds[102] = ["2.05"] * 3           # mimo 1.70-2.00
        odds[202] = ["1.80", "1.80"]       # jen 2 bookmakeri
        code, raw, calls, history = self.run_main(fixtures, odds, seasons)
        self.assertEqual(code, 0)
        self.assertEqual([t["match"] for t in json.loads(raw)], ["T1 - T2", "T11 - T12"])
        # historie jen pro jedineho vyhovujiciho kandidata (ne pro 102/202, ktere neprosly kurzem)
        self.assertEqual(history, [("fixtures", {"league": 1, "season": 2026}), ("fixtures/headtohead", {"h2h": "1-2"}),
                                   ("fixtures", {"league": 2, "season": 2026}), ("fixtures/headtohead", {"h2h": "11-12"})])
        self.assertEqual(len(calls), 10)                              # 2x fixtures + 4x odds + 4x historie

    def test_single_candidate_below_threshold_skips_league_and_continues(self):
        fixtures, odds, seasons = self.standard()
        odds[101] = ["2.05"] * 3           # v lize 1 zbyde jen slabsi par T3-T4 (pod 89)
        code, raw, calls, history = self.run_main(fixtures, odds, seasons)
        self.assertEqual(code, 0)
        # liga 1 preskocena, liga 2 vybrana, liga 3: T21-T22 bez historie (neutralni 60 < 64), T23-T24 nad hranici
        self.assertEqual([t["match"] for t in json.loads(raw)], ["T11 - T12", "T23 - T24"])
        self.assertIn("-> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE", self.log)
        self.assertIn("(T3 - T4) < pozadovane 89.0000 (golovost 85.0000 % + 4.0 b.)", self.log)
        self.assertIn(("fixtures", {"league": 3, "season": 2026}), history)
        self.assertIn("preskocenych soutezi 1 | vybranych zapasu 2", self.log)

    def test_empty_history_neutral_never_passes_threshold(self):
        """Bez historie = prumerny tym souteze (100 * p0) < p0 + 4 -> zadna soutez nesplni, tips.json = []."""
        fixtures, odds, _ = self.standard()
        code, raw, _, history = self.run_main(fixtures, odds, seasons={})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(raw), [])
        self.assertIn(("fixtures", {"league": 1, "season": 2025}), history)   # kratka sezona -> predchozi
        self.assertIn(("fixtures", {"league": 3, "season": 2026}), history)   # pokracuje az do konce zebricku
        self.assertIn("preskocenych soutezi 3 | vybranych zapasu 0", self.log)
        self.assertIn("Vybrano 0/2", self.log)

    def test_original_conditions_kept(self):
        fixtures, odds, seasons = self.standard()
        fixtures += [fixture(401, 4, NOW + timedelta(hours=2), country="Russia", home_id=1, away_id=2),
                     fixture(102, 1, NOW + timedelta(hours=4), home="T3", away="T4", home_id=3, away_id=4)]
        odds.update({101: ["1.69"] * 3, 102: ["2.01"] * 3})
        code, raw, calls, _ = self.run_main(fixtures, odds, seasons, ranking=self.RANKING + [league(4, 99)])
        self.assertEqual(code, 0)
        tips = json.loads(raw)
        self.assertEqual(len(tips), g.PICK_COUNT)
        self.assertEqual([t["match"] for t in tips], ["T11 - T12", "T23 - T24"])   # liga 3: jen T23-T24 nad hranici
        self.assertTrue(all("1.70" <= t["odds"] <= "2.00" for t in tips))
        self.assertNotIn(("fixtures", {"league": 1, "season": 2026}), calls)

    def test_technical_error_in_history_fails_closed(self):
        fixtures, odds, seasons = self.standard()
        old = [{"league": "A", "match": "a - b", "kickoff": "2026-12-18T07:00:00+01:00", "tip": "Over 2.5", "odds": "1.80"},
               {"league": "B", "match": "c - d", "kickoff": "2999-01-01T10:00:00+01:00", "tip": "Over 2.5", "odds": "1.90"}]
        for fail_on in (lambda p, q: p == "fixtures/headtohead", lambda p, q: p == "fixtures" and "league" in q):
            code, raw, _, _ = self.run_main(fixtures, odds, seasons, fail_on=fail_on, old_tips=old)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(raw), [old[1]])               # zadny novy vyber, jen odstraneni zahajenych

    def test_invalid_history_response_is_error_not_zero(self):
        fixtures, odds, seasons = self.standard()
        seasons[(1, 2026)] = None
        code, raw, _, _ = self.run_main(fixtures, odds, seasons)
        self.assertEqual(code, 1)
        self.assertIsNone(raw)

    def test_real_api_limit_counts_history_requests(self):
        """Skutecne Api.get (bez site): MAX_REQUESTS a rate limiter plati i pro historii."""
        fixtures, odds, seasons = self.standard()
        urls = []

        class Resp:
            headers = {"x-ratelimit-requests-remaining": "7000", "x-ratelimit-requests-limit": "7500"}

            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(self.body).encode("utf-8")

        def urlopen(request, timeout):
            url = request.full_url
            urls.append(url)
            q = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
            if "/odds?" in url:
                return Resp({"errors": [], "response": odds_response(*odds[int(q["fixture"])])})
            if "/fixtures/headtohead?" in url:
                return Resp({"errors": [], "response": []})
            if "date" in q:
                return Resp({"errors": [], "response": fixtures if q["date"] == NOW.date().isoformat() else []})
            return Resp({"errors": [], "response": seasons.get((int(q["league"]), int(q["season"])), [])})

        def run(limit):
            urls.clear()
            with tempfile.TemporaryDirectory() as d, mock.patch.object(g, "TIPS_FILE", Path(d) / "tips.json"), \
                    mock.patch.object(g, "MAX_REQUESTS", limit), mock.patch.object(g, "MIN_INTERVAL", 0), \
                    mock.patch.object(g.urllib.request, "urlopen", urlopen), \
                    mock.patch.object(g, "datetime", FixedDateTime), \
                    mock.patch.object(g, "load_ranking", lambda: list(self.RANKING)), \
                    mock.patch.dict("os.environ", {"API_FOOTBALL_KEY1": "test", "DRY_RUN": ""}), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                return g.main([]), out.getvalue(), (Path(d) / "tips.json").exists()

        code, log, written = run(12)
        self.assertEqual((code, len(urls), written), (0, 12, True))
        self.assertIn("API pozadavku v tomto behu: 12 | zbyva 7000/7500 za den", log)
        self.assertIn("dodatecnych API pozadavku na OVER SCORE 6", log)
        self.assertTrue(any("/fixtures/headtohead?h2h=1-2" in u for u in urls))
        code, log, written = run(11)
        self.assertEqual((code, len(urls), written), (1, 11, False))
        self.assertIn("prekrocen limit 11 pozadavku", log)
        self.assertIn("OVER SCORE souhrn: hodnocenych soutezi 1 |", log)   # souhrn i pri technicke chybe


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