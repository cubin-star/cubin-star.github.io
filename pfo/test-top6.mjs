// Testy PFO TOP 6 (pfo/generate-top6.mjs). Offline - API-Sports se nevola. Spusteni: node pfo/test-top6.mjs
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { PFO, TIPS, oddsVerdict, assertComplete, createBudget, pragueIso, toTip, dumpsTips, readTips, pruneStarted, assertTips,
    runTop6, main, TechnicalError } from './generate-top6.mjs';
import { SPORTS, bookmakerOdds, evaluateOdds } from '../acca-hot.mjs';
import { OVER_SPORTS, compute, scoreKey, requiredScore, leaguePct, OVER_SCORE_MIN_MARGIN } from '../over-score.mjs';

let pass = 0, fail = 0;
const ok = (c, n) => { if (c) pass++; else { fail++; console.error('FAIL: ' + n); } };
const throws = (fn, n, re) => { try { fn(); fail++; console.error('FAIL (nevyhodilo): ' + n); } catch (e) { if (re && !re.test(e.message)) { fail++; console.error('FAIL (jina chyba): ' + n + ' -> ' + e.message); } else pass++; } };

const NOW = Date.parse('2027-01-10T06:30:00Z');
const NOW_TS = Math.floor(NOW / 1000);
const at = h => new Date(NOW + h * 3600e3).toISOString();
const noop = async () => {};
const TMP = mkdtempSync(join(tmpdir(), 'pfo-top6-test-'));
let dirN = 0;
const GOOD = [2.00, 2.00, 2.00];
const KEYS = { API_FOOTBALL_KEY1: 'FB-SECRET-KEY-123', API_HOCKEY_KEY: 'HK-SECRET-KEY-456' };

// --- mock zebricku a API ------------------------------------------------------
const L = (sport, id, over = 50, played = 100, o = {}) => ({ sport, id, over, played, ...o });
const M = (sport, id, leagueId, o = {}) => ({ sport, id, leagueId, ...o });
function rankingDir(leagues) {
    const dir = join(TMP, 'r' + (++dirN));
    mkdirSync(join(dir, 'pfo'), { recursive: true });
    mkdirSync(join(dir, 'acca'), { recursive: true });
    const doc = s => ({ leagues: leagues.filter(l => l.sport === s).map(l => ({ league_id: l.id, country: l.country ?? 'Country' + l.id,
        league: l.league ?? 'League ' + l.id, played: l.played, over: l.over })) });
    writeFileSync(join(dir, 'pfo', 'league_ranking.json'), JSON.stringify(doc('football')));
    writeFileSync(join(dir, 'acca', 'hockey_league_ranking.json'), JSON.stringify(doc('hockey')));
    return dir;
}
const oddsResp = (sport, odds) => [{ bookmakers: odds.map((o, i) => ({ id: i + 1, bets: [{ id: SPORTS[sport].bet,
    values: [{ value: 'Under ' + SPORTS[sport].tip.split(' ')[1], odd: '1.50' }, { value: SPORTS[sport].tip, odd: String(o) }] }] })) }];
const envelope = response => ({ get: '', parameters: {}, errors: [], results: response.length, paging: { current: 1, total: 1 }, response });
const team = (m, side) => ({ id: m[side + 'Id'] ?? m.id * 10 + (side === 'home' ? 1 : 2), name: m[side] ?? (side === 'home' ? 'Home ' : 'Away ') + m.id });
function listFor(world, sport) {
    return world.matches.filter(m => m.sport === sport && !m.unlisted).map(m => sport === 'football'
        ? { fixture: { id: m.id, date: m.date ?? at(m.h ?? 3), status: { short: m.status ?? 'NS' } },
            league: { id: m.leagueId, name: m.leagueName ?? 'League ' + m.leagueId, country: m.country ?? 'Country' + m.leagueId, season: 2026,
                round: m.round ?? 'Regular Season - 10' }, teams: { home: team(m, 'home'), away: team(m, 'away') } }
        : { id: m.id, date: m.date ?? at(m.h ?? 3), status: { short: m.status ?? 'NS' }, league: { id: m.leagueId, name: m.leagueName ?? 'League ' + m.leagueId,
            season: 2026 }, country: { name: m.country ?? 'Country' + m.leagueId }, stage: m.round ?? 'Regular Season', week: null,
            teams: { home: team(m, 'home'), away: team(m, 'away') } });
}
const reply = (status, data, headers = {}) => ({ ok: status >= 200 && status < 300, status, headers: { get: k => headers?.[k] ?? null }, json: async () => data });
function mockFetch(world) {
    const calls = [], keys = [];
    const f = async (url, opts) => {
        const sport = url.startsWith(SPORTS.football.base) ? 'football' : url.startsWith(SPORTS.hockey.base) ? 'hockey' : null;
        if (!sport) throw new Error('neznamy host ' + url);
        const path = url.slice(SPORTS[sport].base.length);
        calls.push(sport + ' ' + path);
        keys.push(sport + '=' + opts?.headers?.['x-apisports-key']);
        const h = world.hook?.(sport, path, calls.filter(c => c === sport + ' ' + path).length);
        if (h instanceof Error) throw h;
        if (h) return reply(h.status ?? 200, h.data, h.headers);
        let data;
        if (path === '/status') data = { errors: [], response: { requests: { current: world.used?.[sport] ?? 100, limit_day: 7500 } } };
        else if (path.startsWith('/fixtures?date=') || path.startsWith('/games?date=')) data = envelope(world.empty?.[sport] ? [] : listFor(world, sport));
        else if (path.startsWith('/odds?')) {
            const id = Number(/(?:fixture|game)=(\d+)/.exec(path)[1]);
            const m = world.matches.find(x => x.sport === sport && x.id === id);
            data = envelope(oddsResp(sport, m?.odds ?? GOOD));
        } else data = envelope(world.history?.(sport, path) ?? []);
        return reply(200, data, world.headers?.[sport]);
    };
    f.calls = calls;
    f.keys = keys;
    return f;
}
// OVER SCORE: m.score (cislo nebo funkce souteze), jinak hranice souteze + 1 b.
const baseScore = lg => compute(OVER_SPORTS[lg.sport].overGoals, lg.over / lg.played, null, null, null, [], [], 0);
const fakeScorer = world => () => async (lg, qs) => qs.map(q => {
    const m = world.matches.find(x => x.sport === q.c.sport && x.id === q.c.id);
    const s = m?.score === undefined ? requiredScore(lg) + 1 : typeof m.score === 'function' ? m.score(lg) : m.score;
    return { ...baseScore(lg), score: s, key: scoreKey(s) };
});
async function run(world, opts = {}) {
    const fetchImpl = mockFetch(world), logs = [], budget = createBudget(opts.budget);
    let res = null, err = null;
    try {
        res = await runTop6({ nowMs: NOW, footballKey: KEYS.API_FOOTBALL_KEY1, hockeyKey: KEYS.API_HOCKEY_KEY, fetchImpl, sleepFn: noop,
            baseDir: rankingDir(world.leagues), log: s => logs.push(s), budget, scorerFactory: world.realScorer ? undefined : fakeScorer(world) });
    } catch (e) { err = e; }
    return { res, err, calls: fetchImpl.calls, keys: fetchImpl.keys, logs, budget };
}
const picks = r => r.res.top.map(w => w.league.sport + ':' + w.row.id);
const W = (leagues, matches, extra = {}) => ({ leagues, matches, ...extra });

