#!/usr/bin/env python3
"""Profi Hockey Overs - denni generator hokey.json.

Vybere az 2 hokejove zapasy Over 5.5 v zakladni hraci dobe 60 minut (REG60) na
nasledujicich 24 hodin a zapise je do hokey.json ve formatu, ktery cte produkcni
aplikace Profi Hockey Overs (com.companyname.hokey, TipsPage.xaml.cs).

Pravidla vyberu (stejny princip jako PFO, pfo/generate_tips.py):
- API-Hockey, pouze zapasy se stavem NS a vykopem v intervalu (spusteni, spusteni + 24 h],
- pouze souteze ze zmrazeneho zebricku acca/hockey_league_ranking.json (46 soutezi,
  historicky podil Over 5.5 REG60, min. 30 zapasu), zebricek se nemeni,
- poradi soutezi: presny podil over/played sestupne, pri shode vic zapasu, pak nizsi league ID,
- vylouceno Rusko, Belorusko, Ukrajina, zeny, mladez, rezervy, pohary, pratelske
  zapasy a play-off (stejne jako smiseny mobilni ACCA, acca-hot.mjs); zeme se posuzuje
  podle country.name i country.code z API, ne podle nazvu souteze; PHO navic vylucuje
  hokejove vekove kategorie (J18, J20, U18, U20, U-20, U 20, 18U, Under 20 ...),
  zenske a juniorske souteze (SDHL, PWHL, Damettan, Naisten, WHL, OHL, QMJHL ...)
  a zenske/mladeznicke tymy (napr. "Frolunda J20", "Lulea Dam"),
- kurz Over 5.5 z bet 52 "Over/Under (Reg Time)": median pres min. 3 ruzne bookmakery
  v rozmezi 1.70-2.00 vcetne, porovnava se nezaokrouhleny median,
- max. 1 zapas ze souteze (league ID); pro vsechny vyhovujici zapasy souteze (1 i vice)
  se spocita OVER SCORE REG60 (over_score.py, OVER_SCORE.md), nejlepsi = nejvyssi skore,
  pri shode vyssi nezaokrouhleny median, drivejsi vykop, pak nizsi game ID. Vybere se jen
  kdyz OVER SCORE >= golovost souteze (100 * over / played) + 4.0 b., jinak se cela
  soutez preskoci a pokracuje se dalsi; vyber konci po 2 zapasech.

Vysledek je 2, 1 nebo 0 tipu (prazdne pole). Podminky se nikdy neuvolnuji.
Pri technicke chybe (API, sit, chybejici klic, limit pozadavku) se hokey.json
nezmeni a skript skonci kodem 1 - chyba se nikdy nezapise jako prazdny vyber.

Pouziti:  API_HOCKEY_KEY=... python pho/generate_tips.py [--dry-run]
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import over_score  # noqa: E402  sdileny OVER SCORE (PFO, UFO, PHO)

BASE_URL = "https://v1.hockey.api-sports.io"
PHO_DIR = Path(__file__).resolve().parent
TIPS_FILE = PHO_DIR.parent / "hokey.json"
RANKING_FILE = PHO_DIR.parent / "acca" / "hockey_league_ranking.json"

PICK_COUNT = 2
WINDOW = timedelta(hours=24)
BET_ID = 52           # API-Hockey "Over/Under (Reg Time)" - jen zakladni hraci doba 60 minut
TIP = "Over 5.5"
MIN_ODDS = Decimal("1.70")
MAX_ODDS = Decimal("2.00")
MIN_BOOKMAKERS = 3
MIN_PLAYED = 30

MIN_INTERVAL = 0.26   # s mezi pozadavky -> max. 4 req/s a max. 231 req/min (limit API 300/min)
MAX_REQUESTS = 500    # pojistka sdilene denni kvoty API_HOCKEY_KEY
RETRIES = 3
TIMEOUT = 30

EXCLUDED_COUNTRIES = {"russia", "russian federation", "belarus", "republic of belarus", "ukraine"}
EXCLUDED_COUNTRY_CODES = {"RU", "BY", "UA"}
EXCLUDED_LEAGUE = re.compile(
    r"women|femen|femin|frauen|damen|ladies|u-?1\d|u-?2[0-3]|youth|junior|juvenil|primavera"
    r"|reserve|\bcup\b|pokal|copa|coupe|coppa|ta[cç]a|beker|friendl|play-?offs?",
    re.I,
)
EXCLUDED_ROUND = re.compile(r"play-?offs?|liguilla|final|knockout|qualif", re.I)
# PHO navic k PFO/ACCA (porovnava se text bez diakritiky):
AGE_CATEGORY = re.compile(   # U16-U23, J18, J20, U-20, U 20, J-18, Under 20, 18U, 20-U
    r"(?<![a-z0-9])(?:u|j|under)\s*-?\s*(?:1\d|2[0-3])(?![0-9])"
    r"|(?<![a-z0-9])(?:1\d|2[0-3])\s*-?\s*u(?![a-z0-9])",
    re.I,
)
WOMEN = re.compile(
    r"wom[ae]n|\bladies\b|\bgirls?\b|\bfem(?:in|min|en)|\bfrauen|\bdam(?:en|er|es|ettan)?\b"
    r"|\bnais(?:et|ten)\b|\bkobiet|\bkvinn|\bkvind|\bzen(?:y|ska|ske|sky)?\b|\bzien\b|\bmujer"
    r"|\b(?:sdhl|pwhl|nwhl|phf|ewhl|cwhl|swhl|debl|zhhl)\b",
    re.I,
)
YOUTH = re.compile(
    r"\bjr\b|junior|youth|\bdor[oa]st|nachwuchs|jugend|\bungdom|\bnuor|\bespoir|\bcadet|\bmidget|\bacadem"
    r"|\bschool|\bcollege|\buniversit|\bncaa\b|\bacha\b|\bu ?sports\b"
    r"|\b(?:dnl|whl|ohl|qmjhl|lhjmq|ushl|nahl|bchl|ajhl|sjhl|mjhl|ojhl|cchl|nojhl|mhl)\b",
    re.I,
)
RU_BY_LEAGUE = re.compile(r"\b(?:khl|vhl)\b", re.I)   # pojistka navic k vylouceni podle zeme


class ApiError(Exception):
    """Technicka chyba API - vyber nelze overit."""


class Api:
    def __init__(self, key):
        self.key = key
        self.count = 0
        self.last = float("-inf")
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
            request = urllib.request.Request(url, headers={"x-apisports-key": self.key, "Accept": "application/json"})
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
            if not isinstance(data.get("response"), list):
                raise ApiError(f"/{path}: odpoved bez pole response")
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


def fold(text):
    """Text bez diakritiky ("Ženy" -> "Zeny", "Juniorů" -> "Junioru")."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in text if not unicodedata.combining(c))


