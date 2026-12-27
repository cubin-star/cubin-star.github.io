// ACCA (mobilni aplikace) - smiseny vyber hot.json: fotbal Over 2.5 (bet 5, 90 min)
// a hokej Over 5.5 (bet 52, zakladni hraci doba 60 min bez prodlouzeni a najezdu).
// Souteze obou sportu tvori JEDEN zebricek podle presneho podilu over/played
// (sestupne, pri shode vetsi vzorek, pak sport a league_id). Vyber postupuje od
// nejvyse umistene souteze dolu a ze souteze bere jeden zapas: ze vsech vyhovujicich
// (1 i vice) ten s nejvyssim OVER SCORE (over-score.mjs; pri shode vyssi median, drivejsi
// vykop, nizsi ID), ale jen kdyz OVER SCORE >= golovost souteze + 4.0 b. - jinak se
// soutez preskoci. Zadny nahodny prvek, zadne kvoty sportu.
// Pri nedostatku vyhovujicich zapasu se podminky NEUVOLNUJI - vysledek je prazdny.
import { readFileSync } from 'fs';
import { join } from 'path';
import { OVER_SPORTS, History, scoreLeague, chooseBest, newTally, summary } from './over-score.mjs';

export const ACCA = Object.freeze({
    count: 6,
    minOddsMilli: 1850,          // 1.85 vcetne, porovnava se median PRED zaokrouhlenim (jen smiseny mobilni ACCA)
    maxOddsMilli: 2600,          // 2.60 vcetne
    minBookmakers: 3,
    maxPerCountry: 2,
    minPlayed: 30,
    leagueGlobalCap: 2,          // globalni limit ligy hlavni skupiny (jen fotbal), nikdy se neuvolnuje
    windowMs: 24 * 3600e3,
    minIntervalMs: 260,          // max. 4 req/s a max. 231 req/min (limit API 240/min)
    overScoreMaxRequests: 500,   // pojistka: max. pozadavku na historii OVER SCORE za beh pro kazdy sport
    timeZone: 'Europe/Prague',
});

export const SPORTS = Object.freeze({
    football: Object.freeze({ key: 'football', label: 'FOOTBALL', bet: 5, tip: 'Over 2.5', order: 0,
        base: 'https://v3.football.api-sports.io', ranking: join('pfo', 'league_ranking.json') }),
    hockey: Object.freeze({ key: 'hockey', label: 'HOCKEY', bet: 52, tip: 'Over 5.5', order: 1,
        base: 'https://v1.hockey.api-sports.io', ranking: join('acca', 'hockey_league_ranking.json') }),
});

// Stejna vylouceni jako PFO/UFO (pfo/generate_tips.py: EXCLUDED_COUNTRIES, EXCLUDED_LEAGUE, EXCLUDED_ROUND).
export const EXCLUDED_COUNTRIES = new Set(['russia', 'belarus', 'ukraine']);
export const EXCLUDED_LEAGUE_RE = /women|femen|femin|frauen|damen|ladies|u-?1\d|u-?2[0-3]|youth|junior|juvenil|primavera|reserve|\bcup\b|pokal|copa|coupe|coppa|ta[cç]a|beker|friendl|play-?offs?/i;
export const EXCLUDED_ROUND_RE = /play-?offs?|liguilla|final|knockout|qualif/i;
const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;

export const normCountry = s => String(s ?? '').trim().toLowerCase().replace(/[-_\s]+/g, ' ');
// API pise zeme se spojovniky ("New-Zealand", "Czech-Republic") - zobrazuje se prirozene.
export const displayCountry = s => String(s ?? '').trim().replace(/[-_\s]+/g, ' ');
export const sportKey = (sport, id) => sport + ':' + id;
export const isExcludedCountry = c => EXCLUDED_COUNTRIES.has(normCountry(c));
// "Play Offs" (s mezerou, typicke pro hokej) se posuzuje stejne jako "Play-offs".
const matchesEither = (re, s) => { const t = String(s ?? ''); return re.test(t) || re.test(t.replace(/\s+/g, '-')); };
export const isExcludedLeagueName = n => matchesEither(EXCLUDED_LEAGUE_RE, n);
export const isExcludedRound = r => matchesEither(EXCLUDED_ROUND_RE, r);