// --- parametry --------------------------------------------------------------
ok(PFO.count === 6 && PFO.minOddsMilli === 1700 && PFO.maxOddsMilli === 2600 && PFO.minBookmakers === 3, 'parametry: 6 zapasu, 1.70-2.60, min. 3 bookmakeri');
ok(PFO.windowMs === 24 * 3600e3 && PFO.timeZone === 'Europe/Prague', 'okno 24 h, Europe/Prague');
ok(PFO.maxHttpPerSport === 500 && PFO.quotaReserve === 1000, 'limit 500 HTTP pokusu na sport, rezerva kvoty 1000');
ok(TIPS.football === 'Over 2.5' && TIPS.hockey === 'Over 5.5' && SPORTS.football.bet === 5 && SPORTS.hockey.bet === 52, 'trhy: fotbal bet 5 Over 2.5, hokej bet 52 Over 5.5');
ok(OVER_SCORE_MIN_MARGIN === 4.0, 'OVER SCORE hranice golovost + 4.0 b.');
// --- kurzove pasmo (nezaokrouhleny median) -----------------------------------
const ev = (odds, sport = 'football') => evaluateOdds(bookmakerOdds(oddsResp(sport, odds), SPORTS[sport].bet, SPORTS[sport].tip));
const okOdds = (odds, sport) => oddsVerdict(ev(odds, sport)).ok;
ok(okOdds([1.70, 1.70, 1.70]), 'kurz presne 1.70 vyhovuje');
ok(okOdds([2.60, 2.60, 2.60]), 'kurz presne 2.60 vyhovuje');
ok(!okOdds([1.69, 1.69, 1.69]) && !okOdds([1.699, 1.699, 1.699]), 'kurz tesne pod 1.70 nevyhovuje');
ok(!okOdds([2.61, 2.61, 2.61]) && !okOdds([2.601, 2.601, 2.601]), 'kurz tesne nad 2.60 nevyhovuje');
ok(!okOdds([1.695, 1.699, 1.70, 1.70]) && ev([1.695, 1.699, 1.70, 1.70]).odds === '1.70', 'median 1.6995 (zaokrouhlene 1.70) nevyhovuje - rozhoduje nezaokrouhleny');
ok(!okOdds([2.60, 2.60, 2.605, 2.61]) && ev([2.60, 2.60, 2.605, 2.61]).odds === '2.60', 'median 2.6025 (zaokrouhlene 2.60) nevyhovuje');
ok(okOdds([1.69, 1.70, 1.70, 1.71]) && okOdds([1.50, 1.70, 3.00]), 'median sudeho i licheho poctu');
ok(!okOdds([2.0, 2.0]) && oddsVerdict(ev([2.0, 2.0])).reason === 'mene nez 3 bookmakeri', 'mene nez 3 bookmakeri nevyhovuje');
ok(okOdds([2.0, 2.0, 2.0]) && okOdds([2.0, 2.0, 2.0], 'hockey'), 'presne 3 bookmakeri vyhovuji (fotbal i hokej)');
ok(!oddsVerdict(ev([])).ok && oddsVerdict(ev([])).reason === 'bez kurzu' && !oddsVerdict(null).ok, 'bez kurzu nevyhovuje');
{
    const dup = [{ bookmakers: [1, 1, 1].map(id => ({ id, bets: [{ id: 5, values: [{ value: 'Over 2.5', odd: '2.00' }] }] })) }];
    ok(oddsVerdict(evaluateOdds(bookmakerOdds(dup, 5, 'Over 2.5'))).reason === 'mene nez 3 bookmakeri', 'stejny bookmaker 3x = 1 ruzny bookmaker');
    ok(evaluateOdds(bookmakerOdds(oddsResp('football', GOOD), 52, 'Over 5.5')).bookmakers === 0, 'hokej nebere fotbalovy bet 5 / Over 2.5');
}
{
    const r = await run(W([L('football', 1, 60), L('football', 2, 59), L('football', 3, 58), L('football', 4, 57), L('hockey', 5, 56)],
        [M('football', 11, 1, { odds: [1.70, 1.70, 1.70] }), M('football', 21, 2, { odds: [2.60, 2.60, 2.60] }), M('football', 31, 3, { odds: [1.69, 1.69, 1.69] }),
            M('football', 41, 4, { odds: [2.61, 2.61, 2.61] }), M('hockey', 51, 5, { odds: [2.0, 2.0] })]));
    ok(!r.err && JSON.stringify(picks(r)) === '["football:11","football:21"]', 'beh: 1.70 a 2.60 vybrany, 1.69 / 2.61 / 2 bookmakeri ne');
    ok(r.res.tips[0].odds === '1.70' && r.res.tips[1].odds === '2.60', 'beh: kurz 1.70 a 2.60 v tips.json');
    ok(r.res.leagues.filter(l => l.status === 'NO_QUALIFYING').length === 3, 'beh: souteze bez kurzove vyhovujiciho kandidata = NO_QUALIFYING');
}