def norm_country(name):
    return re.sub(r"[-_\s]+", " ", fold(name).strip().lower())


def _matches(pattern, text):
    # "Play Offs" (s mezerou, typicke pro hokej) se posuzuje stejne jako "Play-offs".
    text = fold(text)
    return bool(pattern.search(text) or pattern.search(re.sub(r"\s+", "-", text)))


def is_excluded_country(name, code=None):
    """Rusko / Belorusko / Ukrajina podle zeme z API (nazev i ISO kod), ne podle nazvu souteze."""
    return norm_country(name) in EXCLUDED_COUNTRIES or str(code or "").strip().upper() in EXCLUDED_COUNTRY_CODES


def is_excluded_league(name):
    return any(_matches(p, name) for p in (EXCLUDED_LEAGUE, AGE_CATEGORY, WOMEN, YOUTH, RU_BY_LEAGUE))


def is_youth_or_women_team(name):
    return _matches(AGE_CATEGORY, name) or _matches(WOMEN, name)


def is_excluded_round(text):
    return _matches(EXCLUDED_ROUND, text)


def load_ranking(path=RANKING_FILE):
    leagues = json.loads(Path(path).read_text(encoding="utf-8"))["leagues"]
    for l in leagues:
        ok = all(isinstance(l.get(k), int) and not isinstance(l.get(k), bool) for k in ("league_id", "played", "over"))
        if not ok or l["played"] <= 0 or not 0 <= l["over"] <= l["played"]:
            raise ValueError(f"neplatny radek zebricku: {l}")
    if len({l["league_id"] for l in leagues}) != len(leagues):
        raise ValueError("hockey_league_ranking.json obsahuje duplicitni league_id")
    leagues = [l for l in leagues if l["played"] >= MIN_PLAYED
               and not is_excluded_country(l.get("country")) and not is_excluded_league(l.get("league"))]
    return sorted(leagues, key=lambda l: (-Fraction(l["over"], l["played"]), -l["played"], l["league_id"]))


def over_pct(league):
    return 100 * league["over"] / league["played"]


