// PFO (Profi Football Overs) - denni smiseny vyber TOP 6 do tips.json.
// Fotbal Over 2.5 (API-Football, bet 5, zakladni hraci doba 90 min) a hokej Over 5.5
// (API-Hockey, bet 52, REG60 - bez prodlouzeni a samostatnych najezdu).
// Pravidla jsou totozna s diagnostickymi 24h scany OVER SCORE +4 (30. a 31. 12. 2026):
//  - pevne okno (spusteni, spusteni + 24 h], jen zapasy NS, data dnu v Europe/Prague,
//  - souteze ze stavajicich zebricku (pfo/league_ranking.json, acca/hockey_league_ranking.json)
//    v jednom spolecnem poradi produkcni compareRank (acca-hot.mjs) a se stejnymi vyloucenimi,
//  - nezaokrouhleny median kurzu 1.70-2.60 vcetne pres min. 3 ruzne bookmakery,
//  - v kazde soutezi OVER SCORE vsech kurzove vyhovujicich kandidatu (over-score.mjs, chooseBest);
//    vybere se nejlepsi jen kdyz OVER SCORE >= golovost souteze + 4.0 b., jinak se soutez preskoci,
//  - vyhodnoti se cele okno; vitezove soutezi v poradi zebricku, prvnich 6 = tips.json,
//  - max. 1 zapas ze souteze, bez limitu zeme, bez pomeru sportu, bez deduplikace, bez fallbacku.
// Technicka chyba (API po vycerpani opakovani, neplatna nebo neuplna odpoved, limit 500 HTTP
// pokusu na sport, rezerva denni kvoty 1000) = novy vyber se nezapise; z tips.json se pouze
// odstrani jiz zahajene zapasy a skript skonci kodem 1.
// Pouziti: API_FOOTBALL_KEY1=... API_HOCKEY_KEY=... node pfo/generate-top6.mjs [--dry-run]
import { readFileSync, writeFileSync } from 'fs';
import { dirname, join, resolve } from 'path';
import { fileURLToPath } from 'url';
import { SPORTS, loadCombinedRanking, fromFootballFixture, fromHockeyGame, eligibilityReason, bookmakerOdds, evaluateOdds,
    createLimiter, createApi, createScorer, sportKey, displayCountry, pragueDates } from '../acca-hot.mjs';
import { chooseBest, leaguePct, requiredScore, passes, newTally, summary, metricsText, OVER_SCORE_MIN_MARGIN } from '../over-score.mjs';

export const PFO = Object.freeze({
    count: 6,
    minOddsMilli: 1700,       // 1.70 vcetne (nezaokrouhleny median)
    maxOddsMilli: 2600,       // 2.60 vcetne
    minBookmakers: 3,
    windowMs: 24 * 3600e3,
    timeZone: 'Europe/Prague',
    maxHttpPerSport: 500,     // vsechny skutecne HTTP pokusy sportu za beh (status, seznamy, kurzy, historie, opakovani)
    quotaReserve: 1000,       // pri zbyvajici denni kvote <= 1000 se dalsi pozadavek neodesle
});
export const SPORT_KEYS = Object.freeze(['football', 'hockey']);
export const TIPS = Object.freeze({ football: SPORTS.football.tip, hockey: SPORTS.hockey.tip });
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
export const TIPS_FILE = join(ROOT, 'tips.json');
const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;

export class TechnicalError extends Error {}

// --- Kurzy ------------------------------------------------------------------
// Pasmo PFO nad vystupem evaluateOdds (median2 = 2x median v tisicinach, porovnava se pred zaokrouhlenim).
export function oddsVerdict(ev) {
    if (!ev || !ev.bookmakers) return { ok: false, reason: 'bez kurzu' };
    if (ev.bookmakers < PFO.minBookmakers) return { ok: false, reason: 'mene nez ' + PFO.minBookmakers + ' bookmakeri' };
    if (!(ev.median2 >= 2 * PFO.minOddsMilli)) return { ok: false, reason: 'median < 1.70' };
    if (!(ev.median2 <= 2 * PFO.maxOddsMilli)) return { ok: false, reason: 'median > 2.60' };
    return { ok: true, reason: 'vyhovuje' };
}

