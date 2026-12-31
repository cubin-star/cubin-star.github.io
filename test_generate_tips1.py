import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "pfo"))
import generate_tips1 as u  # noqa: E402
import generate_tips as pfo_main  # noqa: E402  (PFO tak, jak ho spousti pfo-tips.yml)
import over_score  # noqa: E402

NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)

# fotbal.json z produkce (commit b4f415e0) - presne bajty, ktere cte aplikace.
ORIGINAL = (
    '[\n  {\n    "League": "S\u00fcper Lig",\n    "Match": "Amed vs G\u00f6ztepe",\n    "Tip": "Over 2.5",\n'
    '    "Odds": "1.86",\n    "Date": "2026-12-18T17:00:00+00:00"\n  },\n'
    '  {\n    "League": "Jupiler Pro League",\n    "Match": "Antwerp vs OH Leuven",\n    "Tip": "Over 2.5",\n'
    '    "Odds": "1.75",\n    "Date": "2026-12-18T19:45:00+00:00"\n  },\n'
    '  {\n    "League": "Premier League",\n    "Match": "Cardiff MET vs GAP Connah S Quay FC",\n    "Tip": "Over 2.5",\n'
    '    "Odds": "1.85",\n    "Date": "2026-12-18T19:45:00+00:00",\n    "locked": true\n  }\n]'
)

PFO_TIPS = [
    {"league": "Eerste Divisie", "match": "MVV - FC OSS", "kickoff": "2026-12-19T20:00:00+01:00",
     "tip": "Over 2.5", "odds": "1.71"},
    {"league": "National League", "match": "Sutton Utd - Kidderminster Harriers",
     "kickoff": "2026-12-19T13:30:00+01:00", "tip": "Over 2.5", "odds": "1.99"},
]


def pick(league, home, away, median, kickoff):
    return {"league": league, "home": home, "away": away, "median": Decimal(median), "kickoff": kickoff}


def cand(fid, league_id, home, away, hours=2, league="L"):
    return {"fixture_id": fid, "league_id": league_id, "league": league, "country": "C", "round": "",
            "home": home, "away": away, "kickoff": NOW + timedelta(hours=hours)}


def odds_response(*odds):
    return [{"bookmakers": [{"id": i, "bets": [{"id": 5, "values": [{"value": "Over 2.5", "odd": o}]}]}
                            for i, o in enumerate(odds, 1)]}]


def league(league_id, over, played=100):
    return {"league_id": league_id, "country": "C", "league": f"L{league_id}", "played": played, "over": over}


def fx(fid, league_id, name, country, home, away, kickoff, status="NS", rnd="Regular Season - 1",
       ids=None, season=None, goals=None):
    """Zapas ve formatu API-Football /fixtures (volitelne s ID tymu, sezonou a vysledkem 90 min)."""
    f = {"fixture": {"id": fid, "timestamp": int(kickoff.timestamp()), "status": {"short": status}},
         "league": {"id": league_id, "name": name, "country": country, "round": rnd},
         "teams": {"home": {"name": home}, "away": {"name": away}}}
    if ids:
        f["teams"]["home"]["id"], f["teams"]["away"]["id"] = ids
    if season is not None:
        f["league"]["season"] = season
    if goals is not None:
        f["score"] = {"fulltime": {"home": goals[0], "away": goals[1]}}
    return f


def passing_scorer(calls=None, margin=1.0):
    """Vsichni kandidati souteze maji shodne skore hranice + margin (shoda -> puvodni poradi);
    margin < 0 = nikdo hranici nesplni."""
    def scorer(lg, cands):
        if calls is not None:
            calls.append((lg["league_id"], [c["fixture_id"] for c in cands]))
        base = over_score.compute(3, lg["over"] / lg["played"], None, None, None, [], [], 0)
        score = over_score.required_score(lg) + margin
        return [dict(base, score=score, key=over_score.score_key(score)) for _ in cands]
    return scorer


def over_history(fixtures, now, under=()):
    """Sezona 2026: domaci tym kazdeho zapasu 5 domacich a hostujici 5 venkovnich zapasu 4:2 (Over 2.5);
    tymy v under hraji 1:0 (Under 2.5)."""
    seasons, n = {}, 50000
    for f in fixtures:
        h, a = f["teams"]["home"].get("id"), f["teams"]["away"].get("id")
        if h is None:
            continue
        lid = f["league"]["id"]
        for i in range(5):
            ts = now - timedelta(days=7 * (i + 1))
            seasons.setdefault((lid, 2026), []).extend([
                fx(n, lid, "x", "x", "x", "y", ts, status="FT", ids=(h, 99), season=2026,
                   goals=(1, 0) if h in under else (4, 2)),
                fx(n + 1, lid, "x", "x", "x", "y", ts, status="FT", ids=(98, a), season=2026,
                   goals=(0, 1) if a in under else (2, 4))])
            n += 2
    return seasons


def pfo_tip(league_name, match, kickoff, odds="1.80"):
    """Tip ve formatu tips.json (pfo.to_tip)."""
    return {"league": league_name, "match": match, "kickoff": kickoff.astimezone(u.pfo.PRAGUE).isoformat(),
            "tip": "Over 2.5", "odds": odds}


def pfo_league(league_id):
    return {"league_id": league_id, "league": f"L{league_id}", "country": "C", "match": "?"}


K = NOW + timedelta(hours=6)
NL_TIP = pfo_tip("Eerste Divisie", "MVV - FC Oss", K)
EN_TIP = pfo_tip("National League", "Sutton Utd - Kidderminster Harriers", K + timedelta(hours=1))
# Stejnojmenne souteze v ruznych zemich (realna league ID ze zebricku).
SAME_NAME_FIXTURES = [
    fx(1, 89, "Eerste Divisie", "Netherlands", "MVV", "FC Oss", K),
    fx(2, 89, "Eerste Divisie", "Netherlands", "Jong PSV", "Helmond Sport", K),
    fx(3, 568, "Eerste Divisie", "Suriname", "Inter Moengotapoe", "Robinhood", K),
    fx(4, 43, "National League", "England", "Sutton Utd", "Kidderminster Harriers", K + timedelta(hours=1)),
    fx(5, 588, "National League", "Myanmar", "Yangon United", "Shan United", K + timedelta(hours=1)),
    fx(6, 43, "National League", "England", "Aldershot Town", "Boston United", K + timedelta(hours=2)),
]
SAME_NAME_IDS = {89, 568, 43, 588}


