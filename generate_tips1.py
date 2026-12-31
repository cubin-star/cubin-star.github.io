"""
Ultimate Football Overs - Daily Tip Generator v21

Vyber zapasu je prevzaty z Profi Football Overs: pouzivaji se primo funkce
pfo/generate_tips.py a stejny zebricek pfo/league_ranking.json (527 soutezi).
  - pouze fotbal Over 2.5, zapasy se stavem NS s vykopem v (spusteni, spusteni + 24 h],
  - pouze souteze ze zebricku, prochazi se od 1. mista (nejvyssi historicky podil Over 2.5),
  - vylouceno Rusko, Belorusko, Ukrajina, zeny, mladez, rezervy, pohary, play-off
    a pratelska utkani (stejne jako PFO),
  - median kurzu Over 2.5 (bet 5) pres min. 3 ruzne bookmakery v rozmezi 1.70-2.00 vcetne,
  - max. 1 zapas ze souteze; pro vsechny vyhovujici zapasy souteze (1 i vice) OVER SCORE
    (over_score.py, OVER_SCORE.md; pri shode vyssi median, drivejsi vykop, nizsi fixture ID),
    vybere se nejlepsi jen kdyz OVER SCORE >= golovost souteze + 4.0 b., jinak dalsi soutez,
  - zadne dalsi statisticke filtry a zadne uvolnovani podminek.
Navic: nikdy se nevybere zapas, ktery je v tips.json (Profi Football Overs). Porovnava se
podle normalizovanych nazvu tymu (diakritika, velikost pismen, interpunkce, zkratky typu
Utd/United), takze odlisne formatovani nazvu duplicitu nepropusti.
Navic: nikdy se nevybere zadny zapas ze souteze, ktera je v tips.json (ani s jinymi tymy).
tips.json neobsahuje league ID ani zemi, proto se soutez kazdeho tipu PFO urci z aktualnich
/fixtures: zapas se stejnym nazvem souteze a presne stejnymi tymy (PFO je zapisuje primo z API),
jinak normalizovana shoda obou tymu pri shodnem vykopu -> API league ID. Vylucuje se podle
league ID, takze stejnojmenna soutez v jine zemi (napr. Premier League) zustava povolena.
Pokud soutez tipu PFO nelze urcit jednoznacne, jde o technickou chybu (vyber se nezverejni).
tips.json (PFO TOP 6) muze obsahovat i hokejove tipy. Sport se urci podle textu tipu:
"Over 2.5" = fotbal, "Over 5.5" = hokej, jiny text = technicka chyba. Do urcovani a vyrazovani
zapasu a soutezi (vcetne porovnani nazvu tymu a zaverecnych kontrol) vstupuji pouze fotbalove
tipy; hokejove tipy PFO se ve fotbalovych /fixtures nehledaji a vyber UFO neovlivnuji.

Workflow .github/workflows/generate-tips.yml bezi v 07:00 UTC, az po PFO (06:30 UTC).
Pred generovanim `--wait-pfo` overi uspesny dnesni ostry beh PFO; bez nej se novy vyber
nezverejni. Pri technicke chybe se fotbal.json nemeni a skript skonci kodem 1.

API: https://www.api-football.com/ (7500 req/day)
Env: API_FOOTBALL_KEY1 (generovani), GITHUB_TOKEN + GITHUB_REPOSITORY (--wait-pfo)

Output (format beze zmeny):
  fotbal.json - 3 tips (Ultimate Football Overs), 3. tip "locked": true
"""

import argparse
import importlib.util
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_APP1 = ROOT / "fotbal.json"
PFO_TIPS_FILE = ROOT / "tips.json"
PFO_FOOTBALL_TIP = "Over 2.5"
PFO_HOCKEY_TIP = "Over 5.5"
NUM_TIPS = 3
FIRST_LIVE_DATE = date(2026, 12, 19)  # prvni ostry vyber podle noveho algoritmu

PFO_WORKFLOW = "pfo-tips.yml"
PFO_COMMIT_STEP = "Commit a push tips.json"
PFO_WAIT = timedelta(minutes=75)
PFO_POLL_SECONDS = 60
GITHUB_API = "https://api.github.com"