// --- OVER SCORE +4 -----------------------------------------------------------
{
    const r = await run(W([L('football', 1, 53, 97), L('football', 2, 61, 113), L('hockey', 3, 47, 89)],
        [M('football', 11, 1, { score: lg => 100 * lg.over / lg.played + 4.0 }), M('football', 21, 2, { score: lg => requiredScore(lg) - 1e-6 }),
            M('hockey', 31, 3, { score: lg => requiredScore(lg) - 0.5 }), M('hockey', 32, 3, { score: lg => requiredScore(lg) - 1, h: 4 })]));
    const [l1, l2, l3] = r.res.leagues;
    ok(l1.required === 100 * 53 / 97 + 4.0 && l1.pct === leaguePct({ over: 53, played: 97 }), 'hranice = 100 * over / played + 4.0 (nezaokrouhleno)');
    ok(l1.status === 'PICKED' && l1.rows[0].status === 'SELECTED', 'OVER SCORE presne na hranici +4 = vybran');
    ok(l2.status === 'SKIPPED' && l2.rows[0].status === 'SKIP', 'OVER SCORE o 1e-6 pod hranici = soutez preskocena');
    ok(l3.status === 'SKIPPED' && l3.rows.every(x => x.status === 'SKIP'), 'nejlepsi kandidat pod hranici = cela soutez preskocena');
    ok(JSON.stringify(picks(r)) === '["football:11"]', 'vybran pouze zapas splnujici hranici');
}

// --- vyber v soutezi a tie-break ------------------------------------------------
{
    const R = lg => requiredScore(lg) + 1;
    const r = await run(W([L('football', 1, 70), L('football', 2, 69), L('hockey', 3, 68), L('football', 4, 67), L('football', 5, 66), L('hockey', 6, 65)],
        [M('football', 11, 1),
            M('football', 21, 2, { score: R }), M('football', 22, 2, { score: lg => R(lg) + 1, h: 5 }), M('football', 23, 2, { score: lg => R(lg) + 0.5, h: 4 }),
            M('hockey', 31, 3, { score: R, odds: [1.90, 1.90, 1.90] }), M('hockey', 32, 3, { score: R, odds: [2.00, 2.00, 2.00] }),
            M('football', 41, 4, { score: R, h: 5 }), M('football', 42, 4, { score: R, h: 3 }),
            M('football', 51, 5, { score: R, h: 3 }), M('football', 52, 5, { score: R, h: 3 }),
            M('hockey', 61, 6, { score: lg => R(lg) + 1e-7, odds: [1.80, 1.80, 1.80] }), M('hockey', 62, 6, { score: R, odds: [1.90, 1.90, 1.90] })]));
    ok(!r.err && r.res.top.length === 6, 'tie-break beh bez chyby');
    ok(picks(r)[0] === 'football:11', 'jediny kandidat v soutezi je hodnocen a vybran');
    ok(picks(r)[1] === 'football:22', 'vice kandidatu: nejvyssi OVER SCORE');
    ok(picks(r)[2] === 'hockey:32', 'shoda OVER SCORE: vyssi nezaokrouhleny median');
    ok(picks(r)[3] === 'football:42', 'shoda OVER SCORE i medianu: drivejsi vykop');
    ok(picks(r)[4] === 'football:51', 'shoda vseho: nizsi ID zapasu');
    ok(picks(r)[5] === 'hockey:62', 'shoda klice OVER SCORE (6 des. mist): rozhoduje median, ne nezaokrouhleny rozdil 1e-7');
    ok(r.res.leagues[1].rows.filter(x => x.status === 'NOT_SELECTED').length === 2, 'ostatni vyhovujici kandidati souteze = NOT_SELECTED (LEAGUE_LIMIT)');
}

