// OVER SCORE pro Kombik / ACCA (acca-hot.mjs) - aritmeticky shodna implementace
// over_score.py (PFO, UFO, PHO). Vzorec, neutralni hodnoty a priklady: OVER_SCORE.md.
//
// Hodnoti VYHRADNE zapasy jedne souteze, ktere uz splnily vsechny stavajici podminky
// (vcetne kurzu): 1+ zapasu -> OVER SCORE pro vsechny, nejlepsi = nejvyssi skore, pri shode
// (6 des. mist) vyssi nezaokrouhleny median, drivejsi vykop, nizsi ID. Vybran je JEN kdyz
// OVER SCORE >= 100 * over / played + OVER_SCORE_MIN_MARGIN (4.0 b., inkluzivne, bez stropu 100),
// jinak se cela soutez preskoci.
// Technicka chyba API se nikdy nepovazuje za chybejici data ani za nulovou golovost.

export const SAMPLE = 5;
export const OVER_SCORE_MIN_MARGIN = 4.0;   // absolutni procentni body nad historickou golovosti souteze
// Jen pro nepresnost IEEE 754 (napr. 63.99999999999999 misto 64.0 u souctu vah); 63.999 neprojde.
export const MARGIN_TOLERANCE = 1e-9;
export const WEIGHTS = Object.freeze([['venue', 0.30], ['form', 0.25], ['season_over', 0.20], ['season_goals', 0.15], ['h2h', 0.10]]);
export const SCORE_DECIMALS = 6;
const SCORE_SCALE = 10 ** SCORE_DECIMALS;
const LAMBDA_MAX = 50;
const BISECT_STEPS = 100;

export const OVER_SPORTS = Object.freeze({
    football: Object.freeze({ key: 'football', overGoals: 3, finished: Object.freeze(['FT', 'AET', 'PEN']), line: 'Over 2.5 (90 min)' }),
    hockey: Object.freeze({ key: 'hockey', overGoals: 6, finished: Object.freeze(['FT', 'AOT', 'AP']), line: 'Over 5.5 (REG60)' }),
});

const EXCLUDED_ROUND_RE = /play-?offs?|liguilla|final|knockout|qualif/i;
const PERIOD_RE = /^\s*(\d+)\s*-\s*(\d+)\s*$/;
const int = (v, min = 0) => (Number.isInteger(v) && v >= min ? v : null);
const excludedRound = r => { const t = String(r ?? ''); return EXCLUDED_ROUND_RE.test(t) || EXCLUDED_ROUND_RE.test(t.replace(/\s+/g, '-')); };

function record(id, ts, league, season, home, away, hg, ag) {
    if ([id, ts, league, season, home, away, hg, ag].some(v => v === null) || home === away) return null;
    return { id, ts, league, season, home, away, hg, ag };
}

// Dokonceny ligovy zapas API-Football -> zaznam s vysledkem za 90 minut (score.fulltime), jinak null.
export function parseFootball(item) {
    if (!item || typeof item !== 'object') return null;
    const fx = item.fixture || {}, lg = item.league || {}, teams = item.teams || {}, ft = item.score?.fulltime || {};
    if (!OVER_SPORTS.football.finished.includes(fx.status?.short) || excludedRound(lg.round)) return null;
    return record(int(fx.id, 1), int(fx.timestamp, 1), int(lg.id, 1), int(lg.season, 1), int(teams.home?.id, 1),
        int(teams.away?.id, 1), int(ft.home), int(ft.away));
}

function period(v) {
    if (v && typeof v === 'object') return [int(v.home), int(v.away)];
    const m = typeof v === 'string' ? PERIOD_RE.exec(v) : null;
    return m ? [Number(m[1]), Number(m[2])] : [null, null];
}

// Skore REG60 (soucet 1.-3. tretiny); bez tretin jen u FT (skoncilo v 60 min), jinak [null, null].
export function reg60Score(game) {
    const periods = game.periods || {};
    const parts = ['first', 'second', 'third'].map(p => period(periods[p]));
    if (parts.every(([h, a]) => h !== null && a !== null)) return [parts.reduce((s, [h]) => s + h, 0), parts.reduce((s, [, a]) => s + a, 0)];
    if (game.status?.short === 'FT') return [int(game.scores?.home), int(game.scores?.away)];
    return [null, null];
}