def fetch_games(api, now):
    games = {}
    for day in sorted({now.date(), (now + WINDOW).date()}):
        data = api.get("games", {"date": day.isoformat(), "timezone": "UTC"})
        for g in data["response"]:
            if isinstance(g, dict):
                games.setdefault(g.get("id"), g)
    return list(games.values())


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def filter_games(games, ranking_ids, now, stats):
    """Vrati {league_id: [kandidat, ...]} pro zapasy, ktere projdou zakladnimi filtry."""
    by_league = {}
    for g in games:
        league = g.get("league") or {}
        country = g.get("country") or {}
        teams = g.get("teams") or {}
        home = str((teams.get("home") or {}).get("name") or "").strip()
        away = str((teams.get("away") or {}).get("name") or "").strip()
        rnd = " ".join(str(x) for x in (g.get("stage"), g.get("week")) if x not in (None, ""))
        kickoff = None
        if _positive_int(g.get("timestamp")):
            kickoff = datetime.fromtimestamp(g["timestamp"], timezone.utc)
        if not _positive_int(g.get("id")) or not _positive_int(league.get("id")):
            reason = "neplatne ID"
        elif (g.get("status") or {}).get("short") != "NS":
            reason = "stav neni NS"
        elif kickoff is None:
            reason = "neplatny vykop"
        elif not now < kickoff <= now + WINDOW:
            reason = "mimo 24h okno"
        elif league["id"] not in ranking_ids:
            reason = "soutez mimo zebricek"
        elif is_excluded_country(country.get("name"), country.get("code")):
            reason = "vyloucena zeme"
        elif is_excluded_league(league.get("name")):
            reason = "vyloucena soutez"
        elif is_excluded_round(rnd):
            reason = "play-off / vyrazovaci kolo"
        elif is_youth_or_women_team(home) or is_youth_or_women_team(away):
            reason = "zenske / mladeznicke tymy"
        elif not home or not away:
            reason = "chybi tymy"
        else:
            reason = None
            by_league.setdefault(league["id"], []).append({
                "game_id": g["id"],
                "league_id": league["id"],
                "league": str(league.get("name") or "").strip(),
                "country": country.get("name", ""),
                "round": rnd,
                "home": home,
                "away": away,
                "kickoff": kickoff,
                "season": league.get("season"),
                "home_id": (teams.get("home") or {}).get("id"),
                "away_id": (teams.get("away") or {}).get("id"),
            })
        key = reason or "postupuje ke kurzum"
        stats[key] = stats.get(key, 0) + 1
    return by_league


def over55_odds(response):
    """Vrati {bookmaker_id: kurz} pro Over 5.5 z bet 52 (REG60), jeden kurz na bookmakera."""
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
        return None, "bez kurzu Over 5.5 (bet 52)"
    if len(odds) < MIN_BOOKMAKERS:
        return None, f"mene nez {MIN_BOOKMAKERS} bookmakeri"
    med = median(odds.values())
    if med < MIN_ODDS:
        return None, f"median < {MIN_ODDS}"
    if med > MAX_ODDS:
        return None, f"median > {MAX_ODDS}"
    return med, "vyhovuje"


def make_scorer(api, now):
    """OVER SCORE (REG60) pro soutez s 1+ vyhovujicimi zapasy. Historie souteze (games league+season)
    a H2H dvojice se v ramci jednoho behu stahuji nejvyse jednou; chyba API = ApiError.
    scorer.requests = HTTP pozadavky na historii (vcetne opakovani) v tomto behu."""
    def fetch(path, params):
        before = api.count
        try:
            return api.get(path, params)["response"]
        finally:
            scorer.requests += api.count - before

    history = over_score.History(
        over_score.HOCKEY,
        lambda league_id, season: fetch("games", {"league": league_id, "season": season}),
        lambda league_id, home, away: fetch("games/h2h", {"h2h": f"{home}-{away}"}),
        now)

    def scorer(league, candidates):
        return over_score.score_league(history, league, candidates)
    scorer.requests = 0
    return scorer


def select(ranking, by_league, fetch_odds, stats, log=print, *, scorer, tally=None):
    """Jeden zapas ze souteze v poradi zebricku. Ze vsech zapasu souteze, ktere splni kurzova
    pravidla, nejvyssi OVER SCORE REG60 (scorer; pri shode vyssi median, drivejsi vykop, nizsi
    game_id) - jen kdyz splni hranici golovost souteze + 4.0 b., jinak dalsi soutez."""
    picks = []
    for position, league in enumerate(ranking, 1):
        candidates = by_league.get(league["league_id"])
        if not candidates:
            continue
        log(f"#{position} {league['country']} / {league['league']} (league {league['league_id']}, "
            f"Over 5.5 REG60 {over_pct(league):.2f} %, {league['over']}/{league['played']}): {len(candidates)} zapas(u)")
        qualifying = []
        for c in sorted(candidates, key=lambda c: (c["kickoff"], c["game_id"])):
            odds = fetch_odds(c["game_id"])
            med, reason = evaluate_odds(odds)
            stats[reason] = stats.get(reason, 0) + 1
            med_text = f"{median(odds.values()):.4f}" if odds else "-"
            log(f"    {c['home']} vs {c['away']} | game {c['game_id']} | {c['kickoff']:%Y-%m-%d %H:%M} UTC | "
                f"bookmakeru {len(odds)} | median {med_text} | {reason}")
            if med is not None:
                qualifying.append(dict(c, median=med, bookmakers=len(odds), position=position, ranking=league))
        best = over_score.choose(qualifying, scorer, league, "game_id", log, tally)
        if best:
            picks.append(best)
            if len(picks) == PICK_COUNT:
                break
    return picks