// --- spolecne razeni obou sportu (compareRank) -----------------------------------
{
    const r = await run(W([L('football', 1, 60, 100), L('hockey', 2, 70, 100), L('football', 3, 65, 100), L('hockey', 4, 50, 100), L('football', 5, 50, 100),
        L('hockey', 6, 100, 200), L('football', 7, 40, 100)],
        [M('football', 11, 1), M('hockey', 21, 2), M('football', 31, 3), M('hockey', 41, 4), M('football', 51, 5), M('hockey', 61, 6), M('football', 71, 7)]));
    ok(JSON.stringify(picks(r)) === '["hockey:21","football:31","football:11","hockey:61","football:51","hockey:41"]',
        'poradi: golovost sestupne, pri shode vice odehranych, pak fotbal pred hokejem (compareRank)');
    ok(r.res.winners.length === 7 && r.res.winners[6].row.id === 71, '7. vitez souteze je mimo TOP 6 (OUTSIDE_TOP_6)');
    ok(JSON.stringify(r.res.tips.map(t => t.tip)) === '["Over 5.5","Over 2.5","Over 2.5","Over 5.5","Over 2.5","Over 5.5"]', 'smiseny vyber: tip podle sportu');
}
{
    // vysoke OVER SCORE ani velky rozdil vs golovost poradi nemeni - rozhoduje golovost souteze (compareRank)
    const r = await run(W([L('football', 1, 70), L('hockey', 2, 60), L('football', 3, 50)],
        [M('football', 11, 1, { score: lg => requiredScore(lg) + 0.01 }), M('hockey', 21, 2, { score: lg => requiredScore(lg) + 5 }), M('football', 31, 3, { score: 99 })]));
    ok(JSON.stringify(picks(r)) === '["football:11","hockey:21","football:31"]', 'finalni poradi podle golovosti souteze, ne podle OVER SCORE ani rozdilu vs golovost');
}
{
    const r = await run(W([L('football', 7, 60), L('hockey', 7, 55)], [M('football', 11, 7), M('hockey', 12, 7)]));
    ok(JSON.stringify(picks(r)) === '["football:11","hockey:12"]', 'stejne numericke ID souteze ve fotbale a hokeji = dve ruzne souteze');
}

// --- max. 1 zapas ze souteze, bez limitu zeme, bez pomeru sportu ------------------
{
    const lg = [1, 2, 3, 4].map(i => L('football', i, 70 - i, 100, { country: 'England' }));
    const ms = [1, 2, 3, 4].flatMap(i => [M('football', i * 10 + 1, i, { country: 'England' }), M('football', i * 10 + 2, i, { country: 'England', h: 4 }),
        M('football', i * 10 + 3, i, { country: 'England', h: 5 })]);
    const r = await run(W(lg, ms));
    ok(r.res.tips.length === 4 && new Set(r.res.top.map(w => w.league.leagueId)).size === 4, 'max. 1 zapas z kazde souteze');
    ok(r.res.top.every(w => w.league.country === 'England'), 'vice nez 2 zapasy z jedne zeme jsou povoleny');
}
{
    const lg = [1, 2, 3, 4, 5, 6, 7, 8].map(i => L('football', i, 80 - i));
    const r = await run(W(lg, lg.map(l => M('football', l.id * 10, l.id))));
    ok(r.res.tips.length === 6 && r.res.tips.every(t => t.tip === 'Over 2.5'), 'sest fotbalovych zapasu');
    ok(r.res.winners.length === 8 && r.calls.filter(c => c.includes('/odds?')).length === 8, 'cele okno vyhodnoceno i po nalezeni 6 vitezu');
    ok(JSON.stringify(picks(r)) === JSON.stringify([10, 20, 30, 40, 50, 60].map(i => 'football:' + i)), 'prvnich 6 vitezu v poradi zebricku');
}
{
    const lg = [1, 2, 3, 4, 5, 6, 7].map(i => L('hockey', i, 80 - i));
    const r = await run(W(lg, lg.map(l => M('hockey', l.id * 10, l.id))));
    ok(r.res.tips.length === 6 && r.res.tips.every(t => t.tip === 'Over 5.5'), 'sest hokejovych zapasu');
}
{
    const r = await run(W([L('football', 1), L('hockey', 2, 49), L('football', 3, 48)], [M('football', 11, 1), M('hockey', 21, 2), M('football', 31, 3)]));
    ok(!r.err && r.res.tips.length === 3, 'mene nez 6 vyhovujicich = publikuji se jen vyhovujici (bez doplnovani)');
}
{
    const r = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1, { score: 0 }), M('hockey', 21, 2, { odds: [3.0, 3.0, 3.0] })]));
    ok(!r.err && Array.isArray(r.res.tips) && r.res.tips.length === 0, 'zadny vyhovujici zapas = prazdne pole');
}
// --- korektni prazdne odpovedi API -------------------------------------------------
{
    const lg = [1, 2, 3, 4, 5, 6].map(i => L('hockey', i, 80 - i));
    const r = await run(W([L('football', 99), ...lg], [M('football', 991, 99), ...lg.map(l => M('hockey', l.id * 10, l.id))], { empty: { football: true } }));
    ok(!r.err && r.res.tips.length === 6 && r.res.tips.every(t => t.tip === 'Over 5.5'), 'prazdny seznam fotbalu je platny - 6 hokejovych zapasu');
    const r2 = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)], { empty: { football: true, hockey: true } }));
    ok(!r2.err && r2.res.tips.length === 0, 'oba seznamy prazdne a platne = prazdny vyber bez chyby');
    const r3 = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)], { empty: { hockey: true } }));
    ok(!r3.err && JSON.stringify(picks(r3)) === '["football:11"]', 'prazdny seznam hokeje je platny');
}