// --- Zebricek --------------------------------------------------------------
export function parseRanking(sport, doc) {
    if (!SPORTS[sport]) throw new Error('neznamy sport ' + sport);
    if (!doc || !Array.isArray(doc.leagues)) throw new Error(sport + ': zebricek nema pole leagues');
    const seen = new Set();
    return doc.leagues.map(l => {
        const ok = Number.isInteger(l?.league_id) && Number.isInteger(l?.played) && Number.isInteger(l?.over) && l.played > 0 && l.over >= 0 && l.over <= l.played;
        if (!ok) throw new Error(sport + ': neplatny radek zebricku ' + JSON.stringify(l));
        if (seen.has(l.league_id)) throw new Error(sport + ': duplicitni league_id ' + l.league_id);
        seen.add(l.league_id);
        return { sport, leagueId: l.league_id, country: String(l.country ?? ''), league: String(l.league ?? ''), played: l.played, over: l.over };
    });
}
// Presne porovnani zlomku over/played (krizovym nasobenim celych cisel, bez zaokrouhleni).
export function compareRank(a, b) {
    return (b.over * a.played - a.over * b.played)
        || (b.played - a.played)
        || (SPORTS[a.sport].order - SPORTS[b.sport].order)
        || (a.leagueId - b.leagueId);
}
export function buildCombinedRanking(...lists) {
    return lists.flat()
        .filter(l => l.played >= ACCA.minPlayed && !isExcludedCountry(l.country) && !isExcludedLeagueName(l.league))
        .sort(compareRank);
}
export function loadCombinedRanking(baseDir = '.') {
    const read = sport => parseRanking(sport, JSON.parse(readFileSync(join(baseDir, SPORTS[sport].ranking), 'utf-8')));
    return buildCombinedRanking(read('football'), read('hockey'));
}
export const overPct = l => 100 * l.over / l.played;

// --- Zapasy -----------------------------------------------------------------
export function fromFootballFixture(f) {
    return { sport: 'football', id: f?.fixture?.id, leagueId: f?.league?.id, leagueName: f?.league?.name, country: f?.league?.country,
        round: f?.league?.round, status: f?.fixture?.status?.short, kickoff: f?.fixture?.date,
        home: f?.teams?.home?.name, away: f?.teams?.away?.name,
        season: f?.league?.season, homeId: f?.teams?.home?.id, awayId: f?.teams?.away?.id };
}
export function fromHockeyGame(g) {
    return { sport: 'hockey', id: g?.id, leagueId: g?.league?.id, leagueName: g?.league?.name, country: g?.country?.name,
        round: [g?.stage, g?.week].filter(x => x != null && x !== '').join(' '), status: g?.status?.short, kickoff: g?.date,
        home: g?.teams?.home?.name, away: g?.teams?.away?.name,
        season: g?.league?.season, homeId: g?.teams?.home?.id, awayId: g?.teams?.away?.id };
}
// null = zapas postupuje ke kurzum, jinak duvod vyrazeni.
export function eligibilityReason(fx, nowMs, endMs) {
    if (!Number.isInteger(fx?.id) || fx.id <= 0 || !Number.isInteger(fx?.leagueId)) return 'neplatne ID';
    if (fx.status !== 'NS') return 'stav neni NS';
    if (typeof fx.kickoff !== 'string' || !ISO_TZ_RE.test(fx.kickoff)) return 'neplatny vykop';
    const t = Date.parse(fx.kickoff);
    if (!(t > nowMs && t <= endMs)) return 'mimo 24h okno';
    if (isExcludedCountry(fx.country)) return 'vyloucena zeme';
    if (isExcludedLeagueName(fx.leagueName)) return 'vyloucena soutez';
    if (isExcludedRound(fx.round)) return 'play-off / vyrazovaci kolo';
    if (!fx.home || !fx.away) return 'chybi tymy';
    return null;
}