def load_pfo_rules():
    """Nacte pfo/generate_tips.py jako samostatnou instanci modulu a nastavi 3 tipy.
    Soubor PFO ani jeho vlastni beh se nemeni - PICK_COUNT plati jen v tomto procesu."""
    spec = importlib.util.spec_from_file_location("pfo_rules", ROOT / "pfo" / "generate_tips.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.PICK_COUNT = NUM_TIPS
    return module


pfo = load_pfo_rules()


# ===== VYRAZENI ZAPASU Z tips.json (PFO) =====

_TRANSLIT = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ı": "i"})
GENERIC_WORDS = {
    "afc", "club", "city", "united", "utd", "town", "real", "sporting", "athletic", "atletico",
    "deportivo", "sport", "sports", "union", "calcio", "football", "futbol", "the", "del", "los",
    "las", "san", "santa", "sao", "saint", "jong",
}


def _words(name):
    text = unicodedata.normalize("NFKD", str(name).casefold().translate(_TRANSLIT))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.findall(r"[^\W_]+", text)


def same_team(a, b):
    """Stejny tym i pri odlisnem formatovani. V 24h okne tym nehraje dva zapasy,
    proto shoda jednoho tymu znamena stejny zapas (pripadna nadbytecna shoda je bezpecna)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    if "".join(wa) == "".join(wb):
        return True
    sa = {w for w in wa if len(w) >= 3 and w not in GENERIC_WORDS}
    sb = {w for w in wb if len(w) >= 3 and w not in GENERIC_WORDS}
    return any(x.startswith(y) or y.startswith(x) for x in sa for y in sb)


def read_pfo_tips(path=None):
    """Nacte tips.json (PFO). Chybejici nebo neplatny soubor = nelze zarucit absenci duplicit."""
    data = json.loads(Path(path or PFO_TIPS_FILE).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("tips.json neni seznam tipu")
    for tip in data:
        if not isinstance(tip, dict) or not str(tip.get("match") or "").strip():
            raise ValueError(f"tips.json obsahuje neplatny tip: {tip!r}")
        if not str(tip.get("league") or "").strip():
            raise ValueError(f"tips.json obsahuje tip bez souteze: {tip!r}")
        pfo_kickoff(tip)
    return data


def split_pfo_tips(pfo_tips):
    """Rozdeli tipy z tips.json podle sportu (text tipu) na (fotbalove, hokejove).
    Neznamy text tipu = sport nelze urcit -> technicka chyba."""
    football, hockey = [], []
    for tip in pfo_tips:
        kind = tip.get("tip")
        if kind == PFO_FOOTBALL_TIP:
            football.append(tip)
        elif kind == PFO_HOCKEY_TIP:
            hockey.append(tip)
        else:
            raise ValueError(f"tips.json obsahuje neznamy tip {kind!r}: {tip.get('match')!r}")
    return football, hockey


def pfo_teams(tip):
    match = str(tip["match"]).strip()
    parts = [p.strip() for p in re.split(r"\s+(?:-|–|—|vs\.?|v)\s+", match, flags=re.I)]
    return parts if len(parts) == 2 and all(parts) else [match]


def is_pfo_match(candidate, pfo_tips):
    """Vrati tip z tips.json, se kterym kandidat sdili tym, jinak None."""
    for tip in pfo_tips:
        teams = pfo_teams(tip)
        if any(same_team(t, p) for t in (candidate["home"], candidate["away"]) for p in teams):
            return tip
    return None


def exclude_pfo_matches(by_league, pfo_tips, stats, log=print):
    """Odstrani z kandidatu (vystup pfo.filter_fixtures) zapasy, ktere jsou v tips.json."""
    removed = 0
    for league_id in list(by_league):
        kept = []
        for c in by_league[league_id]:
            tip = is_pfo_match(c, pfo_tips)
            if tip is None:
                kept.append(c)
                continue
            removed += 1
            log(f"    Vyrazeno (je v tips.json PFO): {c['home']} - {c['away']} ({c['league']}) = {tip['match']}")
        if kept:
            by_league[league_id] = kept
        else:
            del by_league[league_id]
    stats["zapas je v tips.json (PFO)"] = removed
    return removed


# ===== VYRAZENI SOUTEZI Z tips.json (PFO) =====

def pfo_kickoff(tip):
    """Vykop tipu PFO v UTC (tips.json: ISO 8601 s casovou zonou Europe/Prague)."""
    kickoff = datetime.fromisoformat(str(tip.get("kickoff") or ""))
    if kickoff.tzinfo is None:
        raise ValueError(f"tips.json obsahuje vykop bez casove zony: {tip.get('kickoff')!r}")
    return kickoff.astimezone(timezone.utc)


def fetch_pfo_fixtures(api, pfo_tips, now):
    """/fixtures pro dny vykopu tipu PFO, ktere nepokryva pfo.fetch_fixtures (dny spusteni a spusteni + 24 h)."""
    covered = {now.date(), (now + pfo.WINDOW).date()}
    fixtures = []
    for day in sorted({pfo_kickoff(t).date() for t in pfo_tips} - covered):
        fixtures += api.get("fixtures", {"date": day.isoformat(), "timezone": "UTC"}).get("response") or []
    return fixtures


def _league_name(name):
    return " ".join(str(name or "").split()).casefold()


def identify_pfo_league(tip, fixtures):
    """Urci soutez tipu PFO (API league ID a zeme) podle aktualnich /fixtures.
    Hleda se zapas se stejnym nazvem souteze a presne stejnymi tymy, jinak se stejnym nazvem souteze,
    stejnym vykopem a normalizovanou shodou obou tymu. Samotny nazev souteze nestaci (stejnojmenne
    souteze v ruznych zemich) - league ID se vzdy prevezme z nalezeneho zapasu.
    Zadny nebo nejednoznacny vysledek -> ValueError (soutez nelze spolehlive urcit)."""
    name = _league_name(tip["league"])
    match = str(tip["match"]).strip()
    kickoff = int(pfo_kickoff(tip).timestamp())
    teams = pfo_teams(tip)
    exact, similar = {}, {}
    for f in fixtures:
        league = f.get("league") or {}
        if league.get("id") is None or _league_name(league.get("name")) != name:
            continue
        home, away = f["teams"]["home"]["name"], f["teams"]["away"]["name"]
        if f"{home} - {away}" == match:
            exact[f["fixture"]["id"]] = f
        elif (f["fixture"].get("timestamp") == kickoff and len(teams) == 2
              and same_team(home, teams[0]) and same_team(away, teams[1])):
            similar[f["fixture"]["id"]] = f
    found = list((exact or similar).values())
    ids = sorted({f["league"]["id"] for f in found})
    if len(ids) != 1:
        problem = f"vice soutezi (league ID {ids})" if ids else "zapas nenalezen"
        raise ValueError(f"soutez tipu PFO '{match}' ({tip['league']}, {tip['kickoff']}) nelze "
                         f"jednoznacne urcit z /fixtures: {problem}")
    league = found[0]["league"]
    return {"league_id": league["id"], "league": league.get("name", ""), "country": league.get("country", ""),
            "match": match}


def identify_pfo_leagues(pfo_tips, fixtures, ranking_ids):
    """Souteze vsech tipu PFO. PFO vybira jen ze zebricku - soutez mimo nej znamena chybne urceni."""
    leagues = []
    for tip in pfo_tips:
        league = identify_pfo_league(tip, fixtures)
        if league["league_id"] not in ranking_ids:
            raise ValueError(f"soutez tipu PFO '{league['match']}' ({league['country']} / {league['league']}, "
                             f"ID {league['league_id']}) neni v zebricku")
        leagues.append(league)
    return leagues


def exclude_pfo_leagues(by_league, pfo_leagues, stats, log=print):
    """Odstrani z kandidatu vsechny zapasy ze soutezi tipu PFO (podle league ID, i s jinymi tymy)."""
    removed = 0
    for league in pfo_leagues:
        for c in by_league.pop(league["league_id"], []):
            removed += 1
            log(f"    Vyrazeno (soutez je v tips.json PFO): {c['home']} - {c['away']} "
                f"({c['country']} / {c['league']}, ID {c['league_id']})")
    stats["soutez je v tips.json (PFO)"] = removed
    return removed


# ===== VYSTUP fotbal.json (format beze zmeny) =====

def fmt(picks):
    out = []
    for i, p in enumerate(picks):
        entry = {"League": p["league"], "Match": f"{p['home']} vs {p['away']}", "Tip": pfo.TIP,
                 "Odds": pfo.to_tip(p)["odds"], "Date": p["kickoff"].astimezone(timezone.utc).isoformat()}
        if i >= 2:
            entry["locked"] = True
        out.append(entry)
    return out


def dumps_tips(tips):
    return json.dumps(tips, indent=2, ensure_ascii=False)


def write_tips(path, tips):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dumps_tips(tips))


# ===== OVERENI DNESNIHO BEHU PFO =====

def pfo_run_state(runs, steps_of, today):
    """Stav dnesniho ostreho behu PFO: ('ok' | 'pending' | 'missing' | 'failed', popis).
    Rozhoduje nejnovejsi dnesni beh, ktery neni dry-run (dry-run krok commitu preskakuje)."""
    day = today.isoformat()
    for run in sorted(runs, key=lambda r: str(r.get("created_at", "")), reverse=True):
        if not str(run.get("created_at", "")).startswith(day):
            continue
        label = f"beh PFO #{run.get('run_number')} ({run.get('event')}, {run.get('created_at')})"
        if run.get("status") != "completed":
            return "pending", f"{label} jeste nedobehl"
        commit = {s.get("name"): s.get("conclusion") for s in steps_of(run)}.get(PFO_COMMIT_STEP)
        if run.get("conclusion") == "success" and commit == "skipped":
            continue
        if run.get("conclusion") == "success" and commit == "success":
            return "ok", f"{label} uspesne dokoncen"
        return "failed", f"{label}: vysledek {run.get('conclusion')}, krok '{PFO_COMMIT_STEP}': {commit}"
    return "missing", f"dnes ({day}) zatim zadny ostry beh PFO"


def wait_for_pfo(fetch_runs, fetch_steps, clock, sleep=time.sleep, log=print):
    start = clock()
    today = start.date()
    while True:
        try:
            state, info = pfo_run_state(fetch_runs(today), fetch_steps, today)
        except Exception as e:
            state, info = "pending", f"GitHub API: {type(e).__name__}: {e}"
        log(f"{clock():%H:%M:%S} UTC | {state} | {info}")
        if state == "ok":
            return 0
        if state == "failed":
            log("PFO dnes neprobehlo uspesne - novy vyber Ultimate Football Overs se nezverejni.")
            return 1
        if clock() - start >= PFO_WAIT:
            log(f"PFO nedobehlo do {PFO_WAIT} - novy vyber Ultimate Football Overs se nezverejni.")
            return 1
        sleep(PFO_POLL_SECONDS)


def github_get(path, token):
    request = urllib.request.Request(f"{GITHUB_API}/{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ufo-tips-bot"})
    with urllib.request.urlopen(request, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_pfo(log=print):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    branch = os.environ.get("GITHUB_REF_NAME", "").strip() or "main"
    if not token or not repo:
        log("TECHNICKA CHYBA: chybi GITHUB_TOKEN nebo GITHUB_REPOSITORY - beh PFO nelze overit.")
        return 1

    def fetch_runs(day):
        query = urllib.parse.urlencode({"branch": branch, "created": f">={day.isoformat()}", "per_page": 50})
        data = github_get(f"repos/{repo}/actions/workflows/{PFO_WORKFLOW}/runs?{query}", token)
        return data.get("workflow_runs") or []

    def fetch_steps(run):
        jobs = github_get(f"repos/{repo}/actions/runs/{run['id']}/jobs", token).get("jobs") or []
        return [s for job in jobs for s in job.get("steps") or []]

    log(f"Overeni PFO ({PFO_WORKFLOW}, vetev {branch}) - cekani max. {PFO_WAIT}")
    return wait_for_pfo(fetch_runs, fetch_steps, lambda: datetime.now(timezone.utc), log=log)


# ===== MAIN =====

def main(argv=None):
    parser = argparse.ArgumentParser(description="Ultimate Football Overs - generator fotbal.json")
    parser.add_argument("--dry-run", action="store_true", help="pouze vypsat vysledek, nezapisovat fotbal.json")
    parser.add_argument("--wait-pfo", action="store_true", help="pouze overit (pripadne pockat na) dnesni beh PFO")
    args = parser.parse_args(argv)
    if args.wait_pfo:
        return check_pfo()

    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    print(f"== generate_tips1 v21 (pravidla PFO) == spusteni {now:%Y-%m-%d %H:%M:%S} UTC | "
          f"okno do {now + pfo.WINDOW:%Y-%m-%d %H:%M} UTC | {pfo.TIP} | median {pfo.MIN_ODDS}-{pfo.MAX_ODDS}, "
          f"min. {pfo.MIN_BOOKMAKERS} bookmakeri | {NUM_TIPS} tipy bez zapasu a soutezi z tips.json"
          f"{' | DRY-RUN' if dry_run else ''}")
    if not dry_run and now.date() < FIRST_LIVE_DATE:
        print(f"Novy algoritmus se ostre spousti az od {FIRST_LIVE_DATE:%d.%m.%Y} - fotbal.json se nemeni.")
        return 1

    api = pfo.Api(os.environ.get("API_FOOTBALL_KEY1", "").strip())
    stats = {}
    tally = pfo.over_score.new_tally()
    scorer = pfo.make_scorer(api, now)
    try:
        all_pfo_tips = read_pfo_tips()
        pfo_tips, pfo_hockey = split_pfo_tips(all_pfo_tips)  # dale jen fotbalove tipy PFO
        print(f"tips.json (PFO): {len(all_pfo_tips)} tipu ({len(pfo_tips)} fotbal, {len(pfo_hockey)} hokej), "
              f"vyrazuji se: {'; '.join(str(t['match']) for t in pfo_tips) or '-'}")
        if pfo_hockey:
            print("Hokejove tipy PFO se ve fotbale nehledaji ani nevyrazuji: "
                  + "; ".join(str(t["match"]) for t in pfo_hockey))
        if not api.key:
            raise pfo.ApiError("chybi promenna API_FOOTBALL_KEY1")
        ranking = pfo.load_ranking()
        print(f"Zebricek: {len(ranking)} soutezi")
        fixtures = pfo.fetch_fixtures(api, now)
        pfo_leagues = identify_pfo_leagues(pfo_tips, fixtures + fetch_pfo_fixtures(api, pfo_tips, now),
                                           {l["league_id"] for l in ranking})
        pfo_league_ids = {l["league_id"] for l in pfo_leagues}
        print("Souteze z tips.json (PFO), vyrazuji se cele: " + ("; ".join(
            f"{l['country']} / {l['league']} (ID {l['league_id']})" for l in pfo_leagues) or "-"))
        by_league = pfo.filter_fixtures(fixtures, {l["league_id"] for l in ranking}, now, stats)
        exclude_pfo_matches(by_league, pfo_tips, stats)
        exclude_pfo_leagues(by_league, pfo_leagues, stats)
        print(f"Zapasy z /fixtures: {len(fixtures)} | soutezi s kandidaty: {len(by_league)}\n")
        picks = pfo.select(ranking, by_league,
                           lambda fid: pfo.over25_odds(api.get("odds", {"fixture": fid, "bet": pfo.BET_ID})
                                                       .get("response")),
                           stats, scorer=scorer, tally=tally)
        if any(is_pfo_match(p, pfo_tips) for p in picks):
            raise RuntimeError("vyber obsahuje zapas z tips.json")
        if any(p["league_id"] in pfo_league_ids for p in picks):
            raise RuntimeError("vyber obsahuje soutez z tips.json")
    except Exception as e:
        print(f"\nTECHNICKA CHYBA: {type(e).__name__}: {e}")
        print("Novy vyber se nezverejni, fotbal.json zustava beze zmeny.")
        print(pfo.over_score.summary(tally, scorer.requests))
        pfo.print_usage(api)
        return 1

    print("\nFiltry (pocty zapasu):")
    for reason, count in stats.items():
        print(f"    {reason}: {count}")
    tips = fmt(picks)
    print(f"\nVybrano {len(tips)}/{NUM_TIPS}:")
    for p, t in zip(picks, tips):
        r = p["ranking"]
        print(f"    #{p['position']} {p['country']} / {p['league']} (Over 2.5 {pfo.over_pct(r):.2f} %, "
              f"{r['over']}/{r['played']}) | {t['Match']} | {t['Date']} | median {p['median']} -> "
              f"{t['Odds']} | bookmakeru {p['bookmakers']}{pfo.over_score.label(p)}"
              f"{' | locked' if t.get('locked') else ''}")
    print(pfo.over_score.summary(tally, scorer.requests))
    pfo.print_usage(api)
    if dry_run:
        print("\nDRY-RUN - fotbal.json se nezapisuje. Obsah by byl:\n" + dumps_tips(tips))
    else:
        write_tips(OUTPUT_APP1, tips)
        print(f"\nWritten: {OUTPUT_APP1.name} ({len(tips)} tips)")
    return 0


if __name__ == "__main__":
    sys.exit(main())