// Dokonceny ligovy zapas API-Hockey -> zaznam se skore REG60, jinak null.
export function parseHockey(item) {
    if (!item || typeof item !== 'object') return null;
    const lg = item.league || {}, teams = item.teams || {};
    const round = [item.stage, item.week].filter(x => x != null && x !== '').join(' ');
    if (!OVER_SPORTS.hockey.finished.includes(item.status?.short) || excludedRound(round)) return null;
    const [hg, ag] = reg60Score(item);
    return record(int(item.id, 1), int(item.timestamp, 1), int(lg.id, 1), int(lg.season, 1), int(teams.home?.id, 1),
        int(teams.away?.id, 1), hg, ag);
}

const PARSERS = { football: parseFootball, hockey: parseHockey };

// ===== Matematika =====
// T(L) = P(X >= k) pro X ~ Poisson(L).
export function poissonOver(lam, k) {
    if (lam <= 0) return 0;
    let term = Math.exp(-lam), cdf = term;
    for (let i = 1; i < k; i++) { term *= lam / i; cdf += term; }
    return Math.min(1, Math.max(0, 1 - cdf));
}
// L0 = T^-1(p0) pulenim intervalu <0, LAMBDA_MAX>.
export function neutralGoals(p0, k) {
    let lo = 0, hi = LAMBDA_MAX;
    for (let i = 0; i < BISECT_STEPS; i++) {
        const mid = (lo + hi) / 2;
        if (poissonOver(mid, k) < p0) lo = mid; else hi = mid;
    }
    return (lo + hi) / 2;
}
export const shrink = (total, n, neutral) => (total + Math.max(0, SAMPLE - n) * neutral) / Math.max(n, SAMPLE);
export const scoreKey = score => Math.floor(score * SCORE_SCALE + 0.5);
const recent = ms => [...ms].sort((a, b) => (b.ts - a.ts) || (b.id - a.id));
const sum = (ms, f) => ms.reduce((s, m) => s + f(m), 0);

// OVER SCORE jednoho kandidata (cista funkce) - viz over_score.compute.
export function compute(k, p0, home, away, season, matches, h2h, nowTs) {
    const lam0 = neutralGoals(p0, k);
    const ok = home !== null && away !== null && season !== null;
    const valid = ok ? matches.filter(m => m.ts < nowTs && (m.season === season || m.season === season - 1)) : [];
    const has = (m, t) => m.home === t || m.away === t;
    const homeHome = recent(valid.filter(m => m.home === home)).slice(0, SAMPLE);
    const awayAway = recent(valid.filter(m => m.away === away)).slice(0, SAMPLE);
    const homeLast = recent(valid.filter(m => has(m, home))).slice(0, SAMPLE);
    const awayLast = recent(valid.filter(m => has(m, away))).slice(0, SAMPLE);
    const homeSeason = valid.filter(m => m.season === season && has(m, home));
    const awaySeason = valid.filter(m => m.season === season && has(m, away));
    const pair = ok ? recent(h2h.filter(m => m.ts < nowTs && ((m.home === home && m.away === away) || (m.home === away && m.away === home)))).slice(0, SAMPLE) : [];
    const rate = ms => shrink(sum(ms, m => (m.hg + m.ag >= k ? 1 : 0)), ms.length, p0);
    const goals = ms => shrink(sum(ms, m => m.hg + m.ag), ms.length, lam0);
    const metrics = {
        venue: 100 * (rate(homeHome) + rate(awayAway)) / 2,
        form: 100 * poissonOver((goals(homeLast) + goals(awayLast)) / 2, k),
        season_over: 100 * (rate(homeSeason) + rate(awaySeason)) / 2,
        season_goals: 100 * poissonOver((goals(homeSeason) + goals(awaySeason)) / 2, k),
        h2h: 100 * rate(pair),
    };
    let score = 0;
    for (const [name, weight] of WEIGHTS) score += weight * metrics[name];
    const samples = { home_home: homeHome.length, away_away: awayAway.length, home_last: homeLast.length, away_last: awayLast.length,
        home_season: homeSeason.length, away_season: awaySeason.length, h2h: pair.length };
    return { score, key: scoreKey(score), metrics, samples, neutral: { p0, lambda0: lam0 } };
}