// --- API: limit HTTP pokusu, rezerva denni kvoty, kontrola uplnosti odpovedi ----
const hasErrors = e => Array.isArray(e) ? e.length > 0 : !!(e && typeof e === 'object' && Object.keys(e).length);
export function assertComplete(data, what) {
    if (!data || typeof data !== 'object') throw new TechnicalError(what + ': neplatna odpoved API');
    if (hasErrors(data.errors)) throw new TechnicalError(what + ': ' + JSON.stringify(data.errors));
    if (!Array.isArray(data.response)) throw new TechnicalError(what + ': neplatna odpoved API (response neni pole)');
    if (data.results != null && Number(data.results) !== data.response.length)
        throw new TechnicalError(what + ': neuplna odpoved API (results ' + data.results + ', response ' + data.response.length + ')');
    if (data.paging && Number(data.paging.total) > 1)
        throw new TechnicalError(what + ': neuplna odpoved API (strankovani ' + data.paging.current + '/' + data.paging.total + ')');
    return data;
}

export function createBudget({ maxHttp = PFO.maxHttpPerSport, reserve = PFO.quotaReserve } = {}) {
    const b = { maxHttp, reserve, http: { football: 0, hockey: 0 }, remaining: { football: null, hockey: null },
        limit: { football: null, hockey: null }, stopped: { football: null, hockey: null } };
    b.check = sport => {
        if (!b.stopped[sport]) {
            if (b.http[sport] >= maxHttp) b.stopped[sport] = sport + ': dosazen limit ' + maxHttp + ' HTTP pozadavku na jeden beh';
            else if (b.remaining[sport] !== null && b.remaining[sport] <= reserve)
                b.stopped[sport] = sport + ': ochrana denni kvoty - zbyva ' + b.remaining[sport] + ' <= rezerva ' + reserve;
        }
        if (b.stopped[sport]) throw new TechnicalError(b.stopped[sport]);
    };
    // Kazdy skutecny HTTP pokus (vcetne opakovani v createApi) projde touto branou.
    b.fetchFor = (sport, fetchImpl) => async (url, opts) => {
        b.check(sport);
        b.http[sport]++;
        const res = await fetchImpl(url, opts);
        const rem = res?.headers?.get?.('x-ratelimit-requests-remaining');
        if (rem != null && /^-?\d+$/.test(String(rem))) b.remaining[sport] = Number(rem);
        else if (b.remaining[sport] !== null && !String(url).includes('/status')) b.remaining[sport]--;
        return res;
    };
    return b;
}

function guardApi(api, sport, budget) {
    const get = api.get;
    api.get = async path => {
        budget.check(sport);
        let data;
        try { data = await get(path); }
        catch (e) {
            if (budget.stopped[sport]) throw new TechnicalError(budget.stopped[sport]);
            throw e;
        }
        return path === '/status' ? data : assertComplete(data, sport + ' ' + path.split('?')[0]);
    };
    return api;
}

async function readQuota(api, sport, budget) {
    const q = (await api.get('/status'))?.response?.requests;
    if (!q || !Number.isFinite(q.current) || !Number.isFinite(q.limit_day))
        throw new TechnicalError(sport + ' /status: denni kvotu nelze overit');
    budget.limit[sport] = q.limit_day;
    budget.remaining[sport] = q.limit_day - q.current;
    return { current: q.current, limit_day: q.limit_day, remaining: budget.remaining[sport] };
}

// --- Vystup tips.json (format beze zmeny: pfo/generate_tips.py to_tip + dumps_tips) ---
export function pragueIso(ms, timeZone = PFO.timeZone) {
    const t = Math.floor(ms / 1000) * 1000;
    const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(t)).map(x => [x.type, x.value]));
    const off = Math.round((Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - t) / 60000);
    const a = Math.abs(off), pad = n => String(n).padStart(2, '0');
    return p.year + '-' + p.month + '-' + p.day + 'T' + p.hour + ':' + p.minute + ':' + p.second
        + (off < 0 ? '-' : '+') + pad(Math.floor(a / 60)) + ':' + pad(a % 60);
}
export function toTip(c, ev) {
    return { league: String(c.leagueName ?? ''), match: c.home + ' - ' + c.away, kickoff: pragueIso(Date.parse(c.kickoff)),
        tip: TIPS[c.sport], odds: ev.odds };
}
export const dumpsTips = tips => JSON.stringify(tips, null, 2);
export function readTips(path) {
    try {
        const data = JSON.parse(readFileSync(path, 'utf-8'));
        return Array.isArray(data) ? data : [];
    } catch { return []; }
}
export function pruneStarted(tips, nowMs) {
    return tips.filter(t => t && typeof t === 'object' && typeof t.kickoff === 'string' && ISO_TZ_RE.test(t.kickoff)
        && Date.parse(t.kickoff) > nowMs);
}
export const writeTips = (path, tips) => writeFileSync(path, dumpsTips(tips), 'utf-8');

