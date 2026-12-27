"""OVER SCORE - hodnoceni vyhovujicich zapasu uvnitr jedne souteze a minimalni hranice.

Pouzivaji: PFO (pfo/generate_tips.py), UFO (generate_tips1.py pres pravidla PFO)
a PHO (pho/generate_tips.py). Kombik / ACCA (acca-hot.mjs) pouziva aritmeticky
shodnou implementaci over-score.mjs. Podrobny popis a priklady: OVER_SCORE.md.

Pouziti (zebricky soutezi, kurzova pasma ani ostatni filtry se nemeni):
- 0 vyhovujicich zapasu v soutezi -> dalsi soutez (zadna historie se nestahuje),
- 1+ vyhovujicich zapasu -> OVER SCORE pro vsechny; nejlepsi kandidat = nejvyssi skore,
  pri shode (po zaokrouhleni na 6 des. mist) vyssi nezaokrouhleny median kurzu, pak
  drivejsi vykop, pak nizsi ID zapasu. Vybran je JEN kdyz splni minimalni hranici
      OVER SCORE >= 100 * over / played + OVER_SCORE_MIN_MARGIN   (4.0 procentni body),
  jinak se cela soutez preskoci a pokracuje se dalsi soutezi zebricku. Hranice je
  inkluzivni, z nezaokrouhlenych hodnot, nikdy se nesnizuje ani neomezuje na 100.

Over = fotbal aspon 3 goly za 90 minut (score.fulltime), hokej aspon 6 golu
v zakladni hraci dobe 60 minut (soucet 1.-3. tretiny, REG60).
Historie = dokoncene ligove zapasy STEJNE souteze (league ID) pred okamzikem vyberu,
bez play-off / vyrazovacich kol; aktualni sezona S, predchozi sezona S-1 jen kdyz
S nedava 5 zapasu pro "poslednich 5".

Metriky (kazda 0-100 bodu, oba tymy stejnou vahou, N = 5):
  M1 30 %  Over domaciho v poslednich N domacich + hosta v poslednich N venkovnich zapasech
  M2 25 %  golova forma: prumer golu (vstrelene + obdrzene) v poslednich N zapasech kazdeho tymu
  M3 20 %  podil Over obou tymu v aktualni sezone souteze
  M4 15 %  prumer vstrelenych + obdrzenych golu obou tymu v aktualni sezone souteze
  M5 10 %  podil Over v poslednich max. N vzajemnych ligovych zapasech (H2H, stejna soutez)

  rate(o, n)  = (o + max(0, N - n) * p0) / max(n, N)        o = pocet Over, n = pocet zapasu
  goals(g, n) = (g + max(0, N - n) * L0) / max(n, N)        g = soucet golu obou stran
  T(L)        = P(Poisson(L) >= k)                           k = 3 fotbal, k = 6 hokej
  M1 = 100 * (rate(domaci doma) + rate(host venku)) / 2
  M2 = 100 * T((goals(domaci N) + goals(host N)) / 2)
  M3 = 100 * (rate(domaci sezona) + rate(host sezona)) / 2
  M4 = 100 * T((goals(domaci sezona) + goals(host sezona)) / 2)
  M5 = 100 * rate(H2H)
  OVER SCORE = 0.30 M1 + 0.25 M2 + 0.20 M3 + 0.15 M4 + 0.10 M5      (0-100)

Neutralni hodnota chybejicich dat: p0 = historicky podil Over souteze ze stavajiciho
zebricku (over / played) a L0 = T^-1(p0) (ocekavany pocet golu, pri kterem Poisson
dava prave p0). Kazde chybejici pozorovani do vzorku N se doplni touto hodnotou,
takze tym bez historie se hodnoti jako prumerny tym sve souteze - nic nezvyhodnuje
ani neznevyhodnuje (vsichni kandidati jedne souteze maji stejne p0).

Technicka chyba API (HTTP, sit, chyby v tele, limit, neplatna odpoved) se NIKDY
nepovazuje za chybejici data ani za nulovou golovost - vyjimka se propaguje
a generator ji zpracuje stavajicim zpusobem (vyber se nezverejni).
"""
import math
import re