// --- neplatne / neuplne odpovedi = technicka chyba -----------------------------------
{
    const base = () => W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]);
    const bad = async (hook, n, re) => { const r = await run({ ...base(), hook }); ok(r.err instanceof Error && (!re || re.test(r.err.message)) && r.res === null, n + (r.err ? ' -> ' + r.err.message : ' (bez chyby)')); return r; };
    await bad((s, p) => s === 'football' && p.startsWith('/fixtures?date=') ? { data: { errors: [], results: 0 } } : null, 'seznam bez pole response', /response neni pole/);
    await bad((s, p) => s === 'hockey' && p.startsWith('/games?date=') ? { data: { errors: [], results: 3, response: [] } } : null, 'results neodpovida poctu', /neuplna odpoved/);
    await bad((s, p) => s === 'football' && p.startsWith('/fixtures?date=') ? { data: { errors: [], results: 0, paging: { current: 1, total: 2 }, response: [] } } : null, 'strankovana odpoved', /strankovani/);
    await bad((s, p) => p.startsWith('/odds?') ? { data: { errors: [], response: {} } } : null, 'kurzy bez pole response', /response neni pole/);
    await bad((s, p) => s === 'hockey' && p.startsWith('/odds?') ? { data: { errors: { token: 'Error/Missing application key' }, response: [] } } : null, 'pole errors v odpovedi', /token/);
    await bad((s, p) => s === 'football' && p.startsWith('/odds?') ? { status: 404, data: {} } : null, 'HTTP 404', /HTTP 404/);
    await bad((s, p) => p === '/status' && s === 'hockey' ? { data: { errors: [], response: {} } } : null, '/status bez kvoty', /kvotu nelze overit/);
    throws(() => assertComplete(null, 'x'), 'assertComplete(null)', /neplatna odpoved/);
    ok(assertComplete(envelope([]), 'x').response.length === 0 && assertComplete({ response: [1] }, 'x').response.length === 1, 'platna prazdna odpoved projde');
}

// --- retry mechanismus -----------------------------------------------------------------
{
    const base = () => W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]);
    const r1 = await run({ ...base(), hook: (s, p) => s === 'football' && p.startsWith('/odds?') ? { status: 500, data: {} } : null });
    ok(r1.err && /po 3 pokusech/.test(r1.err.message) && r1.calls.filter(c => c.startsWith('football /odds?')).length === 3, 'HTTP 500 opakovano 3x, pak technicka chyba');
    const r2 = await run({ ...base(), hook: (s, p, n) => s === 'hockey' && p.startsWith('/odds?') && n === 1 ? { status: 503, data: {} } : null });
    ok(!r2.err && r2.res.tips.length === 2 && r2.budget.http.hockey === 5, 'HTTP 503 jednou, opakovani uspelo (pokus se zapocita)');
    const r3 = await run({ ...base(), hook: (s, p, n) => s === 'football' && p.startsWith('/fixtures?date=') && n === 1 ? new Error('ECONNRESET') : null });
    ok(!r3.err && r3.res.tips.length === 2, 'sitova chyba jednou, opakovani uspelo');
    const r4 = await run({ ...base(), hook: (s, p, n) => s === 'football' && p.startsWith('/odds?') && n === 1 ? { data: { errors: { rateLimit: 'Too many requests' }, response: [] } } : null });
    ok(!r4.err && r4.res.tips.length === 2, 'rateLimit v errors se opakuje');
    const r5 = await run({ ...base(), hook: (s, p) => s === 'hockey' && p.startsWith('/games?date=') ? { status: 429, data: {} } : null });
    ok(r5.err && /HTTP 429/.test(r5.err.message), 'HTTP 429 po 3 pokusech = technicka chyba');
}
{
    // chyba az v nize umistene soutezi po nalezeni 6 vitezu = cely beh neuspesny (zadny neuplny vyber)
    const lg = [1, 2, 3, 4, 5, 6, 7, 8].map(i => L('football', i, 80 - i));
    const r = await run({ ...W(lg, lg.map(l => M('football', l.id * 10, l.id))), hook: (s, p) => p === '/odds?fixture=80&bet=5' ? { status: 500, data: {} } : null });
    ok(r.err && r.res === null, 'technicka chyba v soutezi mimo TOP 6 = zadny vysledek');
}
{
    const r = await run({ ...W([L('hockey', 1)], [M('hockey', 11, 1, { homeId: 1, awayId: 2 })]), realScorer: true,
        history: (s, p) => p.startsWith('/games?league=') ? { bad: true } : [] });
    ok(r.err && /response neni pole/.test(r.err.message), 'neplatna odpoved historie OVER SCORE = technicka chyba' + (r.err ? ' -> ' + r.err.message : ''));
}

// --- limit 500 HTTP pokusu na sport ---------------------------------------------------------
{
    const ms = Array.from({ length: 600 }, (_, i) => M('football', 1000 + i, 1, { odds: [] }));
    const r = await run(W([L('football', 1), L('hockey', 2)], [...ms, M('hockey', 21, 2)]));
    ok(r.err instanceof TechnicalError && /limit 500/.test(r.err.message), 'limit 500 HTTP pozadavku = technicka chyba');
    ok(r.budget.http.football === 500 && r.calls.filter(c => c.startsWith('football ')).length === 500, 'presne 500 fotbalovych HTTP pokusu vcetne /status a seznamu');
    ok(r.budget.http.hockey === 3, 'limit fotbalu neovlivni pocitani hokeje');
    const ok2 = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]));
    ok(ok2.budget.http.football === 4 && ok2.budget.http.hockey === 4, 'pocitaji se vsechny HTTP pokusy (status + 2 seznamy + kurzy)');
}
{
    let n = 0;
    const r = await run({ ...W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]), hook: (s, p) => s === 'football' && p.startsWith('/odds?') ? (n++, { status: 500, data: {} }) : null },
        { budget: { maxHttp: 4 } });
    ok(r.err && /limit 4/.test(r.err.message) && n === 1, 'opakovani se zapocitavaji do limitu');
}

