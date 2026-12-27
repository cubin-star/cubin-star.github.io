#!/usr/bin/env python3
"""Profi Football Overs - denni generator tips.json.

Vybere az 2 fotbalove zapasy Over 2.5 na nasledujicich 24 hodin a zapise je do
tips.json ve formatu, ktery cte produkcni aplikace (com.companyname.fotbal).

Pravidla vyberu:
- pouze zapasy se stavem NS a vykopem v intervalu (spusteni, spusteni + 24 h],
- pouze ligove souteze ze zebricku pfo/league_ranking.json (min. 30 historickych
  zapasu, serazeno podle historickeho podilu Over 2.5),
- vylouceno Rusko, Belorusko, Ukrajina, zeny, mladez, rezervy, pohary,
  play-off a pratelska utkani (B-tymy v beznych ligach jsou povoleny),
- kurz Over 2.5 z API-Football (bet 5): median pres min. 3 ruzne bookmakery
  v rozmezi 1.70-2.00 vcetne, porovnava se pred zaokrouhlenim,
- max. 1 zapas ze souteze; zebricek se prochazi od 1. mista a vyber konci
  po 2 zapasech. Pro vsechny vyhovujici zapasy souteze (1 i vice) se spocita
  OVER SCORE (over_score.py, OVER_SCORE.md); nejlepsi = nejvyssi skore, pri shode
  vyssi nezaokrouhleny median, drivejsi vykop, nizsi fixture ID. Vybere se jen
  kdyz OVER SCORE >= golovost souteze (100 * over / played) + 4.0 b., jinak se
  cela soutez preskoci a pokracuje se dalsi.

Vysledek je 2, 1 nebo 0 tipu (prazdne pole). Pri technicke chybe se novy vyber
nezapise; z tips.json se pouze odstrani jiz zahajene zapasy a skript skonci kodem 1.

Pouziti:  API_FOOTBALL_KEY1=... python pfo/generate_tips.py [--dry-run]
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import over_score  # noqa: E402  sdileny OVER SCORE (PFO, UFO, PHO)

BASE_URL = "https://v3.football.api-sports.io"
PFO_DIR = Path(__file__).resolve().parent
TIPS_FILE = PFO_DIR.parent / "tips.json"
RANKING_FILE = PFO_DIR / "league_ranking.json"
PRAGUE = ZoneInfo("Europe/Prague")

PICK_COUNT = 2
WINDOW = timedelta(hours=24)
BET_ID = 5
TIP = "Over 2.5"
MIN_ODDS = Decimal("1.70")
MAX_ODDS = Decimal("2.00")
MIN_BOOKMAKERS = 3
MIN_PLAYED = 30

MIN_INTERVAL = 0.26   # s mezi pozadavky -> max. 4 req/s a max. 231 req/min
MAX_REQUESTS = 500    # pojistka sdilene denni kvoty API_FOOTBALL_KEY1
RETRIES = 3
TIMEOUT = 30

EXCLUDED_COUNTRIES = {"russia", "belarus", "ukraine"}
EXCLUDED_LEAGUE = re.compile(
    r"women|femen|femin|frauen|damen|ladies|u-?1\d|u-?2[0-3]|youth|junior|juvenil|primavera"
    r"|reserve|\bcup\b|pokal|copa|coupe|coppa|ta[cç]a|beker|friendl|play-?offs?",
    re.I,
)
EXCLUDED_ROUND = re.compile(r"play-?offs?|liguilla|final|knockout|qualif", re.I)


class ApiError(Exception):
    """Technicka chyba API - vyber nelze overit."""


class Api:
    def __init__(self, key):
        self.key = key
        self.count = 0
        self.last = 0.0
        self.remaining_day = None
        self.limit_day = None

    def get(self, path, params):
        url = f"{BASE_URL}/{path}?{urllib.parse.urlencode(params)}"
        last_error = "?"
        for attempt in range(1, RETRIES + 1):
            if self.count >= MAX_REQUESTS:
                raise ApiError(f"prekrocen limit {MAX_REQUESTS} pozadavku na jeden beh")
            wait = self.last + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            self.count += 1
            request = urllib.request.Request(url, headers={"x-apisports-key": self.key})
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
                    self._read_limits(resp.headers)
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                self._read_limits(e.headers)
                last_error = f"HTTP {e.code}"
                if e.code == 429 or e.code >= 500:
                    time.sleep(5 * attempt)
                    continue
                raise ApiError(f"/{path}: {last_error}") from None
            except (urllib.error.URLError, OSError, ValueError) as e:
                last_error = type(e).__name__
                time.sleep(2 * attempt)
                continue
            errors = data.get("errors") if isinstance(data, dict) else "neplatna odpoved"
            if errors:
                text = json.dumps(errors, ensure_ascii=False)
                if "ratelimit" in text.lower() or "too many" in text.lower():
                    last_error = text
                    time.sleep(5 * attempt)
                    continue
                raise ApiError(f"/{path}: {text}")
            return data
        raise ApiError(f"/{path}: {last_error} (po {RETRIES} pokusech)")

    def _read_limits(self, headers):
        if not headers:
            return
        remaining = headers.get("x-ratelimit-requests-remaining")
        limit = headers.get("x-ratelimit-requests-limit")
        if remaining and remaining.lstrip("-").isdigit():
            self.remaining_day = int(remaining)
        if limit and limit.isdigit():
            self.limit_day = int(limit)


def load_ranking(path=RANKING_FILE):
    leagues = json.loads(Path(path).read_text(encoding="utf-8"))["leagues"]
    leagues = [l for l in leagues if l["played"] >= MIN_PLAYED]
    if len({l["league_id"] for l in leagues}) != len(leagues):
        raise ValueError("league_ranking.json obsahuje duplicitni league_id")
    return sorted(leagues, key=lambda l: (-Fraction(l["over"], l["played"]), -l["played"], l["league_id"]))


def over_pct(league):
    return 100 * league["over"] / league["played"]


def fetch_fixtures(api, now):
    fixtures = {}
    for day in sorted({now.date(), (now + WINDOW).date()}):
        data = api.get("fixtures", {"date": day.isoformat(), "timezone": "UTC"})
        for f in data.get("response") or []:
            fixtures[f["fixture"]["id"]] = f
    if not fixtures:
        raise ApiError("/fixtures nevratilo zadne zapasy")
    return list(fixtures.values())


def filter_fixtures(fixtures, ranking_ids, now, stats):
    """Vrati {league_id: [kandidat, ...]} pro zapasy, ktere projdou zakladnimi filtry."""
    by_league = {}
    for f in fixtures:
        league = f.get("league") or {}
        kickoff = datetime.fromtimestamp(f["fixture"]["timestamp"], timezone.utc)
        if (f["fixture"].get("status") or {}).get("short") != "NS":
            reason = "stav neni NS"
        elif not now < kickoff <= now + WINDOW:
            reason = "mimo 24h okno"
        elif league.get("id") not in ranking_ids:
            reason = "soutez mimo zebricek"
        elif str(league.get("country", "")).lower() in EXCLUDED_COUNTRIES:
            reason = "vyloucena zeme"
        elif EXCLUDED_LEAGUE.search(str(league.get("name", ""))):
            reason = "vyloucena soutez"
        elif EXCLUDED_ROUND.search(str(league.get("round", ""))):
            reason = "play-off / vyrazovaci kolo"
        else:
            reason = None
            by_league.setdefault(league["id"], []).append({
                "fixture_id": f["fixture"]["id"],
                "league_id": league["id"],
                "league": league.get("name", ""),
                "country": league.get("country", ""),
                "round": league.get("round", ""),
                "home": f["teams"]["home"]["name"],
                "away": f["teams"]["away"]["name"],
                "kickoff": kickoff,
                "season": league.get("season"),
                "home_id": f["teams"]["home"].get("id"),
                "away_id": f["teams"]["away"].get("id"),
            })
        stats[reason or "postupuje ke kurzum"] = stats.get(reason or "postupuje ke kurzum", 0) + 1
    return by_league


def over25_odds(response):
    """Vrati {bookmaker_id: kurz} pro Over 2.5 z bet 5, jeden kurz na bookmakera."""
    odds = {}
    for item in response or []:
        for bookmaker in item.get("bookmakers") or []:
            bid = bookmaker.get("id")
            if bid is None or bid in odds:
                continue
            for bet in bookmaker.get("bets") or []:
                if bet.get("id") != BET_ID:
                    continue
                for value in bet.get("values") or []:
                    if str(value.get("value", "")).strip() != TIP:
                        continue
                    try:
                        odd = Decimal(str(value.get("odd", "")).strip())
                    except InvalidOperation:
                        continue
                    if odd.is_finite() and odd > 1:
                        odds[bid] = odd
                        break
                if bid in odds:
                    break
    return odds


def median(values):
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def evaluate_odds(odds):
    """Vrati (median nebo None, duvod)."""
    if not odds:
        return None, "bez kurzu Over 2.5"
    if len(odds) < MIN_BOOKMAKERS:
        return None, f"mene nez {MIN_BOOKMAKERS} bookmakeri"
    med = median(odds.values())
    if med < MIN_ODDS:
        return None, f"median < {MIN_ODDS}"
    if med > MAX_ODDS:
        return None, f"median > {MAX_ODDS}"
    return med, "vyhovuje"


def make_scorer(api, now):
    """OVER SCORE pro soutez s 1+ vyhovujicimi zapasy. Historie souteze (fixtures league+season)
    a H2H dvojice se v ramci jednoho behu stahuji nejvyse jednou; chyba API = ApiError.
    scorer.requests = HTTP pozadavky na historii (vcetne opakovani) v tomto behu."""
    def fetch(path, params):
        before = api.count
        try:
            return api.get(path, params).get("response")
        finally:
            scorer.requests += api.count - before

    history = over_score.History(
        over_score.FOOTBALL,
        lambda league_id, season: fetch("fixtures", {"league": league_id, "season": season}),
        lambda league_id, home, away: fetch("fixtures/headtohead", {"h2h": f"{home}-{away}"}),
        now)

    def scorer(league, candidates):
        return over_score.score_league(history, league, candidates)
    scorer.requests = 0
    return scorer


def select(ranking, by_league, fetch_odds, stats, log=print, *, scorer, tally=None):
    """Jeden zapas ze souteze v poradi zebricku. Ze vsech zapasu souteze, ktere splni kurzova
    pravidla, nejvyssi OVER SCORE (scorer; pri shode vyssi median, drivejsi vykop, nizsi
    fixture_id) - jen kdyz splni hranici golovost souteze + 4.0 b., jinak dalsi soutez."""
    picks = []
    for position, league in enumerate(ranking, 1):
        candidates = by_league.get(league["league_id"])
        if not candidates:
            continue
        log(f"#{position} {league['country']} / {league['league']} "
            f"(Over 2.5 {over_pct(league):.2f} %, {league['over']}/{league['played']}): {len(candidates)} zapas(u)")
        qualifying = []
        for c in sorted(candidates, key=lambda c: (c["kickoff"], c["fixture_id"])):
            odds = fetch_odds(c["fixture_id"])
            med, reason = evaluate_odds(odds)
            stats[reason] = stats.get(reason, 0) + 1
            med_text = f"{median(odds.values()):.4f}" if odds else "-"
            log(f"    {c['home']} - {c['away']} | {c['kickoff']:%Y-%m-%d %H:%M} UTC | "
                f"bookmakeru {len(odds)} | median {med_text} | {reason}")
            if med is not None:
                qualifying.append(dict(c, median=med, bookmakers=len(odds), position=position, ranking=league))
        best = over_score.choose(qualifying, scorer, league, "fixture_id", log, tally)
        if best:
            picks.append(best)
            if len(picks) == PICK_COUNT:
                break
    return picks


def to_tip(pick):
    return {
        "league": pick["league"],
        "match": f"{pick['home']} - {pick['away']}",
        "kickoff": pick["kickoff"].astimezone(PRAGUE).isoformat(),
        "tip": TIP,
        "odds": str(pick["median"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
    }


def dumps_tips(tips):
    return json.dumps(tips, indent=2, ensure_ascii=False)


def read_tips(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def prune_started(tips, now):
    kept = []
    for tip in tips:
        try:
            kickoff = datetime.fromisoformat(str(tip.get("kickoff")))
        except (AttributeError, ValueError):
            continue
        if kickoff.tzinfo is not None and kickoff > now:
            kept.append(tip)
    return kept


def write_tips(path, tips):
    Path(path).write_text(dumps_tips(tips), encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Profi Football Overs - generator tips.json")
    parser.add_argument("--dry-run", action="store_true", help="pouze vypsat vysledek, nezapisovat tips.json")
    args = parser.parse_args(argv)
    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    print(f"PFO generator | spusteni {now:%Y-%m-%d %H:%M:%S} UTC | okno do {now + WINDOW:%Y-%m-%d %H:%M} UTC"
          f" | median {MIN_ODDS}-{MAX_ODDS}, min. {MIN_BOOKMAKERS} bookmakeri{' | DRY-RUN' if dry_run else ''}")

    api = Api(os.environ.get("API_FOOTBALL_KEY1", "").strip())
    stats = {}
    tally = over_score.new_tally()
    scorer = make_scorer(api, now)
    try:
        if not api.key:
            raise ApiError("chybi promenna API_FOOTBALL_KEY1")
        ranking = load_ranking()
        print(f"Zebricek: {len(ranking)} soutezi")
        fixtures = fetch_fixtures(api, now)
        by_league = filter_fixtures(fixtures, {l["league_id"] for l in ranking}, now, stats)
        print(f"Zapasy z /fixtures: {len(fixtures)} | soutezi s kandidaty: {len(by_league)}\n")
        picks = select(ranking, by_league,
                       lambda fid: over25_odds(api.get("odds", {"fixture": fid, "bet": BET_ID}).get("response")),
                       stats, scorer=scorer, tally=tally)
    except Exception as e:
        print(f"\nTECHNICKA CHYBA: {type(e).__name__}: {e}")
        old = read_tips(TIPS_FILE)
        kept = prune_started(old, now)
        print(f"Novy vyber se nezapisuje. tips.json: {len(old)} tipu -> po odstraneni zahajenych {len(kept)}.")
        if not dry_run and kept != old:
            write_tips(TIPS_FILE, kept)
        print(over_score.summary(tally, scorer.requests))
        print_usage(api)
        return 1

    print("\nFiltry (pocty zapasu):")
    for reason, count in stats.items():
        print(f"    {reason}: {count}")
    tips = [to_tip(p) for p in picks]
    print(f"\nVybrano {len(tips)}/{PICK_COUNT}:")
    for p, t in zip(picks, tips):
        r = p["ranking"]
        print(f"    #{p['position']} {p['country']} / {p['league']} (Over 2.5 {over_pct(r):.2f} %, "
              f"{r['over']}/{r['played']}) | {t['match']} | {t['kickoff']} | median {p['median']} -> "
              f"{t['odds']} | bookmakeru {p['bookmakers']}{over_score.label(p)}")
    print(over_score.summary(tally, scorer.requests))
    print_usage(api)
    if dry_run:
        print("\nDRY-RUN - tips.json se nezapisuje. Obsah by byl:\n" + dumps_tips(tips))
    else:
        write_tips(TIPS_FILE, tips)
        print(f"\ntips.json zapsan ({len(tips)} tipu).")
    return 0


def print_usage(api):
    limit = f" | zbyva {api.remaining_day}/{api.limit_day} za den" if api.remaining_day is not None else ""
    print(f"API pozadavku v tomto behu: {api.count}{limit}")


if __name__ == "__main__":
    sys.exit(main())