SAMPLE = 5
OVER_SCORE_MIN_MARGIN = 4.0   # absolutni procentni body nad historickou golovosti souteze
# Jen pro nepresnost IEEE 754 (napr. 63.99999999999999 misto 64.0 u souctu vah); 63.999 neprojde.
MARGIN_TOLERANCE = 1e-9
WEIGHTS = (("venue", 0.30), ("form", 0.25), ("season_over", 0.20), ("season_goals", 0.15), ("h2h", 0.10))
SCORE_DECIMALS = 6
SCORE_SCALE = 10 ** SCORE_DECIMALS
LAMBDA_MAX = 50.0
BISECT_STEPS = 100

FOOTBALL = {"key": "football", "over_goals": 3, "finished": frozenset({"FT", "AET", "PEN"}),
            "line": "Over 2.5 (90 min)"}
HOCKEY = {"key": "hockey", "over_goals": 6, "finished": frozenset({"FT", "AOT", "AP"}),
          "line": "Over 5.5 (REG60)"}

# Stejna vyrazovaci kola jako filtr kandidatu (PFO/PHO/ACCA); "Play Offs" = "Play-offs".
EXCLUDED_ROUND = re.compile(r"play-?offs?|liguilla|final|knockout|qualif", re.I)
_PERIOD = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")


def _int(value, minimum=0):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= minimum else None


def _excluded_round(text):
    text = str(text or "")
    return bool(EXCLUDED_ROUND.search(text) or EXCLUDED_ROUND.search(re.sub(r"\s+", "-", text)))


def _record(mid, ts, league_id, season, home, away, hg, ag):
    if None in (mid, ts, league_id, season, home, away, hg, ag) or home == away:
        return None
    return {"id": mid, "ts": ts, "league": league_id, "season": season, "home": home, "away": away,
            "hg": hg, "ag": ag}


def parse_football(item):
    """Dokonceny ligovy zapas API-Football -> zaznam s vysledkem za 90 minut, jinak None."""
    if not isinstance(item, dict):
        return None
    fixture, league = item.get("fixture") or {}, item.get("league") or {}
    teams, fulltime = item.get("teams") or {}, (item.get("score") or {}).get("fulltime") or {}
    if (fixture.get("status") or {}).get("short") not in FOOTBALL["finished"] or _excluded_round(league.get("round")):
        return None
    return _record(_int(fixture.get("id"), 1), _int(fixture.get("timestamp"), 1), _int(league.get("id"), 1),
                   _int(league.get("season"), 1), _int((teams.get("home") or {}).get("id"), 1),
                   _int((teams.get("away") or {}).get("id"), 1), _int(fulltime.get("home")), _int(fulltime.get("away")))


def _period(value):
    if isinstance(value, dict):
        return _int(value.get("home")), _int(value.get("away"))
    match = _PERIOD.match(value) if isinstance(value, str) else None
    return (int(match.group(1)), int(match.group(2))) if match else (None, None)


def reg60_score(game):
    """Skore REG60 (soucet 1.-3. tretiny); bez tretin jen u FT (skoncilo v 60 min), jinak None."""
    periods = game.get("periods") or {}
    parts = [_period(periods.get(p)) for p in ("first", "second", "third")]
    if all(h is not None and a is not None for h, a in parts):
        return sum(h for h, _ in parts), sum(a for _, a in parts)
    scores = game.get("scores") or {}
    if (game.get("status") or {}).get("short") == "FT":
        return _int(scores.get("home")), _int(scores.get("away"))
    return None, None


def parse_hockey(item):
    """Dokonceny ligovy zapas API-Hockey -> zaznam se skore REG60, jinak None."""
    if not isinstance(item, dict):
        return None
    league, teams = item.get("league") or {}, item.get("teams") or {}
    rnd = " ".join(str(x) for x in (item.get("stage"), item.get("week")) if x not in (None, ""))
    if (item.get("status") or {}).get("short") not in HOCKEY["finished"] or _excluded_round(rnd):
        return None
    hg, ag = reg60_score(item)
    return _record(_int(item.get("id"), 1), _int(item.get("timestamp"), 1), _int(league.get("id"), 1),
                   _int(league.get("season"), 1), _int((teams.get("home") or {}).get("id"), 1),
                   _int((teams.get("away") or {}).get("id"), 1), hg, ag)