class FormatTests(unittest.TestCase):
    def test_dumps_matches_original_bytes(self):
        self.assertEqual(u.dumps_tips(json.loads(ORIGINAL)).encode("utf-8"), ORIGINAL.encode("utf-8"))

    def test_fmt_reproduces_production_file(self):
        picks = [
            pick("S\u00fcper Lig", "Amed", "G\u00f6ztepe", "1.855", datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc)),
            pick("Jupiler Pro League", "Antwerp", "OH Leuven", "1.75", datetime(2026, 12, 18, 19, 45, tzinfo=timezone.utc)),
            pick("Premier League", "Cardiff MET", "GAP Connah S Quay FC", "1.845",
                 datetime(2026, 12, 18, 19, 45, tzinfo=timezone.utc)),
        ]
        self.assertEqual(u.dumps_tips(u.fmt(picks)), ORIGINAL)

    def test_fewer_picks_and_empty(self):
        k = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
        two = u.fmt([pick("A", "a", "b", "1.8", k), pick("B", "c", "d", "1.9", k)])
        self.assertEqual([list(t) for t in two], [["League", "Match", "Tip", "Odds", "Date"]] * 2)
        self.assertEqual(u.dumps_tips(u.fmt([])), "[]")

    def test_write_utf8_lf_without_bom(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fotbal.json"
            u.write_tips(path, json.loads(ORIGINAL))
            self.assertEqual(path.read_bytes(), ORIGINAL.encode("utf-8"))


class SharedRulesTests(unittest.TestCase):
    def test_same_rules_as_pfo(self):
        p = u.pfo
        self.assertEqual(p.PICK_COUNT, 3)
        self.assertEqual(pfo_main.PICK_COUNT, 2)  # PFO samotne zustava na 2 tipech
        self.assertEqual(Path(p.__file__).resolve(), Path(pfo_main.__file__).resolve())
        self.assertEqual((p.MIN_ODDS, p.MAX_ODDS, p.MIN_BOOKMAKERS, p.WINDOW, p.TIP, p.BET_ID),
                         (Decimal("1.70"), Decimal("2.00"), 3, timedelta(hours=24), "Over 2.5", 5))
        self.assertEqual(p.EXCLUDED_COUNTRIES, pfo_main.EXCLUDED_COUNTRIES)
        self.assertEqual(p.EXCLUDED_LEAGUE.pattern, pfo_main.EXCLUDED_LEAGUE.pattern)
        self.assertEqual(p.EXCLUDED_ROUND.pattern, pfo_main.EXCLUDED_ROUND.pattern)

    def test_same_ranking_527(self):
        self.assertEqual(u.pfo.RANKING_FILE.resolve(), (ROOT / "pfo" / "league_ranking.json").resolve())
        ranking = u.pfo.load_ranking()
        self.assertEqual(len(ranking), 527)
        self.assertEqual(ranking, pfo_main.load_ranking())


class PfoDedupTests(unittest.TestCase):
    def test_same_team_formatting(self):
        same = [("Sutton Utd", "Sutton United"), ("MVV", "MVV Maastricht"), ("FC OSS", "TOP Oss"),
                ("Viitorul \u015eelimb\u0103r", "VIITORUL SELIMBAR"), ("Bayern M\u00fcnchen", "FC Bayern Munchen"),
                ("Legia Warszawa", "Legia Warsaw"), ("\u0141\u00f3dzki KS", "LKS Lodz"), ("Man Utd", "Manchester United"),
                ("Kidderminster Harriers", "Kidderminster")]
        for a, b in same:
            self.assertTrue(u.same_team(a, b), (a, b))
        for a, b in [("Arsenal", "Chelsea"), ("Real Madrid", "Real Betis"), ("FC Porto", "FC Barcelona"),
                     ("Sporting CP", "Sporting Gijon"), ("", "MVV")]:
            self.assertFalse(u.same_team(a, b), (a, b))

    def test_pfo_teams_parsing(self):
        self.assertEqual(u.pfo_teams({"match": "MVV - FC OSS"}), ["MVV", "FC OSS"])
        self.assertEqual(u.pfo_teams({"match": "A vs B"}), ["A", "B"])
        self.assertEqual(u.pfo_teams({"match": "Odd"}), ["Odd"])

    def test_exclude_pfo_matches_any_formatting(self):
        by_league = {
            1: [cand(11, 1, "MVV Maastricht", "TOP Oss"), cand(12, 1, "Jong PSV", "Helmond Sport")],
            2: [cand(21, 2, "Kidderminster", "Sutton United")],  # prohozene a jinak zapsane tymy
            3: [cand(31, 3, "Arsenal", "Chelsea")],
        }
        stats = {}
        removed = u.exclude_pfo_matches(by_league, PFO_TIPS, stats, log=lambda *_: None)
        self.assertEqual(removed, 2)
        self.assertEqual({k: [c["fixture_id"] for c in v] for k, v in by_league.items()}, {1: [12], 3: [31]})
        self.assertEqual(stats["zapas je v tips.json (PFO)"], 2)

    def test_read_pfo_tips(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "tips.json"
            path.write_text("[]", encoding="utf-8")
            self.assertEqual(u.read_pfo_tips(path), [])
            for bad in ('{"a": 1}', "[{\"league\": \"x\"}]", "[1]", "nejson"):
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    u.read_pfo_tips(path)
            with self.assertRaises(OSError):
                u.read_pfo_tips(Path(d) / "chybi.json")

    def test_repository_tips_json_is_readable(self):
        self.assertIsInstance(u.read_pfo_tips(ROOT / "tips.json"), list)


class PfoLeagueTests(unittest.TestCase):
    def ids(self, leagues):
        return [(l["league_id"], l["country"]) for l in leagues]

    def test_same_name_leagues_exist_in_ranking(self):
        ranking = {l["league_id"]: (l["country"], l["league"]) for l in u.pfo.load_ranking()}
        self.assertEqual(ranking[89], ("Netherlands", "Eerste Divisie"))
        self.assertEqual(ranking[568], ("Suriname", "Eerste Divisie"))
        self.assertEqual(ranking[43], ("England", "National League"))
        self.assertEqual(ranking[588], ("Myanmar", "National League"))

    def test_identifies_league_id_and_country_from_fixtures(self):
        leagues = u.identify_pfo_leagues([NL_TIP, EN_TIP], SAME_NAME_FIXTURES, SAME_NAME_IDS)
        self.assertEqual(self.ids(leagues), [(89, "Netherlands"), (43, "England")])

    def test_same_name_league_in_other_country_stays(self):
        by_league = u.pfo.filter_fixtures(SAME_NAME_FIXTURES, SAME_NAME_IDS, NOW, {})
        leagues = u.identify_pfo_leagues([NL_TIP, EN_TIP], SAME_NAME_FIXTURES, SAME_NAME_IDS)
        stats = {}
        u.exclude_pfo_matches(by_league, [NL_TIP, EN_TIP], stats, log=lambda *_: None)
        u.exclude_pfo_leagues(by_league, leagues, stats, log=lambda *_: None)
        self.assertEqual({k: [c["fixture_id"] for c in v] for k, v in by_league.items()}, {568: [3], 588: [5]})
        self.assertEqual(stats, {"zapas je v tips.json (PFO)": 2, "soutez je v tips.json (PFO)": 2})

    def test_all_matches_of_pfo_league_excluded_even_other_teams(self):
        by_league = {1: [cand(11, 1, "Jong PSV", "Helmond Sport"), cand(12, 1, "Den Bosch", "Emmen", 3),
                         cand(13, 1, "Roda JC", "Vitesse", 20)],
                     2: [cand(21, 2, "X", "Y")]}
        stats, logs = {}, []
        self.assertEqual(u.exclude_pfo_leagues(by_league, [pfo_league(1)], stats, log=logs.append), 3)
        self.assertEqual(list(by_league), [2])
        self.assertEqual(stats["soutez je v tips.json (PFO)"], 3)
        self.assertEqual(len(logs), 3)
        self.assertEqual(u.exclude_pfo_leagues(by_league, [], {}, log=lambda *_: None), 0)
        self.assertEqual(list(by_league), [2])

    def test_formatting_differences_need_same_kickoff(self):
        fuzzy = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV Maastricht", "TOP Oss", K)]
        self.assertEqual(self.ids(u.identify_pfo_leagues([NL_TIP], fuzzy, {89})), [(89, "Netherlands")])
        later = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV Maastricht", "TOP Oss", K + timedelta(hours=2))]
        with self.assertRaises(ValueError):
            u.identify_pfo_league(NL_TIP, later)

    def test_exact_names_win_over_formatting_match(self):
        fixtures = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV", "FC Oss", K + timedelta(minutes=30)),
                    fx(2, 568, "eerste  divisie", "Suriname", "MVV Maastricht", "TOP Oss", K)]
        self.assertEqual(u.identify_pfo_league(NL_TIP, fixtures)["league_id"], 89)

    def test_league_name_must_match(self):
        other = [fx(1, 90, "KNVB Beker", "Netherlands", "MVV", "FC Oss", K)]
        with self.assertRaises(ValueError):
            u.identify_pfo_league(NL_TIP, other)

    def test_ambiguous_league_raises(self):
        both = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV", "FC Oss", K),
                fx(9, 568, "Eerste Divisie", "Suriname", "MVV", "FC Oss", K)]
        with self.assertRaisesRegex(ValueError, "vice soutezi"):
            u.identify_pfo_league(NL_TIP, both)
        fuzzy_both = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV Maastricht", "TOP Oss", K),
                      fx(9, 568, "Eerste Divisie", "Suriname", "M.V.V.", "Oss", K)]
        with self.assertRaisesRegex(ValueError, "vice soutezi"):
            u.identify_pfo_league(NL_TIP, fuzzy_both)

    def test_missing_fixture_raises(self):
        with self.assertRaisesRegex(ValueError, "zapas nenalezen"):
            u.identify_pfo_leagues([NL_TIP], [], SAME_NAME_IDS)
        with self.assertRaisesRegex(ValueError, "zapas nenalezen"):
            u.identify_pfo_leagues([NL_TIP, EN_TIP], SAME_NAME_FIXTURES[:3], SAME_NAME_IDS)

    def test_league_outside_ranking_raises(self):
        with self.assertRaisesRegex(ValueError, "neni v zebricku"):
            u.identify_pfo_leagues([NL_TIP], SAME_NAME_FIXTURES, {568, 43, 588})

    def test_no_pfo_tips(self):
        self.assertEqual(u.identify_pfo_leagues([], SAME_NAME_FIXTURES, SAME_NAME_IDS), [])

    def test_read_pfo_tips_requires_league_and_kickoff(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "tips.json"
            for bad in [dict(NL_TIP, kickoff="2026-12-19T20:00:00"), dict(NL_TIP, kickoff="zitra"),
                        dict(NL_TIP, league=""), {k: v for k, v in NL_TIP.items() if k != "kickoff"}]:
                path.write_text(json.dumps([bad]), encoding="utf-8")
                with self.assertRaises(ValueError):
                    u.read_pfo_tips(path)

    def test_pfo_kickoff_utc(self):
        self.assertEqual(u.pfo_kickoff(PFO_TIPS[0]), datetime(2026, 12, 19, 19, 0, tzinfo=timezone.utc))
        self.assertEqual(u.pfo_kickoff(NL_TIP), K)

    def test_fetch_pfo_fixtures_only_uncovered_days(self):
        calls = []

        class Api:
            def get(self, path, params):
                calls.append((path, params))
                return {"response": [fx(7, 89, "Eerste Divisie", "Netherlands", "A", "B", K)]}
        old = pfo_tip("Eerste Divisie", "A - B", NOW - timedelta(days=2))
        self.assertEqual(u.fetch_pfo_fixtures(Api(), [NL_TIP, EN_TIP], NOW), [])
        self.assertEqual(calls, [])
        self.assertEqual(len(u.fetch_pfo_fixtures(Api(), [NL_TIP, old], NOW)), 1)
        self.assertEqual(calls, [("fixtures", {"date": "2026-12-17", "timezone": "UTC"})])


class SelectionTests(unittest.TestCase):
    def test_pfo_rules_three_picks_without_pfo_match(self):
        ranking = [league(1, 90), league(2, 80), league(3, 70), league(4, 60), league(5, 50)]
        by_league = {
            1: [cand(11, 1, "MVV", "FC OSS", 2), cand(12, 1, "Jong PSV", "Helmond Sport", 3)],
            2: [cand(21, 2, "X", "Y", 2), cand(22, 2, "Z", "W", 1)],
            3: [cand(31, 3, "Q", "R", 2)],
            4: [cand(41, 4, "S", "T", 2)],
            5: [cand(51, 5, "U", "V", 2)],
        }
        odds = {11: ["1.95"] * 5, 12: ["1.80"] * 3, 21: ["1.75"] * 3, 22: ["1.90", "1.90"],
                31: ["2.10"] * 3, 41: ["1.70", "1.75", "2.30"], 51: ["1.85"] * 3}
        calls = []

        def fetch(fid):
            calls.append(fid)
            return u.pfo.over25_odds(odds_response(*odds.get(fid, [])))

        u.exclude_pfo_matches(by_league, PFO_TIPS, {}, log=lambda *_: None)
        scored = []
        picks = u.pfo.select(ranking, by_league, fetch, {}, log=lambda *_: None, scorer=passing_scorer(scored))
        self.assertEqual([p["fixture_id"] for p in picks], [12, 21, 41])
        self.assertEqual(scored, [(1, [12]), (2, [21]), (4, [41])])  # hodnoti se i jediny vyhovujici zapas
        self.assertNotIn(11, calls)  # zapas z tips.json se vubec neposuzuje
        self.assertNotIn(51, calls)  # po 3 tipech vyber konci
        tips = u.fmt(picks)
        self.assertEqual([t.get("locked", False) for t in tips], [False, False, True])
        self.assertEqual(tips[2]["Odds"], "1.75")

    def test_no_pick_from_pfo_league_even_other_teams(self):
        ranking = [league(1, 90), league(2, 80), league(3, 70), league(4, 60), league(5, 50)]
        by_league = {
            1: [cand(11, 1, "Jong PSV", "Helmond Sport", 2), cand(12, 1, "Den Bosch", "Emmen", 3)],
            2: [cand(21, 2, "X", "Y", 2)],
            3: [cand(31, 3, "Q", "R", 2)],
            4: [cand(41, 4, "S", "T", 2), cand(42, 4, "S2", "T2", 3)],
            5: [cand(51, 5, "U", "V", 2)],
        }
        calls = []

        def fetch(fid):
            calls.append(fid)
            return u.pfo.over25_odds(odds_response("1.95", "1.95", "1.95"))

        stats = {}
        u.exclude_pfo_matches(by_league, PFO_TIPS, stats, log=lambda *_: None)
        u.exclude_pfo_leagues(by_league, [pfo_league(1)], stats, log=lambda *_: None)
        scored = []
        picks = u.pfo.select(ranking, by_league, fetch, stats, log=lambda *_: None, scorer=passing_scorer(scored))
        self.assertEqual([p["fixture_id"] for p in picks], [21, 31, 41])
        # soutez z tips.json se neskoruje; shoda -> drivejsi vykop
        self.assertEqual(scored, [(2, [21]), (3, [31]), (4, [41, 42])])
        self.assertEqual(len({p["league_id"] for p in picks}), len(picks))  # max. 1 zapas ze souteze
        self.assertFalse({11, 12} & set(calls))
        self.assertEqual(stats["soutez je v tips.json (PFO)"], 2)

    def test_too_few_matches_without_relaxation(self):
        ranking = [league(1, 90), league(2, 80), league(3, 70)]
        by_league = {
            1: [cand(11, 1, "Jong PSV", "Helmond Sport", 2)],
            2: [cand(21, 2, "X", "Y", 2), cand(22, 2, "Z", "W", 3)],
            3: [cand(31, 3, "Q", "R", 2)],
        }
        odds = {11: ["1.85"] * 3, 21: ["1.85"] * 3, 22: ["1.80"] * 3, 31: ["2.10"] * 3}
        u.exclude_pfo_leagues(by_league, [pfo_league(1)], {}, log=lambda *_: None)
        picks = u.pfo.select(ranking, by_league, lambda fid: u.pfo.over25_odds(odds_response(*odds[fid])), {},
                             log=lambda *_: None, scorer=passing_scorer())
        self.assertEqual([p["fixture_id"] for p in picks], [21])  # 2. zapas ze stejne souteze se nepridava
        tips = u.fmt(picks)
        self.assertEqual(len(tips), 1)
        self.assertNotIn("locked", tips[0])

    def test_threshold_skip_continue_and_underfill_with_pfo_rules(self):
        """Soutez PFO vyloucena; soutez 2 (80 %, min. 84): nejlepsi 83.999 -> preskocena; soutez 3 (min. 74)
        jediny zapas presne 74.0 -> vybran; soutez 4: 63.9 < 64 -> preskocena; mene nez 3 tipy bez uvolneni."""
        ranking = [league(1, 90), league(2, 80), league(3, 70), league(4, 60)]
        by_league = {1: [cand(11, 1, "Jong PSV", "Helmond Sport", 2)],
                     2: [cand(21, 2, "X", "Y", 2), cand(22, 2, "Z", "W", 3)],
                     3: [cand(31, 3, "Q", "R", 2)], 4: [cand(41, 4, "S", "T", 2)]}
        scores = {21: 83.999, 22: 70.0, 31: 74.0, 41: 63.9}
        scored, lines, tally = [], [], over_score.new_tally()

        def scorer(lg, cands):
            scored.append((lg["league_id"], [c["fixture_id"] for c in cands]))
            base = over_score.compute(3, lg["over"] / lg["played"], None, None, None, [], [], 0)
            return [dict(base, score=scores[c["fixture_id"]], key=over_score.score_key(scores[c["fixture_id"]]))
                    for c in cands]
        u.exclude_pfo_leagues(by_league, [pfo_league(1)], {}, log=lambda *_: None)
        picks = u.pfo.select(ranking, by_league, lambda fid: u.pfo.over25_odds(odds_response("1.85", "1.85", "1.85")),
                             {}, log=lines.append, scorer=scorer, tally=tally)
        self.assertEqual([p["fixture_id"] for p in picks], [31])
        self.assertEqual(scored, [(2, [21, 22]), (3, [31]), (4, [41])])
        self.assertEqual(tally, {"leagues": 3, "candidates": 4, "passed": 1, "skipped": 2, "picked": 1})
        log = "\n".join(lines)
        self.assertIn("SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 83.9990 (X - Y) < pozadovane 84.0000", log)
        self.assertIn("vybran nejvyssi OVER SCORE (1 vyhovujicich): Q - R | 74.0000 >= 74.0000", log)
        tips = u.fmt(picks)
        self.assertEqual(len(tips), 1)
        self.assertNotIn("locked", tips[0])


def run(state="completed", conclusion="success", created="2026-12-19T06:41:00Z", rid=1, event="schedule"):
    return {"id": rid, "run_number": rid, "event": event, "status": state, "conclusion": conclusion,
            "created_at": created}


def steps(commit):
    return [{"name": "Generovat tips.json", "conclusion": "success"},
            {"name": "Commit a push tips.json", "conclusion": commit}]


class PfoGateTests(unittest.TestCase):
    def state(self, runs, commits):
        return u.pfo_run_state(runs, lambda r: steps(commits[r["id"]]), NOW.date())[0]

    def test_states(self):
        self.assertEqual(self.state([run()], {1: "success"}), "ok")
        self.assertEqual(self.state([run(state="in_progress", conclusion=None)], {}), "pending")
        self.assertEqual(self.state([run(created="2026-12-18T06:40:00Z")], {1: "success"}), "missing")
        self.assertEqual(self.state([], {}), "missing")
        self.assertEqual(self.state([run(conclusion="failure")], {1: "success"}), "failed")
        self.assertEqual(self.state([run(conclusion="cancelled")], {1: "skipped"}), "failed")
        self.assertEqual(self.state([run()], {1: None}), "failed")  # krok commitu nenalezen

    def test_dry_run_is_ignored_newest_real_run_decides(self):
        dry = run(rid=2, created="2026-12-19T09:00:00Z", event="workflow_dispatch")
        self.assertEqual(self.state([dry, run(rid=1)], {1: "success", 2: "skipped"}), "ok")
        self.assertEqual(self.state([dry], {2: "skipped"}), "missing")
        failed_later = run(rid=3, conclusion="failure", created="2026-12-19T08:00:00Z")
        self.assertEqual(self.state([run(rid=1), failed_later], {1: "success", 3: "success"}), "failed")

    def wait(self, responses, max_polls=200):
        clock = [NOW]
        sleeps = []

        def fetch_runs(_day):
            item = responses.pop(0) if len(responses) > 1 else responses[0]
            if isinstance(item, Exception):
                raise item
            return item

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += timedelta(seconds=seconds)
            if len(sleeps) > max_polls:
                raise AssertionError("nekonecne cekani")
        code = u.wait_for_pfo(fetch_runs, lambda r: steps("success"), lambda: clock[0], sleep, log=lambda *_: None)
        return code, len(sleeps)

    def test_wait_until_pfo_finishes(self):
        pending = [run(state="in_progress", conclusion=None)]
        self.assertEqual(self.wait([[], OSError("sit"), pending, [run()]]), (0, 3))

    def test_wait_timeout_and_failure(self):
        code, polls = self.wait([[]])
        self.assertEqual(code, 1)
        self.assertEqual(polls, u.PFO_WAIT // timedelta(seconds=u.PFO_POLL_SECONDS))
        self.assertEqual(self.wait([[run(conclusion="failure")]]), (1, 0))

    def test_check_pfo_requires_token(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "", "GITHUB_REPOSITORY": ""}):
            self.assertEqual(u.check_pfo(log=lambda *_: None), 1)


def hockey_tip(league_name, match, kickoff, odds="1.80"):
    """Hokejovy tip PFO TOP 6 ve formatu tips.json (stejna pole, tip Over 5.5)."""
    return dict(pfo_tip(league_name, match, kickoff, odds), tip="Over 5.5")


class PfoSportSplitTests(unittest.TestCase):
    def test_tip_texts_match_pfo(self):
        self.assertEqual(u.PFO_FOOTBALL_TIP, u.pfo.TIP)
        self.assertEqual(u.PFO_FOOTBALL_TIP, pfo_main.TIP)
        self.assertEqual(u.PFO_HOCKEY_TIP, "Over 5.5")

    def test_split_by_tip_text(self):
        fb, hk = pfo_tip("L", "A - B", K), hockey_tip("NHL", "Detroit Red Wings - Carolina Hurricanes", K)
        self.assertEqual(u.split_pfo_tips([fb]), ([fb], []))
        self.assertEqual(u.split_pfo_tips([hk]), ([], [hk]))
        self.assertEqual(u.split_pfo_tips([hk, fb, hk]), ([fb], [hk, hk]))
        self.assertEqual(u.split_pfo_tips([]), ([], []))

    def test_unknown_tip_is_error(self):
        for bad in ("Over 3.5", "over 2.5", "Over 2.5 ", "Under 5.5", "", None):
            with self.subTest(tip=bad):
                with self.assertRaisesRegex(ValueError, "neznamy tip"):
                    u.split_pfo_tips([pfo_tip("L", "A - B", K), dict(pfo_tip("L", "C - D", K), tip=bad)])
        with self.assertRaisesRegex(ValueError, "neznamy tip"):
            u.split_pfo_tips([{k: v for k, v in pfo_tip("L", "A - B", K).items() if k != "tip"}])

    def test_read_pfo_tips_accepts_hockey(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "tips.json"
            tips = [hockey_tip("NHL", "Detroit Red Wings - Carolina Hurricanes", K), pfo_tip("Premier League", "Ipswich - Chelsea", K)]
            p.write_text(json.dumps(tips, indent=2, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(u.read_pfo_tips(p), tips)


class MainTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.fotbal = d / "fotbal.json"
        self.fotbal.write_text(ORIGINAL, encoding="utf-8")
        self.tips = d / "tips.json"
        self.calls = []
        self.now = datetime.now(timezone.utc)
        self.k = datetime.fromtimestamp(int((self.now + timedelta(hours=6)).timestamp()), timezone.utc)
        self.ids = [l["league_id"] for l in u.pfo.load_ranking()[:5]]
        # Tip PFO v soutezi ids[0]; v /fixtures je zapsan odlisne (M.V.V. - Oss).
        self.write_pfo([pfo_tip("L0", "MVV - FC OSS", self.k)])

    def tearDown(self):
        self.dir.cleanup()

    def write_pfo(self, tips):
        self.tips.write_text(json.dumps(tips, indent=2, ensure_ascii=False), encoding="utf-8")

    def default_fixtures(self):
        return [fx(1, self.ids[0], "L0", "Spain", "M.V.V.", "Oss", self.k, ids=(90, 91), season=2026)] + [
            fx(i + 2, lid, f"L{i}", "Spain", f"Home{i}", f"Away{i}", self.k, ids=(10 * i + 1, 10 * i + 2), season=2026)
            for i, lid in enumerate(self.ids)]

    def fake_api(self, fail=False, fixtures=None, odds=None, seasons=None, h2h=None, fail_history=False):
        test = self
        fixtures = self.default_fixtures() if fixtures is None else fixtures
        seasons = over_history(fixtures, self.now) if seasons is None else seasons
        odds = odds or {}

        class FakeApi(u.pfo.Api):
            def get(self, path, params):
                self.count += 1
                test.calls.append((path, params))
                history = path == "fixtures/headtohead" or (path == "fixtures" and "league" in params)
                if fail or (fail_history and history):
                    raise u.pfo.ApiError("HTTP 500 (po 3 pokusech)")
                if path == "fixtures/headtohead":
                    return {"response": (h2h or {}).get(params["h2h"], [])}
                if path == "fixtures" and "league" in params:
                    return {"response": (seasons or {}).get((params["league"], params["season"]), [])}
                if path == "fixtures":
                    return {"response": fixtures}
                return {"response": odds_response(*odds.get(params["fixture"], ("1.80", "1.85", "1.90")))}
        return FakeApi

    def odds_calls(self):
        return {params["fixture"] for path, params in self.calls if path == "odds"}

    def history_calls(self):
        return [(path, dict(params)) for path, params in self.calls
                if path == "fixtures/headtohead" or (path == "fixtures" and "league" in params)]

    def over_score_setup(self):
        """ids[0] = soutez z tips.json (2 zapasy, nesmi se skorovat), ids[1] = 2 vyhovujici (golovejsi
        ma nizsi kurz), ids[2] = jediny vyhovujici bez historie (neutralni -> pod hranici), ids[3] = 2 vyhovujici
        bez historie (pod hranici), ids[4] = 2 vyhovujici, T13-T14 s Over historii."""
        k, ids = self.k, self.ids

        def m(fid, i, h, a, hours=0):
            return fx(fid, ids[i], f"L{i}", "Spain", f"T{h}", f"T{a}", k + timedelta(hours=hours), ids=(h, a), season=2026)

        fixtures = [fx(1, ids[0], "L0", "Spain", "M.V.V.", "Oss", k, ids=(90, 91), season=2026), m(2, 0, 92, 93),
                    m(101, 1, 1, 2), m(102, 1, 3, 4, 1), m(201, 2, 5, 6), m(202, 2, 7, 8),
                    m(301, 3, 9, 10), m(302, 3, 11, 12, 1), m(401, 4, 13, 14), m(402, 4, 15, 16)]
        odds = {101: ["1.72"] * 3, 102: ["1.98"] * 3, 201: ["1.80"] * 3, 202: ["2.20"] * 3,
                301: ["1.80"] * 3, 302: ["1.90"] * 3}
        hist = []
        for i in range(5):
            ts = self.now - timedelta(days=7 * (i + 1))
            for fid, h, a, g in ((1000, 1, 99, (3, 1)), (1010, 99, 2, (2, 2)), (1020, 3, 99, (1, 0)), (1030, 99, 4, (0, 0))):
                hist.append(fx(fid + i, ids[1], "L1", "Spain", "x", "y", ts, status="FT", ids=(h, a), season=2026, goals=g))
        seasons = over_history([m(401, 4, 13, 14)], self.now)
        seasons[(ids[1], 2026)] = hist
        return fixtures, odds, seasons

    def run_main(self, api, env=None, first_live=date(2000, 1, 1), argv=()):
        environ = {"API_FOOTBALL_KEY1": "test", "DRY_RUN": ""}
        environ.update(env or {})
        with mock.patch.object(u, "OUTPUT_APP1", self.fotbal), mock.patch.object(u, "PFO_TIPS_FILE", self.tips), \
                mock.patch.object(u.pfo, "Api", api), mock.patch.object(u, "FIRST_LIVE_DATE", first_live), \
                mock.patch.dict("os.environ", environ), mock.patch("builtins.print") as printed, \
                contextlib.redirect_stdout(io.StringIO()) as log:
            code = u.main(list(argv))
        # log vyberu jde pres vychozi log=print (puvodni print) -> stdout
        self.out = "\n".join(" ".join(map(str, c.args)) for c in printed.call_args_list) + "\n" + log.getvalue()
        return code

    def published(self):
        return json.loads(self.fotbal.read_text(encoding="utf-8"))

    def test_end_to_end_offline(self):
        self.assertEqual(self.run_main(self.fake_api()), 0)
        raw = self.fotbal.read_text(encoding="utf-8")
        tips = json.loads(raw)
        self.assertEqual(len(tips), 3)
        # Soutez L0 z tips.json je vyloucena cela - i zapas Home0 s jinymi tymy.
        self.assertEqual([t["Match"] for t in tips], ["Home1 vs Away1", "Home2 vs Away2", "Home3 vs Away3"])
        self.assertEqual([t["League"] for t in tips], ["L1", "L2", "L3"])
        self.assertEqual([list(t) for t in tips], [["League", "Match", "Tip", "Odds", "Date"]] * 2
                         + [["League", "Match", "Tip", "Odds", "Date", "locked"]])
        self.assertTrue(all(t["Tip"] == "Over 2.5" and t["Odds"] == "1.85" for t in tips))
        self.assertTrue(all(t["Date"].endswith("+00:00") for t in tips))
        self.assertEqual(raw, u.dumps_tips(tips))
        self.assertFalse({1, 2} & self.odds_calls())  # zapas ani soutez z tips.json se neposuzuji

    def test_empty_pfo_tips_excludes_nothing(self):
        self.write_pfo([])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], ["M.V.V. vs Oss", "Home1 vs Away1", "Home2 vs Away2"])

    def test_same_name_league_in_other_country_is_allowed(self):
        self.write_pfo([pfo_tip("Eerste Divisie", "MVV - FC Oss", self.k)])
        fixtures = [fx(1, 89, "Eerste Divisie", "Netherlands", "MVV", "FC Oss", self.k),
                    fx(2, 89, "Eerste Divisie", "Netherlands", "Jong PSV", "Helmond Sport", self.k),
                    fx(3, 568, "Eerste Divisie", "Suriname", "Inter Moengotapoe", "Robinhood", self.k, ids=(5, 6),
                       season=2026)]
        self.assertEqual(self.run_main(self.fake_api(fixtures=fixtures)), 0)
        self.assertEqual(self.published(), [{"League": "Eerste Divisie", "Match": "Inter Moengotapoe vs Robinhood",
                                             "Tip": "Over 2.5", "Odds": "1.85", "Date": self.k.isoformat()}])
        self.assertEqual(self.odds_calls(), {3})

    def test_insufficient_matches_publishes_only_available(self):
        # ids[0]: vyborny kurz, ale soutez z tips.json; ostatni souteze kurzove nevyhovuji.
        odds = {2: ["1.95"] * 3, 3: ["1.80"] * 3, 4: ["2.10"] * 3, 5: ["1.60"] * 3, 6: ["1.90", "1.90"]}
        self.assertEqual(self.run_main(self.fake_api(odds=odds)), 0)
        tips = self.published()
        self.assertEqual([t["Match"] for t in tips], ["Home1 vs Away1"])
        self.assertNotIn("locked", tips[0])
        self.assertFalse({1, 2} & self.odds_calls())

    def test_unidentified_pfo_league_blocks_publication(self):
        self.write_pfo([pfo_tip("L0", "Sutton Utd - Kidderminster Harriers", self.k)])
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.odds_calls(), set())

    def test_ambiguous_pfo_league_blocks_publication(self):
        fixtures = self.default_fixtures() + [fx(99, self.ids[1], "L0", "Chile", "MVV Maastricht", "TOP Oss", self.k)]
        self.assertEqual(self.run_main(self.fake_api(fixtures=fixtures)), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.odds_calls(), set())

    def test_not_live_before_first_date(self):
        tomorrow = (self.now + timedelta(days=1)).date()
        self.assertEqual(self.run_main(self.fake_api(), first_live=tomorrow), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.calls, [])

    def test_dry_run_writes_nothing(self):
        tomorrow = (self.now + timedelta(days=1)).date()
        self.assertEqual(self.run_main(self.fake_api(), first_live=tomorrow, argv=["--dry-run"]), 0)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)

    def test_technical_error_keeps_fotbal_json(self):
        self.assertEqual(self.run_main(self.fake_api(fail=True)), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)

    def test_over_score_selection_end_to_end(self):
        fixtures, odds, seasons = self.over_score_setup()
        self.assertEqual(self.run_main(self.fake_api(fixtures=fixtures, odds=odds, seasons=seasons)), 0)
        raw = self.fotbal.read_text(encoding="utf-8")
        tips = json.loads(raw)
        # ids[1]: vyssi OVER SCORE (kurz 1.72) misto vyssiho kurzu 1.98; ids[2] a ids[3] bez historie pod hranici
        # -> preskoceny; ids[4]: T13-T14 s Over historii
        self.assertEqual([t["Match"] for t in tips], ["T1 vs T2", "T13 vs T14"])
        self.assertEqual([t["Odds"] for t in tips], ["1.72", "1.85"])
        self.assertEqual([list(t) for t in tips], [["League", "Match", "Tip", "Odds", "Date"]] * 2)  # bez locked
        self.assertEqual(raw, u.dumps_tips(tips))
        ids = self.ids
        # predchozi sezona jen pro souteze, kde nekteremu tymu chybi poslednich 5 zapasu
        self.assertEqual(self.history_calls(), [
            ("fixtures", {"league": ids[1], "season": 2026}),
            ("fixtures/headtohead", {"h2h": "1-2"}), ("fixtures/headtohead", {"h2h": "3-4"}),
            ("fixtures", {"league": ids[2], "season": 2026}), ("fixtures", {"league": ids[2], "season": 2025}),
            ("fixtures/headtohead", {"h2h": "5-6"}),
            ("fixtures", {"league": ids[3], "season": 2026}), ("fixtures", {"league": ids[3], "season": 2025}),
            ("fixtures/headtohead", {"h2h": "9-10"}), ("fixtures/headtohead", {"h2h": "11-12"}),
            ("fixtures", {"league": ids[4], "season": 2026}), ("fixtures", {"league": ids[4], "season": 2025}),
            ("fixtures/headtohead", {"h2h": "13-14"}), ("fixtures/headtohead", {"h2h": "15-16"})])
        self.assertFalse({1, 2} & self.odds_calls())  # zapas ani soutez PFO se neposuzuji

    def test_over_score_history_error_keeps_fotbal_json(self):
        fixtures, odds, seasons = self.over_score_setup()
        self.assertEqual(self.run_main(self.fake_api(fixtures=fixtures, odds=odds, seasons=seasons,
                                                     fail_history=True)), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(len(self.history_calls()), 1)
        self.assertIn("dodatecnych API pozadavku na OVER SCORE 1", self.out)  # souhrn i pri technicke chybe

    def test_single_candidates_scored_against_threshold(self):
        """Jediny vyhovujici zapas se nove hodnoti: T1-T2 (Over historie) splni hranici, T5-T6 a T9-T10
        bez historie (neutralni = golovost souteze) nesplni -> souteze preskoceny, pokracuje se ids[4]."""
        fixtures, odds, seasons = self.over_score_setup()
        odds.update({102: ["2.01"] * 3, 302: ["1.90", "1.90"]})
        self.assertEqual(self.run_main(self.fake_api(fixtures=fixtures, odds=odds, seasons=seasons)), 0)
        self.assertEqual([t["Match"] for t in self.published()], ["T1 vs T2", "T13 vs T14"])
        self.assertRegex(self.out, r"T5 - T6 \| median 1\.80 \| .* \| SKIP \| nevybran")
        self.assertIn("SOUTEZ PRESKOCENA: nejvyssi OVER SCORE", self.out)
        self.assertIn("OVER SCORE souhrn: hodnocenych soutezi 4 | hodnocenych kandidatu 5 (PASS 2, SKIP 3) | "
                      "preskocenych soutezi 2 | vybranych zapasu 2 | dodatecnych API pozadavku na OVER SCORE "
                      f"{len(self.history_calls())}", self.out)
        ids = self.ids
        self.assertEqual(self.history_calls()[:2], [("fixtures", {"league": ids[1], "season": 2026}),
                                                    ("fixtures/headtohead", {"h2h": "1-2"})])
        self.assertIn(("fixtures/headtohead", {"h2h": "9-10"}), self.history_calls())
        self.assertNotIn(("fixtures/headtohead", {"h2h": "11-12"}), self.history_calls())  # 302: 2 bookmakeri

    def test_invalid_or_missing_tips_json_blocks_publication(self):
        self.tips.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.tips.unlink()
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.calls, [])


    # --- tips.json PFO TOP 6 s hokejovymi tipy: hokej se ve fotbale nehleda a vyber UFO neovlivni ---
    EXPECTED_EMPTY = ["M.V.V. vs Oss", "Home1 vs Away1", "Home2 vs Away2"]       # bez vyrazeni
    EXPECTED_FOOTBALL = ["Home1 vs Away1", "Home2 vs Away2", "Home3 vs Away3"]   # vyrazena soutez L0

    def fixture_days(self):
        return sorted(params["date"] for path, params in self.calls if path == "fixtures" and "date" in params)

    def test_hockey_only_tips_exclude_nothing(self):
        far = self.k + timedelta(days=3)  # den mimo okno - hokejovy tip nesmi vyvolat stahovani /fixtures
        self.write_pfo([hockey_tip("NHL", "Detroit Red Wings - Carolina Hurricanes", self.k),
                        hockey_tip("AHL", "Laval Rocket - Belleville Senators", far)])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], self.EXPECTED_EMPTY)
        self.assertNotIn(far.astimezone(u.pfo.PRAGUE).date().isoformat(), self.fixture_days())
        self.assertIn("(0 fotbal, 2 hokej)", self.out)

    def test_mixed_tips_exclude_only_football(self):
        self.write_pfo([hockey_tip("NHL", "Detroit Red Wings - Carolina Hurricanes", self.k),
                        pfo_tip("L0", "MVV - FC OSS", self.k)])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], self.EXPECTED_FOOTBALL)
        self.assertFalse({1, 2} & self.odds_calls())
        self.assertIn("(1 fotbal, 1 hokej)", self.out)

    def test_hockey_tip_with_same_league_and_team_names_is_ignored(self):
        # Hokejovy tip se stejnym nazvem souteze (L1) i tymu jako fotbalovy zapas = jina soutez jineho sportu.
        self.write_pfo([pfo_tip("L0", "MVV - FC OSS", self.k), hockey_tip("L1", "Home1 - Away1", self.k),
                        hockey_tip("L2", "Home2 HC - Away2 Hockey", self.k)])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], self.EXPECTED_FOOTBALL)

    def test_hockey_tip_identical_to_football_fixture_except_tip(self):
        # tips.json nema league ID; hokejovy tip shodny se zapasem a soutezi fotbalu (stejne ID by mela jen v API) nevyradi nic.
        self.write_pfo([hockey_tip("L0", "M.V.V. - Oss", self.k)])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], self.EXPECTED_EMPTY)

    def test_empty_tips_json(self):
        self.write_pfo([])
        self.assertEqual(self.run_main(self.fake_api()), 0)
        self.assertEqual([t["Match"] for t in self.published()], self.EXPECTED_EMPTY)
        self.assertIn("(0 fotbal, 0 hokej)", self.out)

    def test_unknown_tip_blocks_publication(self):
        self.write_pfo([pfo_tip("L0", "MVV - FC OSS", self.k), dict(pfo_tip("NHL", "X - Y", self.k), tip="Over 6.5")])
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.calls, [])
        self.assertIn("neznamy tip", self.out)

    def test_football_tip_still_must_be_identified(self):
        self.write_pfo([hockey_tip("NHL", "Detroit Red Wings - Carolina Hurricanes", self.k),
                        pfo_tip("L0", "Sutton Utd - Kidderminster Harriers", self.k)])
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.odds_calls(), set())


class WorkflowTests(unittest.TestCase):
    def test_ufo_runs_after_pfo_and_commits_only_fotbal_json(self):
        ufo = (ROOT / ".github" / "workflows" / "generate-tips.yml").read_text(encoding="utf-8")
        pfo = (ROOT / ".github" / "workflows" / "pfo-tips.yml").read_text(encoding="utf-8")
        self.assertIn("cron: '30 6 * * *'", pfo)
        self.assertIn("cron: '0 7 * * *'", ufo)
        self.assertIn("python generate_tips1.py --wait-pfo", ufo)
        self.assertIn("git add fotbal.json\n", ufo)
        self.assertNotIn("git add fotbal.json tips.json", ufo)
        self.assertIn(f"- name: {u.PFO_COMMIT_STEP}", pfo)


if __name__ == "__main__":
    unittest.main()