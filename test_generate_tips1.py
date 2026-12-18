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
        picks = u.pfo.select(ranking, by_league, fetch, {}, log=lambda *_: None)
        self.assertEqual([p["fixture_id"] for p in picks], [12, 21, 41])
        self.assertNotIn(11, calls)  # zapas z tips.json se vubec neposuzuje
        self.assertNotIn(51, calls)  # po 3 tipech vyber konci
        tips = u.fmt(picks)
        self.assertEqual([t.get("locked", False) for t in tips], [False, False, True])
        self.assertEqual(tips[2]["Odds"], "1.75")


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


class MainTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.fotbal = d / "fotbal.json"
        self.fotbal.write_text(ORIGINAL, encoding="utf-8")
        self.tips = d / "tips.json"
        self.tips.write_text(json.dumps(PFO_TIPS, indent=2), encoding="utf-8")
        self.calls = []
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        self.dir.cleanup()

    def fake_api(self, fail=False):
        test = self
        ranking = u.pfo.load_ranking()
        ids = [l["league_id"] for l in ranking[:5]]
        k = self.now + timedelta(hours=6)
        fixtures = [
            {"fixture": {"id": 1, "timestamp": int(k.timestamp()), "status": {"short": "NS"}},
             "league": {"id": ids[0], "name": "A", "country": "Spain", "round": "Regular Season - 1"},
             "teams": {"home": {"name": "M.V.V."}, "away": {"name": "Oss"}}},
        ] + [
            {"fixture": {"id": i + 2, "timestamp": int(k.timestamp()), "status": {"short": "NS"}},
             "league": {"id": lid, "name": f"L{i}", "country": "Spain", "round": "Regular Season - 1"},
             "teams": {"home": {"name": f"Home{i}"}, "away": {"name": f"Away{i}"}}}
            for i, lid in enumerate(ids)
        ]

        class FakeApi(u.pfo.Api):
            def get(self, path, params):
                self.count += 1
                test.calls.append((path, params))
                if fail:
                    raise u.pfo.ApiError("HTTP 500 (po 3 pokusech)")
                if path == "fixtures":
                    return {"response": fixtures}
                return {"response": odds_response("1.80", "1.85", "1.90")}
        return FakeApi

    def run_main(self, api, env=None, first_live=date(2000, 1, 1), argv=()):
        environ = {"API_FOOTBALL_KEY1": "test", "DRY_RUN": ""}
        environ.update(env or {})
        with mock.patch.object(u, "OUTPUT_APP1", self.fotbal), mock.patch.object(u, "PFO_TIPS_FILE", self.tips), \
                mock.patch.object(u.pfo, "Api", api), mock.patch.object(u, "FIRST_LIVE_DATE", first_live), \
                mock.patch.dict("os.environ", environ), mock.patch("builtins.print"):
            return u.main(list(argv))

    def test_end_to_end_offline(self):
        self.assertEqual(self.run_main(self.fake_api()), 0)
        raw = self.fotbal.read_text(encoding="utf-8")
        tips = json.loads(raw)
        self.assertEqual(len(tips), 3)
        self.assertEqual([t["Match"] for t in tips], ["Home0 vs Away0", "Home1 vs Away1", "Home2 vs Away2"])
        self.assertEqual([list(t) for t in tips], [["League", "Match", "Tip", "Odds", "Date"]] * 2
                         + [["League", "Match", "Tip", "Odds", "Date", "locked"]])
        self.assertTrue(all(t["Tip"] == "Over 2.5" and t["Odds"] == "1.85" for t in tips))
        self.assertTrue(all(t["Date"].endswith("+00:00") for t in tips))
        self.assertEqual(raw, u.dumps_tips(tips))
        self.assertNotIn(("odds", {"fixture": 1, "bet": 5}), self.calls)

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

    def test_invalid_or_missing_tips_json_blocks_publication(self):
        self.tips.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.tips.unlink()
        self.assertEqual(self.run_main(self.fake_api()), 1)
        self.assertEqual(self.fotbal.read_text(encoding="utf-8"), ORIGINAL)
        self.assertEqual(self.calls, [])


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