// --- Kurzy ------------------------------------------------------------------
// Kurz v tisicinach (cele cislo) - median a pasmo se tak porovnavaji presne.
export function parseOddMilli(s) {
    const t = String(s ?? '').trim();
    if (!/^\d+(\.\d+)?$/.test(t)) return NaN;
    const v = Math.round(Number(t) * 1000);
    return v > 1000 ? v : NaN;
}
// Jeden kurz na bookmakera: prvni hodnota tipu v sazce s pozadovanym bet ID (jako PFO).
export function bookmakerOdds(response, betId, tip) {
    const odds = new Map();
    for (const item of response || []) {
        for (const bm of item?.bookmakers || []) {
            const bid = bm?.id;
            if (bid == null || odds.has(bid)) continue;
            for (const bet of bm?.bets || []) {
                if (bet?.id !== betId) continue;
                for (const v of bet?.values || []) {
                    if (String(v?.value ?? '').trim() !== tip) continue;
                    const odd = parseOddMilli(v?.odd);
                    if (Number.isFinite(odd)) { odds.set(bid, odd); break; }
                }
                if (odds.has(bid)) break;
            }
        }
    }
    return odds;
}
export function evaluateOdds(odds) {
    const vals = [...(odds?.values?.() ?? [])].sort((a, b) => a - b);
    const n = vals.length;
    if (n === 0) return { ok: false, bookmakers: 0, reason: 'bez kurzu' };
    const mid = Math.floor(n / 2);
    const median2 = n % 2 ? 2 * vals[mid] : vals[mid - 1] + vals[mid];   // 2x median v tisicinach
    const median = median2 / 2000;
    const cents = Math.floor((median2 + 10) / 20);                       // ROUND_HALF_UP na 0.01
    const base = { bookmakers: n, median2, median, odds: (cents / 100).toFixed(2) };
    if (n < ACCA.minBookmakers) return { ...base, ok: false, reason: 'mene nez ' + ACCA.minBookmakers + ' bookmakeri' };
    if (median2 < 2 * ACCA.minOddsMilli) return { ...base, ok: false, reason: 'median < 1.85' };
    if (median2 > 2 * ACCA.maxOddsMilli) return { ...base, ok: false, reason: 'median > 2.60' };
    return { ...base, ok: true, reason: 'vyhovuje' };
}

// --- Deduplikace (jen fotbal) ----------------------------------------------
// Hokej v zadnem jinem souboru neni a jeho ID se s fotbalovymi nesmi michat,
// proto se fotbalova pravidla na hokej nikdy neaplikuji.
export function createFootballGuard({ isExternalDuplicate = () => false, blockedPicks = new Set(), leagueFixtures = new Map(), cap = ACCA.leagueGlobalCap } = {}) {
    return c => {
        if (c.sport !== 'football') return null;
        if (isExternalDuplicate({ fixtureId: c.id, match: c.home + ' - ' + c.away, kickoff: c.kickoff })) return 'duplicita (fotbal.json/live2.json)';
        if (blockedPicks.has(c.id + '|' + SPORTS.football.tip)) return 'stejny zapas+tip uz je v jinem hlavnim souboru';
        const used = leagueFixtures.get(c.leagueId);
        if (used && !used.has(c.id) && used.size >= cap) return 'globalni limit ligy (' + cap + ')';
        return null;
    };
}