// --- rezerva denni kvoty 1000 ------------------------------------------------------------------
{
    const base = () => W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]);
    const r1 = await run({ ...base(), used: { football: 6500 } });
    ok(r1.err && /rezerva 1000/.test(r1.err.message) && !r1.calls.some(c => c.startsWith('football /fixtures')), 'zbyva 1000 = zadny dalsi fotbalovy pozadavek');
    const r2 = await run({ ...base(), used: { hockey: 6500 } });
    ok(r2.err && /hockey: ochrana denni kvoty/.test(r2.err.message), 'rezerva hlida i hokej');
    const r3 = await run({ ...base(), used: { football: 6499 }, headers: { football: { 'x-ratelimit-requests-remaining': '1000' } } });
    ok(r3.err && /zbyva 1000/.test(r3.err.message) && r3.calls.filter(c => c.startsWith('football /fixtures')).length === 1, 'pokles kvoty behem behu na 1000 = stop');
    const r4 = await run({ ...base(), used: { football: 6499 } });
    ok(r4.err && /zbyva 1000/.test(r4.err.message) && r4.calls.filter(c => c.startsWith('football /fixtures')).length === 1 && r4.budget.http.football === 2,
        'zbyva 1001 = povolen presne 1 dalsi pozadavek (bez hlavicky se odecita pocitadlem), pak stop');
    const r5 = await run({ ...base(), used: { football: 6496, hockey: 6496 } });
    ok(!r5.err && r5.budget.remaining.football === 1004 - 3 && r5.budget.remaining.hockey === 1004 - 3, 'zbyva 1004 = beh se 3 pozadavky projde')
}
// --- REG60 a cache historie v ramci behu (produkcni createScorer) ---------------------------------
{
    const games = Array.from({ length: 10 }, (_, i) => ({ id: 5000 + i, date: '', timestamp: NOW_TS - (i + 1) * 86400, status: { short: 'AOT' },
        league: { id: 57, season: 2026 }, stage: 'Regular Season', week: null,
        teams: i % 2 ? { home: { id: 2 }, away: { id: 1 } } : { home: { id: 1 }, away: { id: 2 } },
        periods: { first: '1-1', second: '1-0', third: '0-1', overtime: '1-0' }, scores: { home: 3, away: 2 } }));
    const hist = [];
    const r = await run({ ...W([L('hockey', 57, 60, 100)], [M('hockey', 900, 57, { homeId: 1, awayId: 2 }), M('hockey', 901, 57, { homeId: 2, awayId: 1, h: 4 })]),
        realScorer: true, history: (s, p) => { hist.push(s + ' ' + p); return p === '/games?league=57&season=2026' ? games : []; } });
    const rec = (hg, ag) => games.map(g => ({ id: g.id, ts: g.timestamp, league: 57, season: 2026, home: g.teams.home.id, away: g.teams.away.id, hg, ag }));
    const reg = compute(6, 0.6, 1, 2, 2026, rec(2, 2), rec(2, 2), NOW_TS), ft = compute(6, 0.6, 1, 2, 2026, rec(3, 2), rec(3, 2), NOW_TS);
    const row = r.res?.leagues[0].rows.find(x => x.id === 900);
    ok(!r.err && row && row.score.score === reg.score && JSON.stringify(row.score.metrics) === JSON.stringify(reg.metrics), 'hokej: OVER SCORE z REG60 (bez prodlouzeni)' + (r.err ? ' -> ' + r.err.message : ''));
    ok(reg.score !== ft.score && row?.score.score !== ft.score, 'hokej: skore s prodlouzenim by dalo jiny vysledek');
    ok(hist.length === 1 && hist[0] === 'hockey /games?league=57&season=2026', 'historie souteze stazena jednou pro oba kandidaty (cache behu): ' + JSON.stringify(hist));
}