// ===== Data jednoho behu (cache) =====
// fetchSeason(leagueId, season) a fetchH2h(leagueId, homeId, awayId) vraci pole response API,
// nebo pri technicke chybe vyhodi vyjimku. Kazda (soutez, sezona) a dvojice se stahuje nejvyse jednou.
export class History {
    constructor(sport, fetchSeason, fetchH2h, nowMs, { maxRequests = Infinity } = {}) {
        this.sport = sport;
        this.parse = PARSERS[sport.key];
        this.fetchSeason = fetchSeason;
        this.fetchH2h = fetchH2h;
        this.nowTs = Math.floor(nowMs / 1000);
        this.maxRequests = maxRequests;
        this.seasons = new Map();
        this.pairs = new Map();
        this.requests = 0;
    }
    count() {
        if (this.requests >= this.maxRequests) throw new Error('OVER SCORE: prekrocen limit ' + this.maxRequests + ' pozadavku na historii v jednom behu (' + this.sport.key + ')');
        this.requests++;
    }
    parseAll(response, what) {
        if (!Array.isArray(response)) throw new Error(what + ': neplatna odpoved API (response neni pole)');
        return response.map(this.parse).filter(r => r !== null);
    }
    async season(leagueId, season) {
        const key = leagueId + '/' + season;
        if (!this.seasons.has(key)) {
            this.count();
            const records = this.parseAll(await this.fetchSeason(leagueId, season), 'soutez ' + key);
            this.seasons.set(key, records.filter(r => r.league === leagueId && r.season === season));
        }
        return this.seasons.get(key);
    }
    cachedSeason(leagueId, season) { return this.seasons.get(leagueId + '/' + season) ?? null; }
    async h2h(leagueId, home, away) {
        const key = leagueId + '/' + Math.min(home, away) + '-' + Math.max(home, away);
        if (!this.pairs.has(key)) {
            this.count();
            const records = this.parseAll(await this.fetchH2h(leagueId, home, away), 'H2H ' + home + '-' + away);
            this.pairs.set(key, records.filter(r => r.league === leagueId && ((r.home === home && r.away === away) || (r.home === away && r.away === home))));
        }
        return this.pairs.get(key);
    }
}

const ids = c => [int(c.season, 1), int(c.homeId, 1), int(c.awayId, 1)];
// Predchozi sezona je potreba, kdyz aktualni nedava 5 zapasu pro nekterou "poslednich 5" metriku.
function needsPrevious(matches, home, away, nowTs) {
    const past = matches.filter(m => m.ts < nowTs);
    const n = f => past.filter(f).length;
    return n(m => m.home === home) < SAMPLE || n(m => m.away === away) < SAMPLE
        || n(m => m.home === home || m.away === home) < SAMPLE || n(m => m.home === away || m.away === away) < SAMPLE;
}

// OVER SCORE pro vsechny vyhovujici kandidaty jedne souteze (1 i vice kandidatu).
// league = { leagueId, over, played }; kandidat = { season, homeId, awayId }.
export async function scoreLeague(history, league, candidates) {
    const k = history.sport.overGoals, p0 = league.over / league.played, nowTs = history.nowTs;
    const known = candidates.map(ids).filter(x => !x.includes(null));
    for (const s of [...new Set(known.map(([season]) => season))].sort((a, b) => a - b)) {
        const current = await history.season(league.leagueId, s);
        if (known.some(([season, home, away]) => season === s && needsPrevious(current, home, away, nowTs))) await history.season(league.leagueId, s - 1);
    }
    const results = [];
    for (const c of candidates) {
        const [season, home, away] = ids(c);
        let matches = [], pair = [];
        if (season !== null && home !== null && away !== null) {
            matches = [...await history.season(league.leagueId, season), ...(history.cachedSeason(league.leagueId, season - 1) || [])];
            const local = matches.filter(m => m.ts < nowTs && ((m.home === home && m.away === away) || (m.home === away && m.away === home)));
            pair = local.length >= SAMPLE ? local : await history.h2h(league.leagueId, home, away);
        }
        results.push(compute(k, p0, home, away, season, matches, pair, nowTs));
    }
    return results;
}

// Historicka golovost souteze v % (nezaokrouhlena) a minimalni OVER SCORE (bez omezeni na 100).
export const leaguePct = league => 100 * league.over / league.played;
export const requiredScore = league => leaguePct(league) + OVER_SCORE_MIN_MARGIN;
// Inkluzivni porovnani nezaokrouhlenych hodnot (tolerance jen pro chybu plovouci carky).
export const passes = (score, required) => score + MARGIN_TOLERANCE >= required;
export const newTally = () => ({ leagues: 0, candidates: 0, passed: 0, skipped: 0, picked: 0 });