// --- Vyber ------------------------------------------------------------------
// scorer(lg, kandidati) - OVER SCORE, vola se pro kazdou soutez s 1+ vyhovujicimi zapasy.
export async function selectMixed({ ranking, fixtures, fetchOdds, nowMs, guard = () => null, scorer, log = () => {}, tally = newTally() }) {
    if (typeof scorer !== 'function') throw new Error('selectMixed: chybi scorer (OVER SCORE)');
    const endMs = nowMs + ACCA.windowMs;
    const stats = {};
    const count = r => { stats[r] = (stats[r] || 0) + 1; };
    const byLeague = new Map(), seen = new Set();
    for (const fx of fixtures) {
        const reason = eligibilityReason(fx, nowMs, endMs);
        if (reason) { count(reason); continue; }
        const id = sportKey(fx.sport, fx.id);
        if (seen.has(id)) continue;
        seen.add(id);
        const lk = sportKey(fx.sport, fx.leagueId);
        if (!byLeague.has(lk)) byLeague.set(lk, []);
        byLeague.get(lk).push(fx);
    }
    const picks = [], countries = new Map();
    for (const [i, lg] of ranking.entries()) {
        if (picks.length === ACCA.count) break;
        const cands = byLeague.get(sportKey(lg.sport, lg.leagueId));
        if (!cands) continue;
        const sp = SPORTS[lg.sport];
        log('#' + (i + 1) + ' ' + sp.label + ' ' + displayCountry(lg.country) + ' / ' + lg.league + ' (' + sp.tip + ' ' + overPct(lg).toFixed(2) + ' %, ' + lg.over + '/' + lg.played + '): ' + cands.length + ' zapas(u)');
        const ck = normCountry(cands[0].country);
        if ((countries.get(ck) || 0) >= ACCA.maxPerCountry) { count('limit zeme'); log('    preskoceno: limit ' + ACCA.maxPerCountry + ' zapasu ze zeme'); continue; }
        const qualifying = [];
        for (const c of [...cands].sort((a, b) => Date.parse(a.kickoff) - Date.parse(b.kickoff) || a.id - b.id)) {
            const blocked = guard(c);
            if (blocked) { count(blocked); log('    ' + c.home + ' - ' + c.away + ' | ' + blocked); continue; }
            const ev = evaluateOdds(bookmakerOdds(await fetchOdds(c), sp.bet, sp.tip));
            count(ev.reason);
            log('    ' + c.home + ' - ' + c.away + ' | ' + c.kickoff + ' | bookmakeru ' + ev.bookmakers + ' | median ' + (ev.median2 ? ev.median.toFixed(4) : '-') + ' | ' + ev.reason);
            if (ev.ok) qualifying.push({ c, ev });
        }
        const chosen = await chooseBest(qualifying, scorer, lg, { median: q => q.ev.median, kickoffMs: q => Date.parse(q.c.kickoff),
            id: q => q.c.id, label: q => q.c.home + ' - ' + q.c.away }, log, tally);
        if (!chosen) continue;
        const best = chosen.item;
        countries.set(ck, (countries.get(ck) || 0) + 1);
        picks.push({ ...best.c, rank: i + 1, ranking: lg, median: best.ev.median, odds: best.ev.odds, bookmakers: best.ev.bookmakers, tip: sp.tip, overScore: chosen.overScore });
    }
    return { ok: picks.length === ACCA.count, picks, stats, overScore: tally };
}

export function leagueLabel(p) {
    return SPORTS[p.sport].label + ' | ' + displayCountry(p.country) + ' \u2013 ' + String(p.leagueName ?? '').trim();
}
// Stejne klice a poradi jako puvodni hot.json; groupFn = balanceGroups z fetch-matches.mjs.
export function buildMixedOutput(picks, groupFn) {
    assertMixedPicks(picks);
    const items = picks.map(p => ({ fixtureId: p.id, league: leagueLabel(p), match: p.home + ' - ' + p.away, kickoff: p.kickoff, tip: p.tip, odds: p.odds, sport: p.sport }));
    const grouped = groupFn(items);
    assertMixedHot(grouped);
    return grouped.map(m => ({ fixtureId: m.fixtureId, league: m.league, match: m.match, kickoff: m.kickoff, tip: m.tip, odds: m.odds, group: m.group }));
}
export function assertMixedPicks(picks) {
    const errors = [];
    if (!Array.isArray(picks) || picks.length !== ACCA.count) errors.push('ocekavano ' + ACCA.count + ' zapasu');
    else {
        if (new Set(picks.map(p => sportKey(p.sport, p.id))).size !== picks.length) errors.push('duplicitni zapas (sport+ID)');
        if (new Set(picks.map(p => sportKey(p.sport, p.leagueId))).size !== picks.length) errors.push('vice zapasu z jedne souteze');
        const per = new Map();
        for (const p of picks) per.set(normCountry(p.country), (per.get(normCountry(p.country)) || 0) + 1);
        if ([...per.values()].some(n => n > ACCA.maxPerCountry)) errors.push('vic nez ' + ACCA.maxPerCountry + ' zapasy z jedne zeme');
    }
    if (errors.length) throw new Error('ACCA hot.json neprosel validaci - ' + errors.join('; '));
}
export function sportOfItem(m) {
    const label = String(m?.league ?? '').split(' | ')[0];
    return Object.values(SPORTS).find(s => s.label === label)?.key ?? null;
}
// Validace vystupu hot.json pro mobilni ACCA (smiseny fotbal + hokej).
export function assertMixedHot(output) {
    const errors = [];
    if (!Array.isArray(output) || output.length !== ACCA.count) errors.push('ocekavano ' + ACCA.count + ' zapasu, nalezeno ' + (Array.isArray(output) ? output.length : '?'));
    else {
        const sports = output.map(sportOfItem);
        if (sports.some(s => !s)) errors.push('league bez prefixu FOOTBALL | / HOCKEY |');
        if (output.some((m, i) => sports[i] && m.tip !== SPORTS[sports[i]].tip)) errors.push('tip neodpovida sportu');
        if (output.some(m => !Number.isInteger(m.fixtureId) || m.fixtureId <= 0)) errors.push('neplatne fixtureId');
        if (new Set(output.map((m, i) => sports[i] + ':' + m.fixtureId)).size !== output.length) errors.push('duplicitni zapas (sport+ID)');
        if (new Set(output.map(m => m.league)).size !== output.length) errors.push('vice zapasu z jedne souteze');
        if (output.some(m => typeof m.odds !== 'string' || !(parseFloat(m.odds) >= ACCA.minOddsMilli / 1000 && parseFloat(m.odds) <= ACCA.maxOddsMilli / 1000))) errors.push('kurz mimo 1.85-2.60');
        if (output.some(m => typeof m.kickoff !== 'string' || !ISO_TZ_RE.test(m.kickoff))) errors.push('neplatny kickoff');
        if (output.some(m => !m.match || !String(m.match).includes(' - '))) errors.push('neplatny match');
        for (let g = 1; g <= ACCA.count / 2; g++) { const n = output.filter(m => m.group === g).length; if (n !== 2) errors.push('skupina ' + g + ' ma ' + n + ' zapasu'); }
    }
    if (errors.length) throw new Error('ACCA hot.json neprosel validaci - ' + errors.join('; '));
}