def to_tip(pick):
    """Polozka hokey.json - stejne klice, poradi a typy jako puvodni generator (scripts/generate_tips.py)."""
    return {
        "league": pick["league"],
        "match": f"{pick['home']} vs {pick['away']}",
        "tip": TIP,
        "odds": str(pick["median"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
    }


def assert_picks(picks):
    errors = []
    if len(picks) > PICK_COUNT:
        errors.append(f"vice nez {PICK_COUNT} zapasy")
    if len({p["league_id"] for p in picks}) != len(picks):
        errors.append("vice zapasu z jedne souteze")
    if len({p["game_id"] for p in picks}) != len(picks):
        errors.append("duplicitni zapas")
    if any(not MIN_ODDS <= p["median"] <= MAX_ODDS or p["bookmakers"] < MIN_BOOKMAKERS for p in picks):
        errors.append("kurz nebo pocet bookmakeru mimo pravidla")
    if errors:
        raise ValueError("hokey.json neprosel validaci - " + "; ".join(errors))


def dumps_tips(tips):
    return json.dumps(tips, indent=2, ensure_ascii=False)


def write_tips(path, tips):
    Path(path).write_text(dumps_tips(tips), encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Profi Hockey Overs - generator hokey.json")
    parser.add_argument("--dry-run", action="store_true", help="pouze vypsat vysledek, nezapisovat hokey.json")
    args = parser.parse_args(argv)
    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    print(f"PHO generator | spusteni {now:%Y-%m-%d %H:%M:%S} UTC | okno do {now + WINDOW:%Y-%m-%d %H:%M} UTC"
          f" | {TIP} REG60 (bet {BET_ID}) | median {MIN_ODDS}-{MAX_ODDS}, min. {MIN_BOOKMAKERS} bookmakeri"
          f"{' | DRY-RUN' if dry_run else ''}")

    api = Api(os.environ.get("API_HOCKEY_KEY", "").strip())
    stats = {}
    tally = over_score.new_tally()
    scorer = make_scorer(api, now)
    try:
        if not api.key:
            raise ApiError("chybi promenna API_HOCKEY_KEY")
        ranking = load_ranking()
        print(f"Zebricek: {len(ranking)} soutezi ({RANKING_FILE.parent.name}/{RANKING_FILE.name})")
        games = fetch_games(api, now)
        by_league = filter_games(games, {l["league_id"] for l in ranking}, now, stats)
        print(f"Zapasy z /games: {len(games)} | soutezi s kandidaty: {len(by_league)}\n")
        picks = select(ranking, by_league,
                       lambda gid: over55_odds(api.get("odds", {"game": gid, "bet": BET_ID})["response"]),
                       stats, scorer=scorer, tally=tally)
        assert_picks(picks)
    except Exception as e:
        print(f"\nTECHNICKA CHYBA: {type(e).__name__}: {e}")
        print("Novy vyber se nezapisuje, hokey.json zustava beze zmeny.")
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
        print(f"    #{p['position']} {p['country']} / {p['league']} (league {p['league_id']}, Over 5.5 REG60 "
              f"{over_pct(r):.2f} %, {r['over']}/{r['played']}) | {t['match']} | game {p['game_id']} | "
              f"{p['kickoff']:%Y-%m-%d %H:%M} UTC | median {p['median']} -> {t['odds']} | bookmakeru {p['bookmakers']}"
              f"{over_score.label(p)}")
    print(over_score.summary(tally, scorer.requests))
    print_usage(api)
    if dry_run:
        print("\nDRY-RUN - hokey.json se nezapisuje. Obsah by byl:\n" + dumps_tips(tips))
    else:
        write_tips(TIPS_FILE, tips)
        print(f"\nhokey.json zapsan ({len(tips)} tipu).")
    return 0


def print_usage(api):
    limit = f" | zbyva {api.remaining_day}/{api.limit_day} za den" if api.remaining_day is not None else ""
    print(f"API pozadavku v tomto behu: {api.count}{limit}")


if __name__ == "__main__":
    sys.exit(main())