export function summary(t, requests = null) {
    return 'OVER SCORE souhrn: hodnocenych soutezi ' + t.leagues + ' | hodnocenych kandidatu ' + t.candidates + ' (PASS ' + t.passed + ', SKIP '
        + (t.candidates - t.passed) + ') | preskocenych soutezi ' + t.skipped + ' | vybranych zapasu ' + t.picked
        + ' | dodatecnych API pozadavku na OVER SCORE ' + (requests === null ? 'neevidovano' : requests);
}

export function metricsText(r) {
    const m = r.metrics, n = r.samples;
    return 'M1 doma/venku ' + m.venue.toFixed(2) + ' (' + n.home_home + '+' + n.away_away + ') | M2 forma ' + m.form.toFixed(2) + ' (' + n.home_last + '+'
        + n.away_last + ') | M3 Over sezony ' + m.season_over.toFixed(2) + ' (' + n.home_season + '+' + n.away_season + ') | M4 goly sezony '
        + m.season_goals.toFixed(2) + ' | M5 H2H ' + m.h2h.toFixed(2) + ' (' + n.h2h + '/' + SAMPLE + ')';
}

export function describe(r) {
    return 'OVER SCORE ' + r.score.toFixed(2) + ' | ' + metricsText(r);
}

const sign = v => (v >= 0 ? '+' : '') + v.toFixed(4);

// Vyber zapasu ze souteze. qualifying = kandidati, kteri splnili VSECHNY stavajici podminky.
// pick = { median, kickoffMs, id, label } - pristup k udajum kandidata pro rozhodnuti pri shode.
// Vrati { item, overScore, required } jen kdyz nejlepsi kandidat splni hranici, jinak null.
export async function chooseBest(qualifying, scorer, league, pick, log = () => {}, tally = null) {
    if (!qualifying.length) return null;
    const pct = leaguePct(league), required = requiredScore(league);
    log('    OVER SCORE | ' + (league.country ?? '?') + ' / ' + (league.league ?? '?') + ' | golovost souteze ' + pct.toFixed(4) + ' % | pozadovane min. OVER SCORE '
        + required.toFixed(4) + ' (golovost + ' + OVER_SCORE_MIN_MARGIN.toFixed(1) + ' b.) | vyhovujicich kandidatu ' + qualifying.length);
    const results = await scorer(league, qualifying);
    if (!Array.isArray(results) || results.length !== qualifying.length) throw new Error('OVER SCORE: pocet vysledku neodpovida poctu kandidatu');
    const scored = qualifying.map((item, i) => ({ item, overScore: results[i], required }));
    const best = scored.reduce((a, b) => {
        const d = (b.overScore.key - a.overScore.key) || (pick.median(b.item) - pick.median(a.item))
            || (pick.kickoffMs(a.item) - pick.kickoffMs(b.item)) || (pick.id(a.item) - pick.id(b.item));
        return d > 0 ? b : a;
    });
    const selected = passes(best.overScore.score, required);
    for (const s of scored) {
        log('      ' + pick.label(s.item) + ' | median ' + pick.median(s.item) + ' | ' + metricsText(s.overScore) + ' | OVER SCORE ' + s.overScore.score.toFixed(4)
            + ' | rozdil vs golovost ' + sign(s.overScore.score - pct) + ' b. | ' + (passes(s.overScore.score, required) ? 'PASS' : 'SKIP') + ' | '
            + (selected && s === best ? 'VYBRAN' : 'nevybran'));
    }
    if (tally) {
        tally.leagues++;
        tally.candidates += scored.length;
        tally.passed += scored.filter(s => passes(s.overScore.score, required)).length;
        if (selected) tally.picked++; else tally.skipped++;
    }
    if (!selected) {
        log('    -> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE ' + best.overScore.score.toFixed(4) + ' (' + pick.label(best.item) + ') < pozadovane ' + required.toFixed(4)
            + ' (golovost ' + pct.toFixed(4) + ' % + ' + OVER_SCORE_MIN_MARGIN.toFixed(1) + ' b.), pokracuje se dalsi soutezi');
        return null;
    }
    log('    -> vybran nejvyssi OVER SCORE (' + scored.length + ' vyhovujicich): ' + pick.label(best.item) + ' | ' + best.overScore.score.toFixed(4) + ' >= ' + required.toFixed(4));
    return best;
}