// --- casove okno, NS a vylouceni -------------------------------------------------------------
{
    const r = await run(W([L('football', 1, 70), L('football', 2, 69), L('football', 3, 68), L('football', 4, 67), L('football', 5, 66), L('football', 6, 65),
        L('football', 7, 64), L('football', 8, 63, 100, { country: 'Russia' }), L('football', 9, 15, 25), L('hockey', 10, 61)],
        [M('football', 11, 1, { date: new Date(NOW).toISOString() }), M('football', 21, 2, { date: new Date(NOW + 24 * 3600e3).toISOString() }),
            M('football', 31, 3, { date: new Date(NOW + 24 * 3600e3 + 1000).toISOString() }), M('football', 41, 4, { status: 'PST' }),
            M('football', 51, 5, { country: 'Russia' }), M('football', 61, 6, { leagueName: 'Premier League Women' }), M('football', 71, 7, { round: 'Play-offs - Final' }),
            M('football', 81, 8), M('football', 91, 9), M('football', 101, 77), M('hockey', 111, 10, { round: 'Play Offs' })]));
    ok(!r.err && JSON.stringify(picks(r)) === '["football:21"]', 'okno (spusteni, +24 h]: vykop presne ve spusteni ne, presne +24 h ano, +24 h 1 s ne');
    const ex = r.res?.excluded.football ?? {};
    ok(ex['mimo 24h okno'] === 2 && ex['stav neni NS'] === 1 && ex['vyloucena zeme'] === 1 && ex['vyloucena soutez'] === 1 && ex['play-off / vyrazovaci kolo'] === 1,
        'stejna vylouceni: NS, okno, zeme, zeny, play-off: ' + JSON.stringify(r.res?.excluded));
    ok(ex['soutez mimo zebricek'] === 3 && r.res.excluded.hockey['play-off / vyrazovaci kolo'] === 1, 'mimo zebricek (vc. Ruska a < 30 zapasu v zebricku), hokejove Play Offs');
}
{
    const r = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]));
    const lists = r.calls.filter(c => /date=/.test(c));
    ok(JSON.stringify(lists) === JSON.stringify(['football /fixtures?date=2027-01-10&timezone=Europe%2FPrague&status=NS', 'hockey /games?date=2027-01-10&timezone=Europe%2FPrague',
        'football /fixtures?date=2027-01-11&timezone=Europe%2FPrague&status=NS', 'hockey /games?date=2027-01-11&timezone=Europe%2FPrague']), 'seznamy: prazska data, fotbal status=NS: ' + JSON.stringify(lists));
    ok(r.calls.includes('football /odds?fixture=11&bet=5') && r.calls.includes('hockey /odds?game=21&bet=52'), 'kurzy: fotbal bet 5, hokej bet 52');
    ok(r.keys.every(k => k === 'football=' + KEYS.API_FOOTBALL_KEY1 || k === 'hockey=' + KEYS.API_HOCKEY_KEY)
        && r.keys.some(k => k.startsWith('hockey=')), 'fotbal pouziva API_FOOTBALL_KEY1, hokej API_HOCKEY_KEY');
    ok(!r.logs.join('\n').includes(KEYS.API_FOOTBALL_KEY1) && !r.logs.join('\n').includes(KEYS.API_HOCKEY_KEY), 'API klice se nikdy nevypisuji');
    const again = await run(W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]));
    ok(dumpsTips(again.res.tips) === dumpsTips(r.res.tips), 'deterministicky vysledek');
}

// --- format tips.json (shodny s pfo/generate_tips.py) -------------------------------------------
ok(pragueIso(Date.parse('2027-01-10T12:00:00Z')) === '2027-01-10T13:00:00+01:00', 'kickoff: zimni cas +01:00');
ok(pragueIso(Date.parse('2027-07-01T12:00:00Z')) === '2027-07-01T14:00:00+02:00', 'kickoff: letni cas +02:00');
ok(pragueIso(Date.parse('2026-12-31T23:30:00+00:00')) === '2027-01-01T00:30:00+01:00', 'kickoff: prechod dne v Praze');
ok(pragueIso(Date.parse('2027-03-28T01:30:00Z')) === '2027-03-28T03:30:00+02:00' && pragueIso(Date.parse('2027-03-28T00:30:00Z')) === '2027-03-28T01:30:00+01:00', 'kickoff: zmena casu');
ok(ev([1.72, 1.725, 1.73]).odds === '1.73' && ev([1.70, 1.705, 1.71]).odds === '1.71' && ev([2.004, 2.005, 2.006]).odds === '2.01', 'kurz: ROUND_HALF_UP na 2 desetinna mista');
ok(ev([1.765, 1.765, 1.765]).odds === '1.77' && ev([2.1, 2.1, 2.1]).odds === '2.10', 'kurz: vzdy dve desetinna mista');
{
    const tip = toTip({ sport: 'football', leagueName: 'Allsvenskan', home: 'BK Häcken', away: 'Malmö FF', kickoff: '2027-01-10T12:00:00+00:00' }, { odds: '1.70' });
    ok(JSON.stringify(Object.keys(tip)) === '["league","match","kickoff","tip","odds"]', 'tips.json: pouze pole league, match, kickoff, tip, odds (bez sport)');
    const py = '[\n  {\n    "league": "Allsvenskan",\n    "match": "BK Häcken - Malmö FF",\n    "kickoff": "2027-01-10T13:00:00+01:00",\n    "tip": "Over 2.5",\n    "odds": "1.70"\n  }\n]';
    ok(dumpsTips([tip]) === py, 'tips.json: stejny text jako json.dumps(indent=2, ensure_ascii=False), UTF-8, bez koncoveho radku');
    ok(dumpsTips([]) === '[]', 'prazdny vyber = []');
    const h = toTip({ sport: 'hockey', leagueName: 'NHL', home: 'Detroit Red Wings', away: 'Carolina Hurricanes', kickoff: '2027-01-11T01:00:00+01:00' }, { odds: '1.72' });
    ok(h.tip === 'Over 5.5' && h.league === 'NHL' && h.match === 'Detroit Red Wings - Carolina Hurricanes' && h.kickoff === '2027-01-11T01:00:00+01:00', 'hokejovy tip Over 5.5');
    const end = NOW + PFO.windowMs, good = { league: 'L', match: 'A - B', kickoff: pragueIso(NOW + 3600e3), tip: 'Over 2.5', odds: '2.00' };
    throws(() => assertTips(Array(7).fill(good), NOW, end), 'kontrola: max. 6 tipu', /pocet tipu/);
    throws(() => assertTips([{ ...good, sport: 'football' }], NOW, end), 'kontrola: zadne dalsi pole', /pole tipu/);
    throws(() => assertTips([{ ...good, tip: 'Over 3.5' }], NOW, end), 'kontrola: jen Over 2.5 / Over 5.5', /neznamy tip/);
    throws(() => assertTips([{ ...good, odds: '2.7' }], NOW, end), 'kontrola: kurz', /kurz/);
    throws(() => assertTips([{ ...good, kickoff: pragueIso(NOW - 60e3) }], NOW, end), 'kontrola: vykop v okne', /vykop/);
    try { assertTips([good], NOW, end); pass++; } catch (e) { fail++; console.error('FAIL: platny tip neprosel kontrolou -> ' + e.message); }
}