// --- API (API-Sports) -------------------------------------------------------
export function createLimiter({ minIntervalMs = ACCA.minIntervalMs, sleepFn, nowFn = Date.now }) {
    let last = -Infinity;
    return async () => {
        const wait = last + minIntervalMs - nowFn();
        if (wait > 0) await sleepFn(wait);
        last = nowFn();
    };
}
export function createApi({ base, key, limiter, fetchImpl = fetch, sleepFn, label }) {
    const api = { label, count: 0, remaining: null, limit: null };
    api.get = async path => {
        let last = '?';
        for (let attempt = 1; attempt <= 3; attempt++) {
            await limiter();
            api.count++;
            let res;
            try { res = await fetchImpl(base + path, { headers: { 'x-apisports-key': key, Accept: 'application/json', 'User-Agent': 'kombik-bot/1.0 (+github-actions)' } }); }
            catch (e) { last = e.message; await sleepFn(2000 * attempt); continue; }
            const rem = res.headers?.get?.('x-ratelimit-requests-remaining'), lim = res.headers?.get?.('x-ratelimit-requests-limit');
            if (rem != null && /^-?\d+$/.test(rem)) api.remaining = Number(rem);
            if (lim != null && /^\d+$/.test(lim)) api.limit = Number(lim);
            if (res.status === 429 || res.status >= 500) { last = 'HTTP ' + res.status; await sleepFn(5000 * attempt); continue; }
            if (!res.ok) throw new Error(label + ' ' + path.split('?')[0] + ': HTTP ' + res.status);
            const data = await res.json();
            const e = data?.errors;
            const hasErr = Array.isArray(e) ? e.length > 0 : !!(e && typeof e === 'object' && Object.keys(e).length);
            if (hasErr) {
                const t = JSON.stringify(e);
                if (/ratelimit|too many/i.test(t)) { last = t; await sleepFn(5000 * attempt); continue; }
                throw new Error(label + ' ' + path.split('?')[0] + ': ' + t);
            }
            return data;
        }
        throw new Error(label + ' ' + path.split('?')[0] + ': ' + last + ' (po 3 pokusech)');
    };
    return api;
}
export function pragueDates(fromMs, toMs, timeZone = ACCA.timeZone) {
    const fmt = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' });
    const out = new Set();
    for (let t = fromMs; t < toMs; t += 6 * 3600e3) out.add(fmt.format(new Date(t)));
    out.add(fmt.format(new Date(toMs)));
    return [...out].sort();
}