PARSERS = {"football": parse_football, "hockey": parse_hockey}


# ===== Matematika =====

def poisson_over(lam, k):
    """T(L) = P(X >= k) pro X ~ Poisson(L)."""
    if lam <= 0:
        return 0.0
    term = math.exp(-lam)
    cdf = term
    for i in range(1, k):
        term *= lam / i
        cdf += term
    return min(1.0, max(0.0, 1.0 - cdf))


def neutral_goals(p0, k):
    """L0 = T^-1(p0) pulenim intervalu <0, LAMBDA_MAX> (T je rostouci)."""
    lo, hi = 0.0, LAMBDA_MAX
    for _ in range(BISECT_STEPS):
        mid = (lo + hi) / 2
        if poisson_over(mid, k) < p0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def shrink(total, n, neutral):
    """Prumer na vzorek aspon SAMPLE; chybejici pozorovani = neutralni hodnota."""
    return (total + max(0, SAMPLE - n) * neutral) / max(n, SAMPLE)


def score_key(score):
    """Skore zaokrouhlene na SCORE_DECIMALS (ROUND_HALF_UP) jako cele cislo - pro porovnani shody."""
    return math.floor(score * SCORE_SCALE + 0.5)


def _recent(matches):
    return sorted(matches, key=lambda m: (-m["ts"], -m["id"]))


def compute(k, p0, home, away, season, matches, h2h, now_ts):
    """OVER SCORE jednoho kandidata (cista funkce). matches = zaznamy souteze (sezony S a S-1),
    h2h = vzajemne zapasy ve stejne soutezi. Vse po now_ts se ignoruje."""
    lam0 = neutral_goals(p0, k)
    ok = home is not None and away is not None and season is not None
    valid = [m for m in matches if ok and m["ts"] < now_ts and m["season"] in (season, season - 1)]
    has = lambda m, t: t in (m["home"], m["away"])
    home_home = _recent(m for m in valid if m["home"] == home)[:SAMPLE]
    away_away = _recent(m for m in valid if m["away"] == away)[:SAMPLE]
    home_last = _recent(m for m in valid if has(m, home))[:SAMPLE]
    away_last = _recent(m for m in valid if has(m, away))[:SAMPLE]
    home_season = [m for m in valid if m["season"] == season and has(m, home)]
    away_season = [m for m in valid if m["season"] == season and has(m, away)]
    pair = _recent(m for m in (h2h if ok else []) if m["ts"] < now_ts and {m["home"], m["away"]} == {home, away})[:SAMPLE]

    def rate(ms):
        return shrink(sum(1 for m in ms if m["hg"] + m["ag"] >= k), len(ms), p0)

    def goals(ms):
        return shrink(sum(m["hg"] + m["ag"] for m in ms), len(ms), lam0)

    metrics = {
        "venue": 100 * (rate(home_home) + rate(away_away)) / 2,
        "form": 100 * poisson_over((goals(home_last) + goals(away_last)) / 2, k),
        "season_over": 100 * (rate(home_season) + rate(away_season)) / 2,
        "season_goals": 100 * poisson_over((goals(home_season) + goals(away_season)) / 2, k),
        "h2h": 100 * rate(pair),
    }
    score = 0.0
    for name, weight in WEIGHTS:
        score += weight * metrics[name]
    samples = {"home_home": len(home_home), "away_away": len(away_away), "home_last": len(home_last),
               "away_last": len(away_last), "home_season": len(home_season), "away_season": len(away_season),
               "h2h": len(pair)}
    return {"score": score, "key": score_key(score), "metrics": metrics, "samples": samples,
            "neutral": {"p0": p0, "lambda0": lam0}}


# ===== Data jednoho behu (cache) =====