export function assertTips(tips, nowMs, endMs) {
    const errors = [];
    if (!Array.isArray(tips) || tips.length > PFO.count) errors.push('pocet tipu ' + (tips?.length ?? '?'));
    for (const t of tips || []) {
        if (Object.keys(t).join(',') !== 'league,match,kickoff,tip,odds') errors.push('pole tipu ' + Object.keys(t).join(','));
        if (![t.league, t.match, t.kickoff, t.tip, t.odds].every(v => typeof v === 'string' && v.trim())) errors.push('prazdna hodnota ' + JSON.stringify(t));
        if (!Object.values(TIPS).includes(t.tip)) errors.push('neznamy tip ' + t.tip);
        if (!/^\d+\.\d{2}$/.test(String(t.odds)) || Number(t.odds) < 1.70 || Number(t.odds) > 2.60) errors.push('kurz ' + t.odds);
        const k = Date.parse(t.kickoff);
        if (!ISO_TZ_RE.test(String(t.kickoff)) || !(k > nowMs && k <= endMs)) errors.push('vykop ' + t.kickoff);
    }
    if (errors.length) throw new TechnicalError('tips.json neprosel kontrolou: ' + errors.join('; '));
}

// --- Vyber ------------------------------------------------------------------
const fmtTime = (ms, timeZone = PFO.timeZone) => new Intl.DateTimeFormat('cs-CZ', { timeZone, day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date(ms));
const sign = v => (v >= 0 ? '+' : '') + v.toFixed(4);

// Kompletni beh nad API. Jakakoli technicka chyba vede na vyjimku - neuplny vyber se nikdy nevrati.
export async function runTop6({ nowMs, footballKey, hockeyKey, fetchImpl = fetch, sleepFn = ms => new Promise(r => setTimeout(r, ms)),
    baseDir = ROOT, log = () => {}, budget = createBudget(), scorerFactory = createScorer }) {
    if (!Number.isFinite(nowMs)) throw new TechnicalError('neplatny cas spusteni');
    if (!footballKey) throw new TechnicalError('chybi promenna API_FOOTBALL_KEY1');
    if (!hockeyKey) throw new TechnicalError('chybi promenna API_HOCKEY_KEY');
    const endMs = nowMs + PFO.windowMs, TZ = PFO.timeZone;
    const ranking = loadCombinedRanking(baseDir);
    const rankMap = new Map(ranking.map((lg, i) => [sportKey(lg.sport, lg.leagueId), i]));
    const limiter = createLimiter({ sleepFn });
    const keys = { football: footballKey, hockey: hockeyKey }, apis = {};
    for (const s of SPORT_KEYS)
        apis[s] = guardApi(createApi({ base: SPORTS[s].base, key: keys[s], limiter, fetchImpl: budget.fetchFor(s, fetchImpl), sleepFn, label: s }), s, budget);
    const tally = { football: newTally(), hockey: newTally() };
    const scorer = scorerFactory({ fb: apis.football, hk: apis.hockey, nowMs, maxRequests: PFO.maxHttpPerSport });
    const result = { window: { startMs: nowMs, endMs }, rankingSize: ranking.length, quota: {}, dates: [], counts: {}, excluded: {},
        leagues: [], winners: [], top: [], tips: [], tally, budget };
    try {
        for (const s of SPORT_KEYS) result.quota[s] = await readQuota(apis[s], s, budget);
        log('Denni kvota pred vyberem: fotbal ' + result.quota.football.remaining + '/' + result.quota.football.limit_day
            + ', hokej ' + result.quota.hockey.remaining + '/' + result.quota.hockey.limit_day + ' (rezerva ' + budget.reserve + ')');
        const fixtures = [];
        result.dates = pragueDates(nowMs, endMs);
        for (const d of result.dates) {
            fixtures.push(...(await apis.football.get('/fixtures?date=' + d + '&timezone=' + encodeURIComponent(TZ) + '&status=NS')).response.map(fromFootballFixture));
            fixtures.push(...(await apis.hockey.get('/games?date=' + d + '&timezone=' + encodeURIComponent(TZ))).response.map(fromHockeyGame));
        }
        const count = { football: { listed: 0, eligible: 0, inRanking: 0 }, hockey: { listed: 0, eligible: 0, inRanking: 0 } };
        const excluded = { football: {}, hockey: {} };
        const byLeague = new Map(), seen = new Set();
        for (const fx of fixtures) {
            const id = sportKey(fx.sport, fx.id);
            if (seen.has(id)) continue;
            seen.add(id);
            count[fx.sport].listed++;
            const reason = eligibilityReason(fx, nowMs, endMs);
            if (reason) { excluded[fx.sport][reason] = (excluded[fx.sport][reason] || 0) + 1; continue; }
            count[fx.sport].eligible++;
            const lk = sportKey(fx.sport, fx.leagueId);
            if (!rankMap.has(lk)) { excluded[fx.sport]['soutez mimo zebricek'] = (excluded[fx.sport]['soutez mimo zebricek'] || 0) + 1; continue; }
            count[fx.sport].inRanking++;
            if (!byLeague.has(lk)) byLeague.set(lk, []);
            byLeague.get(lk).push(fx);
        }
        result.counts = count;
        result.excluded = excluded;
        log('Zapasy (dny ' + result.dates.join(', ') + '): ' + JSON.stringify(count) + ' | vyrazeno: ' + JSON.stringify(excluded));

        const pick = { median: q => q.ev.median, kickoffMs: q => Date.parse(q.c.kickoff), id: q => q.c.id, label: q => q.c.home + ' - ' + q.c.away };
        for (const [i, lg] of ranking.entries()) {
            const cands = byLeague.get(sportKey(lg.sport, lg.leagueId));
            if (!cands) continue;
            const s = lg.sport, sp = SPORTS[s];
            const L = { sport: s, rank: i + 1, leagueId: lg.leagueId, country: displayCountry(lg.country), league: lg.league, over: lg.over,
                played: lg.played, pct: leaguePct(lg), required: requiredScore(lg), rows: [], status: null, picked: null };
            result.leagues.push(L);
            log('#' + L.rank + ' ' + sp.label + ' ' + L.country + ' / ' + lg.league + ' (' + L.pct.toFixed(4) + ' %, ' + lg.over + '/' + lg.played + '): '
                + cands.length + ' zapas(u)');
            const qualifying = [];
            for (const c of [...cands].sort((a, b) => Date.parse(a.kickoff) - Date.parse(b.kickoff) || a.id - b.id)) {
                const path = s === 'football' ? '/odds?fixture=' + c.id + '&bet=' + sp.bet : '/odds?game=' + c.id + '&bet=' + sp.bet;
                const ev = evaluateOdds(bookmakerOdds((await apis[s].get(path)).response, sp.bet, sp.tip));
                const v = oddsVerdict(ev);
                const row = { id: c.id, match: c.home + ' - ' + c.away, kickoff: c.kickoff, bookmakers: ev.bookmakers, median: ev.median2 ? ev.median : null,
                    median2: ev.median2 ?? null, odds: ev.odds ?? null, oddsOk: v.ok, oddsReason: v.reason, score: null, status: null };
                L.rows.push(row);
                log('    ' + row.match + ' | ' + c.kickoff + ' | bookmakeru ' + ev.bookmakers + ' | median ' + (row.median ?? '-') + ' | ' + v.reason);
                if (v.ok) qualifying.push({ c, ev, row });
            }
            if (!qualifying.length) { L.status = 'NO_QUALIFYING'; continue; }
            let scores = null;
            const chosen = await chooseBest(qualifying, async (lg2, q) => (scores = await scorer(lg2, q)), lg, pick, log, tally[s]);
            qualifying.forEach((q, j) => { q.row.score = scores[j]; q.row.status = passes(scores[j].score, L.required) ? 'NOT_SELECTED' : 'SKIP'; });
            if (chosen) {
                L.status = 'PICKED';
                L.picked = chosen.item.row.id;
                chosen.item.row.status = 'SELECTED';
                result.winners.push({ league: L, row: chosen.item.row, c: chosen.item.c, ev: chosen.item.ev });
            } else L.status = 'SKIPPED';
        }
        result.top = result.winners.slice(0, PFO.count);
        result.tips = result.top.map(w => toTip(w.c, w.ev));
        assertTips(result.tips, nowMs, endMs);
        return result;
    } finally {
        for (const s of SPORT_KEYS) log(SPORTS[s].label + ' ' + summary(tally[s], budget.http[s]));
    }
}

// --- CLI --------------------------------------------------------------------
function logUsage(budget, log) {
    for (const s of SPORT_KEYS)
        log('API ' + s + ': HTTP pokusu v tomto behu ' + budget.http[s] + '/' + budget.maxHttp
            + (budget.remaining[s] !== null ? ' | zbyva ' + budget.remaining[s] + (budget.limit[s] ? '/' + budget.limit[s] : '') + ' za den' : ''));
}

export async function main({ argv = process.argv.slice(2), env = process.env, nowMs = Date.now(), fetchImpl = fetch, sleepFn,
    tipsFile = TIPS_FILE, baseDir = ROOT, log = console.log, budget = createBudget(), scorerFactory } = {}) {
    const unknown = argv.filter(a => a !== '--dry-run');
    if (unknown.length) { log('Neznamy argument: ' + unknown.join(' ') + ' (pouziti: node pfo/generate-top6.mjs [--dry-run])'); return 2; }
    const dryRun = argv.includes('--dry-run') || env.DRY_RUN === '1';
    const endMs = nowMs + PFO.windowMs;
    log('PFO TOP 6 | okno ' + fmtTime(nowMs) + ' - ' + fmtTime(endMs) + ' (' + PFO.timeZone + ') | UTC ' + new Date(nowMs).toISOString() + ' - '
        + new Date(endMs).toISOString() + ' | fotbal Over 2.5 (bet 5), hokej Over 5.5 REG60 (bet 52) | median 1.70-2.60, min. '
        + PFO.minBookmakers + ' bookmakeri | OVER SCORE >= golovost + ' + OVER_SCORE_MIN_MARGIN.toFixed(1) + ' b.' + (dryRun ? ' | DRY-RUN' : ''));
    let res;
    try {
        res = await runTop6({ nowMs, footballKey: String(env.API_FOOTBALL_KEY1 ?? '').trim(), hockeyKey: String(env.API_HOCKEY_KEY ?? '').trim(),
            fetchImpl, ...(sleepFn ? { sleepFn } : {}), baseDir, log, budget, ...(scorerFactory ? { scorerFactory } : {}) });
    } catch (e) {
        log('\nTECHNICKA CHYBA: ' + (e?.message ?? String(e)));
        const old = readTips(tipsFile), kept = pruneStarted(old, nowMs);
        log('Novy vyber se nezapisuje. tips.json: ' + old.length + ' tipu -> po odstraneni zahajenych ' + kept.length + '.');
        if (!dryRun && kept.length !== old.length) writeTips(tipsFile, kept);
        logUsage(budget, log);
        return 1;
    }
    const st = res.leagues.reduce((a, l) => (a[l.status] = (a[l.status] || 0) + 1, a), {});
    log('\nHodnocenych soutezi ' + res.leagues.length + ' ' + JSON.stringify(st) + ' | vitezu soutezi ' + res.winners.length
        + ' | vybrano ' + res.tips.length + '/' + PFO.count);
    res.top.forEach((w, i) => {
        const r = w.row, L = w.league, m = r.score;
        log('  ' + (i + 1) + '. ' + SPORTS[L.sport].label + ' | #' + L.rank + ' ' + L.country + ' / ' + L.league + ' (' + L.pct.toFixed(4) + ' %, min. '
            + L.required.toFixed(4) + ') | ' + r.match + ' | ' + res.tips[i].kickoff + ' | median ' + r.median + ' -> ' + r.odds + ' | bookmakeru '
            + r.bookmakers + ' | ' + metricsText(m) + ' | OVER SCORE ' + m.score.toFixed(4) + ' (' + sign(m.score - L.pct) + ' b.)');
    });
    if (res.winners.length > PFO.count)
        log('  Mimo TOP ' + PFO.count + ': ' + res.winners.slice(PFO.count).map(w => w.league.country + ' / ' + w.league.league + ': ' + w.row.match).join('; '));
    if (res.tips.length === PFO.count) log('  Kombinovany kurz (mediany): ' + res.top.reduce((p, w) => p * w.row.median, 1).toFixed(4));
    logUsage(budget, log);
    if (dryRun) log('\nDRY-RUN - tips.json se nezapisuje. Obsah by byl:\n' + dumpsTips(res.tips));
    else { writeTips(tipsFile, res.tips); log('\ntips.json zapsan (' + res.tips.length + ' tipu).'); }
    return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    main().then(code => { process.exitCode = code; },
        e => { console.error('NEOCEKAVANA CHYBA: ' + (e?.message ?? String(e))); process.exitCode = 1; });
}