// --- main(): zapis, dry-run, technicka chyba (odstraneni zahajenych tipu) ---------------------------
{
    const world = () => W([L('football', 1), L('hockey', 2)], [M('football', 11, 1), M('hockey', 21, 2)]);
    const call = async (w, { argv = [], env = KEYS, file, setup } = {}) => {
        const f = file ?? join(TMP, 'tips-' + (++dirN) + '.json');
        if (setup !== undefined) writeFileSync(f, setup, 'utf-8');
        const logs = [], fetchImpl = mockFetch(w);
        const code = await main({ argv, env, nowMs: NOW, fetchImpl, sleepFn: noop, tipsFile: f, baseDir: rankingDir(w.leagues), log: s => logs.push(s),
            scorerFactory: fakeScorer(w) });
        let text = null;
        try { text = readFileSync(f, 'utf-8'); } catch { text = null; }
        return { code, text, logs, calls: fetchImpl.calls };
    };
    const OLD = JSON.stringify([{ league: 'X', match: 'Started - Match', kickoff: pragueIso(NOW - 3600e3), tip: 'Over 2.5', odds: '1.80' },
        { league: 'Y', match: 'Future - Match', kickoff: pragueIso(NOW + 5 * 3600e3), tip: 'Over 5.5', odds: '1.90' }], null, 2);
    const s1 = await call(world(), { setup: OLD });
    ok(s1.code === 0 && s1.text === dumpsTips(JSON.parse(s1.text)) && JSON.parse(s1.text).length === 2 && !s1.text.endsWith('\n')
        && JSON.parse(s1.text)[0].match === 'Home 11 - Away 11', 'uspech: tips.json zapsan (exit 0)');
    const s2 = await call(world(), { argv: ['--dry-run'], setup: OLD });
    ok(s2.code === 0 && s2.text === OLD && s2.logs.some(l => /DRY-RUN/.test(l)), 'dry-run (--dry-run): tips.json beze zmeny');
    const s3 = await call(world(), { env: { ...KEYS, DRY_RUN: '1' }, setup: OLD });
    ok(s3.code === 0 && s3.text === OLD, 'dry-run (DRY_RUN=1): tips.json beze zmeny');
    const failing = { ...world(), hook: (s, p) => p.startsWith('/odds?') ? { status: 500, data: {} } : null };
    const e1 = await call(failing, { setup: OLD });
    const kept = JSON.parse(e1.text);
    ok(e1.code === 1 && kept.length === 1 && kept[0].match === 'Future - Match' && e1.text === dumpsTips(kept), 'technicka chyba: exit 1, odstranen jen zahajeny tip');
    ok(e1.logs.some(l => l.includes('TECHNICKA CHYBA')), 'technicka chyba: log');
    const e2 = await call(failing, { argv: ['--dry-run'], setup: OLD });
    ok(e2.code === 1 && e2.text === OLD, 'technicka chyba v dry-run: tips.json beze zmeny');
    const future = JSON.stringify([JSON.parse(OLD)[1]], null, 2);
    const e3 = await call(failing, { setup: future });
    ok(e3.code === 1 && e3.text === future, 'technicka chyba bez zahajenych tipu: tips.json beze zmeny');
    const e4 = await call(failing, { setup: '{ neplatny json' });
    ok(e4.code === 1 && e4.text === '{ neplatny json', 'technicka chyba s neplatnym tips.json: soubor se nemeni');
    const e5 = await call(world(), { env: { API_FOOTBALL_KEY1: KEYS.API_FOOTBALL_KEY1 }, setup: OLD });
    ok(e5.code === 1 && e5.calls.length === 0 && JSON.parse(e5.text).length === 1, 'chybejici API_HOCKEY_KEY = technicka chyba bez pozadavku');
    const e6 = await call(world(), { env: { API_HOCKEY_KEY: KEYS.API_HOCKEY_KEY }, setup: OLD });
    ok(e6.code === 1 && e6.calls.length === 0, 'chybejici API_FOOTBALL_KEY1 = technicka chyba');
    const allLogs = [s1, s2, e1, e5].flatMap(x => x.logs).join('\n');
    ok(!allLogs.includes(KEYS.API_FOOTBALL_KEY1) && !allLogs.includes(KEYS.API_HOCKEY_KEY), 'main: API klice se nevypisuji');
    const z = await call(W([L('football', 1)], [M('football', 11, 1, { score: 0 })]), { setup: OLD });
    ok(z.code === 0 && z.text === '[]', 'korektni nulovy vysledek: tips.json = []');
    const u = await call(world(), { argv: ['--live'], setup: OLD });
    ok(u.code === 2 && u.text === OLD && u.calls.length === 0, 'neznamy argument = exit 2 bez pozadavku');
    ok(readTips(join(TMP, 'neexistuje.json')).length === 0, 'readTips: chybejici soubor = []');
    ok(pruneStarted([null, 'x', { kickoff: '2027-01-10T10:00:00' }, { kickoff: pragueIso(NOW) }, { kickoff: pragueIso(NOW + 1000) }], NOW).length === 1,
        'pruneStarted: ponecha jen platne budouci vykopy s casovou zonou');
}

rmSync(TMP, { recursive: true, force: true });
console.log('\ntest-top6: ' + pass + ' passed, ' + fail + ' failed');
if (fail) process.exit(1);