class History:
    """Historie jednoho sportu pro jeden beh. Kazda kombinace (soutez, sezona) a kazda dvojice
    tymu pro H2H se stahuje nejvyse jednou. fetch_season(league_id, season) a
    fetch_h2h(league_id, home_id, away_id) vraci pole response API, nebo pri technicke
    chybe vyhodi vyjimku (nikdy prazdne pole misto chyby)."""

    def __init__(self, sport, fetch_season, fetch_h2h, now, max_requests=None):
        self.sport = sport
        self.parse = PARSERS[sport["key"]]
        self.fetch_season = fetch_season
        self.fetch_h2h = fetch_h2h
        self.now_ts = int(now.timestamp())
        self.max_requests = max_requests
        self.seasons = {}
        self.pairs = {}
        self.requests = 0

    def _count(self):
        if self.max_requests is not None and self.requests >= self.max_requests:
            raise RuntimeError(f"OVER SCORE: prekrocen limit {self.max_requests} pozadavku na historii v jednom behu")
        self.requests += 1

    def _parse_all(self, response, what):
        if not isinstance(response, list):
            raise ValueError(f"{what}: neplatna odpoved API (response neni pole)")
        return [r for r in map(self.parse, response) if r is not None]

    def season(self, league_id, season):
        key = (league_id, season)
        if key not in self.seasons:
            self._count()
            records = self._parse_all(self.fetch_season(league_id, season), f"soutez {league_id}/{season}")
            self.seasons[key] = [r for r in records if r["league"] == league_id and r["season"] == season]
        return self.seasons[key]

    def cached_season(self, league_id, season):
        return self.seasons.get((league_id, season))

    def h2h(self, league_id, home, away):
        key = (league_id, min(home, away), max(home, away))
        if key not in self.pairs:
            self._count()
            records = self._parse_all(self.fetch_h2h(league_id, home, away), f"H2H {home}-{away}")
            self.pairs[key] = [r for r in records if r["league"] == league_id and {r["home"], r["away"]} == {home, away}]
        return self.pairs[key]


def _ids(c):
    return _int(c.get("season"), 1), _int(c.get("home_id"), 1), _int(c.get("away_id"), 1)


def _needs_previous(matches, home, away, now_ts):
    """Predchozi sezona je potreba, kdyz aktualni nedava 5 zapasu pro nekterou "poslednich 5" metriku."""
    past = [m for m in matches if m["ts"] < now_ts]
    return (sum(1 for m in past if m["home"] == home) < SAMPLE
            or sum(1 for m in past if m["away"] == away) < SAMPLE
            or sum(1 for m in past if home in (m["home"], m["away"])) < SAMPLE
            or sum(1 for m in past if away in (m["home"], m["away"])) < SAMPLE)


def score_league(history, league, candidates):
    """OVER SCORE pro vsechny vyhovujici kandidaty jedne souteze (1 i vice kandidatu).
    league = radek zebricku (league_id, over, played); kandidat = home_id, away_id, season."""
    league_id, k = league["league_id"], history.sport["over_goals"]
    p0 = league["over"] / league["played"]
    now_ts = history.now_ts
    known = [ids for ids in map(_ids, candidates) if None not in ids]
    for s in sorted({season for season, _, _ in known}):
        current = history.season(league_id, s)
        if any(_needs_previous(current, home, away, now_ts) for season, home, away in known if season == s):
            history.season(league_id, s - 1)
    results = []
    for c in candidates:
        season, home, away = _ids(c)
        matches, pair = [], []
        if None not in (season, home, away):
            matches = history.season(league_id, season) + (history.cached_season(league_id, season - 1) or [])
            local = [m for m in matches if m["ts"] < now_ts and {m["home"], m["away"]} == {home, away}]
            pair = local if len(local) >= SAMPLE else history.h2h(league_id, home, away)
        results.append(compute(k, p0, home, away, season, matches, pair, now_ts))
    return results


def league_pct(league):
    """Historicka golovost souteze v % (nezaokrouhlena): 100 * over / played."""
    return 100 * league["over"] / league["played"]


def required_score(league):
    """Minimalni OVER SCORE pro vyber ze souteze: golovost + 4.0 b. (bez omezeni na 100)."""
    return league_pct(league) + OVER_SCORE_MIN_MARGIN


def passes(score, required):
    """Inkluzivni porovnani nezaokrouhlenych hodnot (tolerance jen pro chybu plovouci carky)."""
    return score + MARGIN_TOLERANCE >= required