// OVER SCORE nad API obou sportu. Historie souteze (league+season) a H2H dvojice se
// v ramci behu stahuji nejvyse jednou a jen pro souteze s 1+ vyhovujicimi zapasy.
// requests() = logicke pozadavky History (pojistka maxRequests), http() = HTTP pokusy vcetne opakovani.
export function createScorer({ fb, hk, nowMs, maxRequests = ACCA.overScoreMaxRequests }) {
    const http = { football: 0, hockey: 0 };
    const get = async (api, sport, path) => {
        const before = api.count;
        try { return (await api.get(path)).response; }
        finally { http[sport] += typeof api.count === 'number' ? api.count - before : 1; }
    };
    const histories = {
        football: new History(OVER_SPORTS.football,
            (l, s) => get(fb, 'football', '/fixtures?league=' + l + '&season=' + s),
            (l, h, a) => get(fb, 'football', '/fixtures/headtohead?h2h=' + h + '-' + a), nowMs, { maxRequests }),
        hockey: new History(OVER_SPORTS.hockey,
            (l, s) => get(hk, 'hockey', '/games?league=' + l + '&season=' + s),
            (l, h, a) => get(hk, 'hockey', '/games/h2h?h2h=' + h + '-' + a), nowMs, { maxRequests }),
    };
    const scorer = (lg, qualifying) => scoreLeague(histories[lg.sport], lg, qualifying.map(q => q.c));
    scorer.requests = () => ({ football: histories.football.requests, hockey: histories.hockey.requests });
    scorer.http = () => ({ ...http });
    return scorer;
}

// Kompletni beh: hokejove zapasy + kurzy (fotbalove zapasy dodava generator).
// Jakakoli chyba API vede na vyjimku - neuplny vyber se nikdy nepublikuje.
export async function generateMixedHot({ footballFixtures, nowMs, footballKey, hockeyKey, guard, groupFn, log = () => {}, fetchImpl = fetch,
    sleepFn = ms => new Promise(r => setTimeout(r, ms)), baseDir = '.' }) {
    if (!footballKey) throw new Error('chybi API_FOOTBALL_KEY1');
    if (!hockeyKey) throw new Error('chybi API_HOCKEY_KEY');
    const ranking = loadCombinedRanking(baseDir);
    const limiter = createLimiter({ sleepFn });
    const fb = createApi({ base: SPORTS.football.base, key: footballKey, limiter, fetchImpl, sleepFn, label: 'football' });
    const hk = createApi({ base: SPORTS.hockey.base, key: hockeyKey, limiter, fetchImpl, sleepFn, label: 'hockey' });
    const games = [];
    for (const d of pragueDates(nowMs, nowMs + ACCA.windowMs)) {
        const data = await hk.get('/games?date=' + d + '&timezone=' + encodeURIComponent(ACCA.timeZone));
        games.push(...(data.response || []));
    }
    log('Hokej: ' + games.length + ' zapasu (/games), fotbal: ' + footballFixtures.length + ' zapasu (/fixtures NS)');
    const fixtures = [...footballFixtures.map(fromFootballFixture), ...games.map(fromHockeyGame)];
    const fetchOdds = async c => c.sport === 'football'
        ? (await fb.get('/odds?fixture=' + c.id + '&bet=' + SPORTS.football.bet)).response
        : (await hk.get('/odds?game=' + c.id + '&bet=' + SPORTS.hockey.bet)).response;
    const scorer = createScorer({ fb, hk, nowMs });
    const tally = newTally();
    let res;
    try { res = await selectMixed({ ranking, fixtures, fetchOdds, nowMs, guard, scorer, log, tally }); }
    finally {
        const h = scorer.http();
        log(summary(tally, h.football + h.hockey) + ' (fotbal ' + h.football + ', hokej ' + h.hockey + ')');
    }
    const output = res.ok ? buildMixedOutput(res.picks, groupFn) : null;
    return { ...res, output, ranking, requests: { football: fb.count, hockey: hk.count }, remaining: { football: fb.remaining, hockey: hk.remaining },
        overScoreRequests: scorer.requests() };
}