def new_tally():
    """Pocitadla jednoho behu pro souhrn v logu."""
    return {"leagues": 0, "candidates": 0, "passed": 0, "skipped": 0, "picked": 0}


def summary(tally, requests=None):
    req = "neevidovano" if requests is None else str(requests)
    return (f"OVER SCORE souhrn: hodnocenych soutezi {tally['leagues']} | hodnocenych kandidatu {tally['candidates']} "
            f"(PASS {tally['passed']}, SKIP {tally['candidates'] - tally['passed']}) | preskocenych soutezi "
            f"{tally['skipped']} | vybranych zapasu {tally['picked']} | dodatecnych API pozadavku na OVER SCORE {req}")


def metrics_text(result):
    m, n = result["metrics"], result["samples"]
    return (f"M1 doma/venku {m['venue']:.2f} ({n['home_home']}+{n['away_away']}) | M2 forma {m['form']:.2f} "
            f"({n['home_last']}+{n['away_last']}) | M3 Over sezony {m['season_over']:.2f} "
            f"({n['home_season']}+{n['away_season']}) | M4 goly sezony {m['season_goals']:.2f} | "
            f"M5 H2H {m['h2h']:.2f} ({n['h2h']}/{SAMPLE})")


def describe(result):
    return f"OVER SCORE {result['score']:.2f} | {metrics_text(result)}"


def label(pick):
    """Doplnek radku logu vybraneho zapasu."""
    result, required = pick.get("over_score"), pick.get("over_score_required")
    if result is None or required is None:
        return ""
    return f" | OVER SCORE {result['score']:.2f} >= min. {required:.2f} (PASS)"


def choose(qualifying, scorer, league, id_key, log=print, tally=None):
    """Vyber zapasu ze souteze. qualifying = kandidati, kteri splnili VSECHNY stavajici podminky
    (vcetne kurzu), s klici median, kickoff, home, away a id_key. scorer(league, kandidati) ->
    vysledky compute. Vrati nejlepsiho kandidata, jen kdyz splni minimalni hranici, jinak None."""
    if not qualifying:
        return None
    pct, required = league_pct(league), required_score(league)
    log(f"    OVER SCORE | {league.get('country', '?')} / {league.get('league', '?')} | golovost souteze "
        f"{pct:.4f} % | pozadovane min. OVER SCORE {required:.4f} (golovost + {OVER_SCORE_MIN_MARGIN} b.) | "
        f"vyhovujicich kandidatu {len(qualifying)}")
    results = scorer(league, qualifying)
    if len(results) != len(qualifying):
        raise ValueError("OVER SCORE: pocet vysledku neodpovida poctu kandidatu")
    scored = [dict(c, over_score=r, over_score_required=required) for c, r in zip(qualifying, results)]
    best = min(scored, key=lambda c: (-c["over_score"]["key"], -c["median"], c["kickoff"], c[id_key]))
    selected = passes(best["over_score"]["score"], required)
    for c in scored:
        r = c["over_score"]
        log(f"      {c['home']} - {c['away']} | median {c['median']} | {metrics_text(r)} | OVER SCORE {r['score']:.4f} "
            f"| rozdil vs golovost {r['score'] - pct:+.4f} b. | {'PASS' if passes(r['score'], required) else 'SKIP'} | "
            f"{'VYBRAN' if selected and c is best else 'nevybran'}")
    if tally is not None:
        tally["leagues"] += 1
        tally["candidates"] += len(scored)
        tally["passed"] += sum(1 for c in scored if passes(c["over_score"]["score"], required))
        tally["picked" if selected else "skipped"] += 1
    if not selected:
        log(f"    -> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE {best['over_score']['score']:.4f} "
            f"({best['home']} - {best['away']}) < pozadovane {required:.4f} (golovost {pct:.4f} % + "
            f"{OVER_SCORE_MIN_MARGIN} b.), pokracuje se dalsi soutezi")
        return None
    log(f"    -> vybran nejvyssi OVER SCORE ({len(scored)} vyhovujicich): {best['home']} - {best['away']} "
        f"| {best['over_score']['score']:.4f} >= {required:.4f}")
    return best
