// Testy smiseneho vyberu hot.json pro mobilni ACCA (acca-hot.mjs). Spusteni: node test-acca-hot.mjs
import { readFileSync, existsSync } from 'fs';
import {
    ACCA, SPORTS, EXCLUDED_LEAGUE_RE, EXCLUDED_ROUND_RE, EXCLUDED_COUNTRIES, parseRanking, compareRank, buildCombinedRanking,
    loadCombinedRanking, eligibilityReason, fromFootballFixture, fromHockeyGame, parseOddMilli, bookmakerOdds, evaluateOdds,
    createFootballGuard, selectMixed, buildMixedOutput, assertMixedHot, leagueLabel, displayCountry, createLimiter, createApi,
    generateMixedHot, pragueDates, sportOfItem, createScorer,
} from './acca-hot.mjs';
import { OVER_SPORTS, WEIGHTS, compute, poissonOver, neutralGoals, parseFootball, parseHockey, OVER_SCORE_MIN_MARGIN, MARGIN_TOLERANCE, leaguePct,
    requiredScore, passes, scoreKey, chooseBest, newTally, summary } from './over-score.mjs';
import { balanceGroups } from './fetch-matches.mjs';
import { isTodayContent } from './backup-plan.mjs';

let pass = 0, fail = 0;
const ok = (c, n) => { if (c) pass++; else { fail++; console.error('FAIL: ' + n); } };
const throws = (fn, n) => { try { fn(); fail++; console.error('FAIL (nevyhodilo): ' + n); } catch { pass++; } };
const rejects = async (p, n) => { try { await p; fail++; console.error('FAIL (nevyhodilo): ' + n); } catch { pass++; } };

const NOW = Date.parse('2026-12-19T08:20:00Z');
const at = h => new Date(NOW + h * 3600e3).toISOString().replace('.000Z', '+00:00');
const fx = (sport, id, leagueId, o = {}) => ({ sport, id, leagueId, leagueName: 'League ' + leagueId, country: 'Country' + leagueId, round: 'Regular Season - 1',
    status: 'NS', kickoff: at(2 + (id % 10)), home: 'H' + id, away: 'A' + id, ...o });
const R = (sport, leagueId, over, played, country = 'Country' + leagueId) => ({ sport, leagueId, country, league: 'League ' + leagueId, over, played });
const resp = (bet, tip, odds) => [{ bookmakers: odds.map((o, i) => ({ id: i + 1, bets: [{ id: bet, values: [{ value: 'Under ' + tip.split(' ')[1], odd: '1.50' }, { value: tip, odd: String(o) }] }] })) }];
// oddsBy: { 'football:1': [kurzy], ... } -> mock API odpovedi se spravnym bet ID a tipem sportu
const mockOdds = oddsBy => { const calls = []; const f = async c => { calls.push(c.sport + ':' + c.id); const sp = SPORTS[c.sport]; return resp(sp.bet, sp.tip, oddsBy[c.sport + ':' + c.id] || []); }; f.calls = calls; return f; };
// OVER SCORE = hranice souteze + 1 b. u vsech kandidatu (splnuje golovost + 4.0 b.; shoda -> rozhoduje median, vykop, ID)
const withScore = (r, score) => ({ ...r, score, key: scoreKey(score) });
const passingScorer = () => { const calls = []; const s = async (lg, qs) => { calls.push(lg.sport + ':' + lg.leagueId + '=' + qs.map(q => q.c.id).join('/')); return qs.map(() => withScore(compute(OVER_SPORTS[lg.sport].overGoals, lg.over / lg.played, null, null, null, [], [], 0), requiredScore(lg) + 1)); }; s.calls = calls; return s; };
const run = (ranking, fixtures, oddsBy, extra = {}) => selectMixed({ ranking: buildCombinedRanking(ranking), fixtures, fetchOdds: mockOdds(oddsBy), nowMs: NOW, scorer: passingScorer(), ...extra });
const GOOD = [2.10, 2.10, 2.10];

// --- trhy a parametry
ok(SPORTS.football.bet === 5 && SPORTS.football.tip === 'Over 2.5', 'trh: fotbal bet 5 Over 2.5');
ok(SPORTS.hockey.bet === 52 && SPORTS.hockey.tip === 'Over 5.5', 'trh: hokej bet 52 (Over/Under Reg Time) Over 5.5');
ok(ACCA.count === 6 && ACCA.minOddsMilli === 1850 && ACCA.maxOddsMilli === 2600 && ACCA.minBookmakers === 3 && ACCA.maxPerCountry === 2 && ACCA.minPlayed === 30, 'parametry ACCA: 6 zapasu, 1.85-2.60, 3 bookmakeri, max 2 ze zeme, min 30 zapasu');
ok(ACCA.windowMs === 24 * 3600e3, 'okno 24 h');
ok(1000 / ACCA.minIntervalMs <= 4 && 60000 / ACCA.minIntervalMs <= 240, 'API: max 4 req/s a 240 req/min');

// --- vylouceni shodna s PFO/UFO (pfo/generate_tips.py)
{
    const py = readFileSync(new URL('./pfo/generate_tips.py', import.meta.url), 'utf-8');
    const lg = py.match(/EXCLUDED_LEAGUE = re\.compile\(\s*r"([^"]*)"\s*r"([^"]*)",\s*re\.I/);
    const rd = py.match(/EXCLUDED_ROUND = re\.compile\(r"([^"]*)", re\.I\)/);
    const co = py.match(/EXCLUDED_COUNTRIES = \{([^}]*)\}/);
    ok(lg && EXCLUDED_LEAGUE_RE.source === lg[1] + lg[2] && EXCLUDED_LEAGUE_RE.flags === 'i', 'vylouceni: regex soutezi shodny s PFO');
    ok(rd && EXCLUDED_ROUND_RE.source === rd[1] && EXCLUDED_ROUND_RE.flags === 'i', 'vylouceni: regex kol shodny s PFO');
    ok(co && JSON.stringify([...EXCLUDED_COUNTRIES].sort()) === JSON.stringify(co[1].split(',').map(x => x.trim().replace(/"/g, '')).sort()), 'vylouceni: zeme shodne s PFO');
}

// --- zebricek
{
    const r = loadCombinedRanking(new URL('.', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));
    const pfo = JSON.parse(readFileSync(new URL('./pfo/league_ranking.json', import.meta.url), 'utf-8'));
    const hk = JSON.parse(readFileSync(new URL('./acca/hockey_league_ranking.json', import.meta.url), 'utf-8'));
    ok(r.length === pfo.leagues.length + hk.leagues.length, 'zebricek: fotbal z PFO + hokej (' + r.length + ')');
    ok(r.every((l, i) => i === 0 || compareRank(r[i - 1], l) < 0), 'zebricek: striktne serazen');
    ok(r[0].sport === 'hockey' && r[0].leagueId === 64 && r[1].sport === 'football' && r[1].leagueId === 969, 'zebricek: AIHL (92.21 %) pred Macau (87.78 %)');
    ok(r.every(l => l.played >= 30), 'zebricek: min. 30 zapasu');
    ok(hk.leagues.length === 46 && hk.source === 'hockey-over55-reg60-all-leagues.csv' && /^[0-9a-f]{64}$/.test(hk.source_sha256), 'hokej: 46 lig, zdroj a sha256 zaznamenany');
    ok(hk.leagues.every((l, i) => l.rank === i + 1), 'hokej: poradi rank');
    const csvPath = 'C:\\App\\_analysis\\global-league-over-statistics-update-20261231\\hockey-over55-reg60-all-leagues.csv';
    if (existsSync(csvPath)) {
        const rows = readFileSync(csvPath, 'utf-8').replace(/^\uFEFF/, '').trim().split(/\r?\n/).slice(1).map(l => l.split(','));
        const byId = new Map(rows.map(c => [Number(c[11]), { played: Number(c[4]), over: Number(c[5]), rank: Number(c[0]) }]));
        ok(hk.leagues.every(l => { const c = byId.get(l.league_id); return c && c.played === l.played && c.over === l.over && c.rank === l.rank; }), 'hokej: shodny s existujici analyzou (CSV)');
    }
    // tie-breaky: presny zlomek, vetsi vzorek, sport, league_id
    const a = R('football', 5, 2, 3), b = R('hockey', 1, 40, 60), c = R('hockey', 2, 20, 30), d = R('football', 9, 20, 30), e = R('football', 3, 20, 30);
    const s = buildCombinedRanking([c, d, a, e, b]);
    ok(s.map(l => l.sport + l.leagueId).join() === 'hockey1,football3,football9,hockey2', 'tie: 40/60 (vetsi vzorek) > 20/30; football < hockey; nizsi ID');
    ok(!s.includes(a), 'zebricek: pod 30 zapasu vyrazeno');
    ok(compareRank(R('football', 1, 2, 3 * 100), R('football', 2, 200, 300 * 100 + 1)) < 0, 'tie: presne porovnani bez zaokrouhleni');
    ok(buildCombinedRanking([R('football', 1, 30, 30, 'Russia'), R('hockey', 2, 30, 30, 'belarus'), R('football', 3, 30, 30, 'Ukraine')]).length === 0, 'zebricek: RU/BY/UA vyrazeny');
    throws(() => parseRanking('hockey', { leagues: [{ league_id: 1, played: 30, over: 31 }] }), 'zebricek: over > played odmitnuto');
    throws(() => parseRanking('hockey', { leagues: [{ league_id: 1, played: 30, over: 3 }, { league_id: 1, played: 30, over: 3 }] }), 'zebricek: duplicitni ID odmitnuto');
}

// --- zakladni filtry zapasu
{
    const end = NOW + ACCA.windowMs;
    const e = o => eligibilityReason(fx('football', 1, 1, o), NOW, end);
    ok(e({}) === null, 'filtr: platny zapas');
    ok(e({ status: 'FT' }) === 'stav neni NS' && e({ status: 'LIVE' }) === 'stav neni NS', 'filtr: jen NS');
    ok(e({ kickoff: at(0) }) === 'mimo 24h okno' && e({ kickoff: at(24) }) === null && e({ kickoff: new Date(NOW + 24 * 3600e3 + 1000).toISOString() }) === 'mimo 24h okno', 'filtr: okno (start, start+24h]');
    ok(e({ kickoff: '2026-12-19T20:00:00' }) === 'neplatny vykop', 'filtr: vykop bez casove zony');
    ok(e({ country: 'Russia' }) === 'vyloucena zeme' && e({ country: 'UKRAINE' }) === 'vyloucena zeme', 'filtr: zeme');
    for (const n of ['Bundesliga Women', 'U19 League', 'Primavera 1', 'FA Cup', 'DFB Pokal', 'Club Friendlies', 'Liga Play-offs', 'Reserve League', 'U 20 Elite'])
        ok(e({ leagueName: n }) === 'vyloucena soutez', 'filtr: soutez ' + n);
    for (const r of ['Play-offs', 'Final', 'Quarter-finals', 'Knockout Round', 'Qualification Round 1', 'Liguilla', 'Play Offs'])
        ok(e({ round: r }) === 'play-off / vyrazovaci kolo', 'filtr: kolo ' + r);
    ok(e({ round: 'Regular Season - 12' }) === null && e({ round: '' }) === null && e({ round: undefined }) === null, 'filtr: zakladni cast projde');
    const g = fromHockeyGame({ id: 7, date: at(3), status: { short: 'NS' }, league: { id: 64, name: 'AIHL', season: 2026 }, country: { name: 'Australia' }, teams: { home: { name: 'X' }, away: { name: 'Y' } }, stage: 'Play Offs' });
    ok(g.sport === 'hockey' && g.id === 7 && g.leagueId === 64 && eligibilityReason(g, NOW, end) === 'play-off / vyrazovaci kolo', 'hokej: normalizace /games + play-off stage');
    const f = fromFootballFixture({ fixture: { id: 9, date: at(3), status: { short: 'NS' } }, league: { id: 39, name: 'Premier League', country: 'England', round: 'Regular Season - 1' }, teams: { home: { name: 'X' }, away: { name: 'Y' } } });
    ok(f.sport === 'football' && f.id === 9 && f.leagueId === 39 && eligibilityReason(f, NOW, end) === null, 'fotbal: normalizace /fixtures');
}

// --- kurzy: jeden na bookmakera, spravny trh, median pred zaokrouhlenim
{
    ok(parseOddMilli('2.05') === 2050 && Number.isNaN(parseOddMilli('1.00')) && Number.isNaN(parseOddMilli('x')) && Number.isNaN(parseOddMilli('')), 'kurz: parsovani');
    const r = [{ bookmakers: [
        { id: 1, bets: [{ id: 52, values: [{ value: 'Over 5.5', odd: '2.00' }] }] },
        { id: 1, bets: [{ id: 52, values: [{ value: 'Over 5.5', odd: '9.00' }] }] },          // duplicitni bookmaker
        { id: 2, bets: [{ id: 4, values: [{ value: 'Over 5.5', odd: '3.00' }] }] },           // bet 4 = vcetne prodlouzeni
        { id: 3, bets: [{ id: 52, values: [{ value: 'Over 6.5', odd: '2.50' }, { value: 'Over 5.5', odd: '2.20' }] }] },
    ] }];
    const m = bookmakerOdds(r, 52, 'Over 5.5');
    ok(m.size === 2 && m.get(1) === 2000 && m.get(3) === 2200, 'kurz: jeden kurz na bookmakera, jen bet 52 a Over 5.5');
    ok(bookmakerOdds(r, 4, 'Over 5.5').get(2) === 3000 && bookmakerOdds(r, 52, 'Over 2.5').size === 0, 'kurz: jiny bet/tip se nemicha');
    const ev = a => evaluateOdds(new Map(a.map((o, i) => [i, parseOddMilli(String(o))])));
    ok(!ev([2.1, 2.1]).ok && /3 bookmakeri/.test(ev([2.1, 2.1]).reason), 'kurz: min. 3 bookmakeri');
    ok(ev([1.85, 1.85, 1.85]).ok && ev([2.60, 2.60, 2.60]).ok, 'pasmo: hranice 1.85 a 2.60 vcetne');
    ok(!ev([1.84, 1.85, 1.849]).ok && !ev([2.61, 2.60, 2.601]).ok, 'pasmo: tesne mimo');
    ok(ev([1.84, 1.86, 1.80, 2.30]).median === 1.85 && ev([1.84, 1.86, 1.80, 2.30]).ok, 'median: sudy pocet = prumer prostrednich (1.85 projde)');
    ok(!ev([1.845, 1.85, 1.80, 2.30]).ok && ev([1.845, 1.85, 1.80, 2.30]).odds === '1.85', 'median: 1.8475 se NEzaokrouhli do pasma');
    ok(!ev([2.60, 2.605, 2.70, 2.00]).ok && ev([2.60, 2.605, 2.70, 2.00]).odds === '2.60', 'median: 2.6025 je mimo pasmo i kdyz zaokrouhleny 2.60');
    ok(ev([1.95, 1.96, 1.90, 2.30]).odds === '1.96' && ev([2.0, 2.2, 2.1]).odds === '2.10', 'median: zaokrouhleni ROUND_HALF_UP na 0.01');
}

// --- hranice pasma 1.85-2.60 pro oba sporty (fotbal Over 2.5 bet 5, hokej Over 5.5 REG60 bet 52), median pred zaokrouhlenim
{
    // presny median v tisicinach (API kurzy maji 2-3 desetinna mista, median 1.8499 / 2.6001 tak lze zadat jen primo)
    const exact = v => evaluateOdds(new Map([[1, v], [2, v], [3, v]]));
    for (const sport of ['football', 'hockey']) {
        const sp = SPORTS[sport];
        const q = odds => evaluateOdds(bookmakerOdds(resp(sp.bet, sp.tip, odds), sp.bet, sp.tip));
        const L = 'hranice ' + sport + ' ' + sp.tip + ': ';
        const lo = exact(1849.9), hi = exact(2600.1);
        ok(!lo.ok && lo.reason === 'median < 1.85' && lo.median === 1.8499 && lo.odds === '1.85', L + '1.8499 neprojde (zaokrouhleny 1.85 nerozhoduje)');
        ok(!hi.ok && hi.reason === 'median > 2.60' && hi.median === 2.6001 && hi.odds === '2.60', L + '2.6001 neprojde (zaokrouhleny 2.60 nerozhoduje)');
        ok(!q([1.849, 1.850, 1.849, 1.850]).ok && q([1.849, 1.850, 1.849, 1.850]).median === 1.8495, L + 'kurzy bookmakeru s medianem 1.8495 neprojdou');
        ok(!q([2.600, 2.601, 2.600, 2.601]).ok && q([2.600, 2.601, 2.600, 2.601]).median === 2.6005, L + 'kurzy bookmakeru s medianem 2.6005 neprojdou');
        ok(!q([1.84, 1.84, 1.84]).ok && !q([2.61, 2.61, 2.61]).ok, L + '1.84 a 2.61 neprojdou');
        for (const [odds, med] of [[[1.85, 1.85, 1.85], 1.85], [[1.84, 1.86, 1.80, 2.30], 1.85], [[1.90, 1.90, 1.90], 1.90], [[2.60, 2.60, 2.60], 2.60], [[2.59, 2.61, 2.00, 2.70], 2.60]]) {
            const r = q(odds);
            ok(r.ok && r.reason === 'vyhovuje' && r.median === med && r.odds === med.toFixed(2), L + med.toFixed(2) + ' projde (' + odds.join('/') + ')');
        }
        ok(exact(1850).ok && exact(1900).ok && exact(2600).ok, L + 'presne 1.85, 1.90 a 2.60 projdou');
        ok(q([1.94, 1.94, 1.94]).ok && q([1.86, 1.86, 1.86]).ok, L + 'pasmo 1.85-1.95 nove povoleno');
    }
    // cely vyber: v kazdem sportu projdou jen souteze s medianem 1.85, 1.90 a 2.60
    const band = { 1: [1.849, 1.850, 1.849, 1.850], 2: [1.85, 1.85, 1.85], 3: [1.90, 1.90, 1.90], 4: [2.60, 2.60, 2.60], 5: [2.600, 2.601, 2.600, 2.601] };
    const ranking = [], fixtures = [], oddsBy = {};
    for (const [sport, base] of [['football', 100], ['hockey', 200]])
        for (const k of [1, 2, 3, 4, 5]) {
            ranking.push(R(sport, base + k, 90 - k - (sport === 'hockey' ? 0.5 : 0), 100));
            fixtures.push(fx(sport, base + k, base + k));
            oddsBy[sport + ':' + (base + k)] = band[k];
        }
    const res = await run(ranking, fixtures, oddsBy);
    ok(res.ok && res.picks.length === 6, 'hranice vyber: 6 zapasu (3 fotbal + 3 hokej)');
    ok(res.picks.map(p => p.sport + ':' + p.leagueId + '=' + p.odds).sort().join() === 'football:102=1.85,football:103=1.90,football:104=2.60,hockey:202=1.85,hockey:203=1.90,hockey:204=2.60', 'hranice vyber: 1.85/1.90/2.60 vybrany, 1.8495 a 2.6005 vyrazeny v obou sportech');
    ok(res.picks.every(p => p.tip === SPORTS[p.sport].tip), 'hranice vyber: spravny tip sportu');
}

// --- vyber: poradi soutezi, 1 zapas ze souteze, nejvyssi median, shoda -> drivejsi vykop
{
    const ranking = [R('football', 10, 90, 100), R('hockey', 20, 80, 100), R('football', 30, 70, 100), R('hockey', 40, 60, 100), R('football', 50, 50, 100), R('hockey', 60, 40, 100), R('football', 70, 30, 100)];
    const fixtures = [
        fx('football', 1, 10, { kickoff: at(3) }), fx('football', 2, 10, { kickoff: at(4) }), fx('football', 3, 10, { kickoff: at(5) }),
        fx('hockey', 4, 20, { kickoff: at(6) }), fx('hockey', 5, 20, { kickoff: at(2) }),
        fx('football', 6, 30), fx('hockey', 7, 40), fx('football', 8, 50), fx('hockey', 9, 60), fx('football', 11, 70),
    ];
    const odds = { 'football:1': [2.0, 2.0, 2.0], 'football:2': [2.5, 2.5, 2.5], 'football:3': [2.7, 2.7, 2.7], 'hockey:4': [2.2, 2.2, 2.2], 'hockey:5': [2.2, 2.2, 2.2],
        'football:6': GOOD, 'hockey:7': GOOD, 'football:8': GOOD, 'hockey:9': GOOD, 'football:11': GOOD };
    const res = await run(ranking, fixtures, odds);
    ok(res.ok && res.picks.length === 6, 'vyber: 6 zapasu');
    ok(res.picks.map(p => p.sport + ':' + p.leagueId).join() === 'football:10,hockey:20,football:30,hockey:40,football:50,hockey:60', 'vyber: od nejvyse umistene souteze dolu, posledni soutez nepotreba');
    ok(new Set(res.picks.map(p => p.sport + ':' + p.leagueId)).size === 6, 'STRIKTNE max 1 zapas ze souteze');
    ok(res.picks[0].id === 2, 'soutez: nejvyssi vyhovujici median (2.70 mimo pasmo, 2.50 > 2.00)');
    ok(res.picks[1].id === 5, 'soutez: shodny median -> drivejsi vykop');
    const again = await run(ranking, [...fixtures].reverse(), odds);
    ok(JSON.stringify(again.picks) === JSON.stringify(res.picks), 'determinismus: poradi vstupu nemeni vysledek');
    const out = buildMixedOutput(res.picks, balanceGroups);
    const out2 = buildMixedOutput(again.picks, balanceGroups);
    ok(JSON.stringify(out) === JSON.stringify(out2), 'determinismus: shodny hot.json');
    // smiseny vystup: puvodni klice a poradi
    ok(out.every(m => Object.keys(m).join() === 'fixtureId,league,match,kickoff,tip,odds,group'), 'vystup: puvodni klice hot.json bez novych poli');
    ok(out.every(m => m.tip === (m.league.startsWith('HOCKEY | ') ? 'Over 5.5' : 'Over 2.5')), 'vystup: tip podle sportu');
    ok(out.every(m => /^(FOOTBALL|HOCKEY) \| .+ \u2013 .+$/.test(m.league)), 'vystup: league "SPORT | Zeme \u2013 Soutez"');
    ok(out.every(m => typeof m.odds === 'string' && /^\d\.\d\d$/.test(m.odds)), 'vystup: odds jako retezec s 2 des. misty (jako drive)');
    // vyvazeni skupin: minimalni rozptyl soucinu kurzu mezi 3 skupinami
    const prods = out.reduce((a, m) => { a[m.group - 1] *= parseFloat(m.odds); return a; }, [1, 1, 1]);
    const spread = Math.max(...prods) - Math.min(...prods);
    const o = res.picks.map(p => parseFloat(p.odds));
    let best = Infinity;
    const idx = [0, 1, 2, 3, 4, 5];
    for (const j of [1, 2, 3, 4, 5]) { const r1 = idx.filter(i => i !== 0 && i !== j); for (const k of r1.slice(1)) { const r2 = r1.filter(i => i !== r1[0] && i !== k); const p = [o[0] * o[j], o[r1[0]] * o[k], o[r2[0]] * o[r2[1]]]; best = Math.min(best, Math.max(...p) - Math.min(...p)); } }
    ok(Math.abs(spread - best) < 1e-12 && [1, 2, 3].every(g => out.filter(m => m.group === g).length === 2), 'skupiny: 3x2 s minimalnim rozdilem kurzu skupin');
}

// --- limit zeme 2 napric sporty, bez uvolneni
{
    const ranking = [R('football', 1, 90, 100, 'Germany'), R('hockey', 2, 89, 100, 'Germany'), R('football', 3, 88, 100, 'Germany'), R('hockey', 4, 87, 100, 'New-Zealand'), R('football', 5, 86, 100, 'New Zealand'), R('hockey', 6, 85, 100, 'New-Zealand')];
    const fixtures = [fx('football', 1, 1, { country: 'Germany' }), fx('hockey', 2, 2, { country: 'Germany' }), fx('football', 3, 3, { country: 'Germany' }),
        fx('hockey', 4, 4, { country: 'New-Zealand' }), fx('football', 5, 5, { country: 'New Zealand' }), fx('hockey', 6, 6, { country: 'New-Zealand' })];
    const odds = Object.fromEntries(fixtures.map(f => [f.sport + ':' + f.id, GOOD]));
    const res = await run(ranking, fixtures, odds);
    ok(res.picks.length === 4 && !res.ok, 'zeme: max 2 ze zeme napric sporty, bez uvolneni -> jen 4 zapasy');
    ok(res.stats['limit zeme'] === 2, 'zeme: "New-Zealand" a "New Zealand" je stejna zeme');
    ok(res.picks.length < 6 && (() => { try { buildMixedOutput(res.picks, balanceGroups); return false; } catch { return true; } })(), 'nedostatek: nekompletni tiket se nesestavi');
}

// --- nedostatek vyhovujicich zapasu: zadne uvolneni podminek
{
    const ranking = Array.from({ length: 8 }, (_, i) => R(i % 2 ? 'hockey' : 'football', i + 1, 80 - i, 100));
    const fixtures = ranking.map((l, i) => fx(l.sport, 100 + i, l.leagueId));
    const odds = Object.fromEntries(fixtures.map((f, i) => [f.sport + ':' + f.id, i < 5 ? GOOD : (i === 5 ? [2.1, 2.1] : [1.84, 1.84, 1.84])]));
    const res = await run(ranking, fixtures, odds);
    ok(!res.ok && res.picks.length === 5, 'nedostatek: 5/6 -> ok=false, kurz/bookmakeri se neuvolni');
}

// --- kolize ID fotbal/hokej a dedup jen pro fotbal
{
    const ranking = [R('football', 64, 90, 100, 'A'), R('hockey', 64, 89, 100, 'B'), R('football', 2, 88, 100, 'C'), R('hockey', 2, 87, 100, 'D'), R('football', 3, 86, 100, 'E'), R('hockey', 3, 85, 100, 'F'), R('hockey', 9, 84, 100, 'G')];
    const fixtures = [fx('football', 100, 64, { country: 'A', home: 'X', away: 'Y' }), fx('hockey', 100, 64, { country: 'B', home: 'X', away: 'Y' }),
        fx('football', 200, 2, { country: 'C' }), fx('hockey', 200, 2, { country: 'D' }), fx('football', 300, 3, { country: 'E' }), fx('hockey', 300, 3, { country: 'F' }), fx('hockey', 900, 9, { country: 'G' })];
    const odds = Object.fromEntries(fixtures.map(f => [f.sport + ':' + f.id, GOOD]));
    const res = await run(ranking, fixtures, odds);
    ok(res.ok && res.picks.filter(p => p.id === 100).length === 2 && res.picks.filter(p => p.leagueId === 64).length === 2, 'kolize: fotbal i hokej se stejnym fixture ID a league ID jsou ruzne zapasy/souteze');
    const out = buildMixedOutput(res.picks, balanceGroups);
    ok(out.filter(m => m.fixtureId === 100).length === 2 && new Set(out.map(m => sportOfItem(m) + ':' + m.fixtureId)).size === 6, 'kolize: vystup unikatni podle sport+ID');
    // fotbalovy dedup (stejne ID, stejne tymy) nesmi vyradit hokej
    const guard = createFootballGuard({ isExternalDuplicate: m => m.fixtureId === 100 || m.match === 'X - Y', blockedPicks: new Set(['200|Over 2.5']), leagueFixtures: new Map([[3, new Set([1, 2])]]) });
    const res2 = await run(ranking, fixtures, odds, { guard });
    const ids = res2.picks.map(p => p.sport + ':' + p.id);
    ok(!ids.includes('football:100') && ids.includes('hockey:100'), 'dedup: fotbal.json/live2.json vyradi jen fotbal');
    ok(!ids.includes('football:200') && ids.includes('hockey:200'), 'dedup: blokovany fotbalovy zapas+tip nevyradi hokej se stejnym ID');
    ok(!ids.includes('football:300') && ids.includes('hockey:300'), 'globalni limit ligy (2) plati jen pro fotbalovou ligu');
    ok(!res2.ok && res2.picks.length === 4, 'dedup a limity se neuvolnuji (4/6)');
    const g2 = createFootballGuard({ leagueFixtures: new Map([[3, new Set([300, 2])]]) });
    ok(g2(fx('football', 300, 3)) === null && g2(fx('football', 301, 3)) !== null, 'globalni limit: zapas uz zapocitany v lize projde, novy ne');
    ok(createFootballGuard({ leagueFixtures: new Map([[3, new Set([1])]]) })(fx('football', 301, 3)) === null, 'globalni limit: 1 zapas v lize -> jeste projde');
}

// --- validace vystupu
{
    const base = [
        { fixtureId: 1, league: 'FOOTBALL | Germany \u2013 Bundesliga', match: 'A - B', kickoff: at(3), tip: 'Over 2.5', odds: '2.10', group: 1 },
        { fixtureId: 1, league: 'HOCKEY | Germany \u2013 Oberliga North', match: 'C - D', kickoff: at(4), tip: 'Over 5.5', odds: '2.20', group: 1 },
        { fixtureId: 3, league: 'FOOTBALL | Macau \u2013 Primeira Divisao', match: 'E - F', kickoff: at(5), tip: 'Over 2.5', odds: '1.95', group: 2 },
        { fixtureId: 4, league: 'HOCKEY | Australia \u2013 AIHL', match: 'G - H', kickoff: at(6), tip: 'Over 5.5', odds: '2.60', group: 2 },
        { fixtureId: 5, league: 'HOCKEY | New Zealand \u2013 NZIHL', match: 'I - J', kickoff: at(7), tip: 'Over 5.5', odds: '2.00', group: 3 },
        { fixtureId: 6, league: 'FOOTBALL | Mongolia \u2013 Premier League', match: 'K - L', kickoff: at(8), tip: 'Over 2.5', odds: '2.30', group: 3 },
    ];
    assertMixedHot(base); pass++;
    const mut = (i, o) => base.map((m, j) => j === i ? { ...m, ...o } : m);
    throws(() => assertMixedHot(base.slice(0, 5)), 'validace: 5 zapasu');
    throws(() => assertMixedHot(mut(1, { tip: 'Over 2.5' })), 'validace: hokej s Over 2.5');
    throws(() => assertMixedHot(mut(0, { tip: 'Over 5.5' })), 'validace: fotbal s Over 5.5');
    throws(() => assertMixedHot(mut(0, { league: 'Germany - Bundesliga' })), 'validace: chybi prefix sportu');
    throws(() => assertMixedHot(mut(2, { fixtureId: 1, league: 'FOOTBALL | X \u2013 Y' })), 'validace: duplicitni fotbalove ID');
    throws(() => assertMixedHot(mut(2, { league: base[0].league })), 'validace: dva zapasy z jedne souteze');
    throws(() => assertMixedHot(mut(2, { odds: '1.84' })), 'validace: kurz pod 1.85');
    assertMixedHot(mut(2, { odds: '1.85' })); assertMixedHot(mut(3, { odds: '1.90' })); assertMixedHot(mut(1, { odds: '2.60' })); pass++;
    throws(() => assertMixedHot(mut(2, { odds: '2.61' })), 'validace: kurz nad 2.60');
    throws(() => assertMixedHot(mut(2, { group: 1 })), 'validace: skupiny 3x2');
    throws(() => assertMixedHot(mut(2, { kickoff: '2026-12-19T20:00:00' })), 'validace: kickoff s casovou zonou');
    ok(leagueLabel({ sport: 'hockey', country: 'New-Zealand', leagueName: 'NZIHL' }) === 'HOCKEY | New Zealand \u2013 NZIHL', 'nazev: HOCKEY | New Zealand \u2013 NZIHL');
    ok(leagueLabel({ sport: 'football', country: 'Germany', leagueName: 'Bundesliga' }) === 'FOOTBALL | Germany \u2013 Bundesliga', 'nazev: FOOTBALL | Germany \u2013 Bundesliga');
    ok(displayCountry('Czech-Republic') === 'Czech Republic' && displayCountry('Bosnia') === 'Bosnia', 'nazev: zeme bez spojovniku');

    // --- kompatibilita mobilni ACCA (logika C:\App\Acca\Resources\Raw\kombik.html)
    const text = JSON.stringify(base, null, 2).replace(/\}[\s\r\n]*\{/g, '},{');
    const matches = JSON.parse(text);
    const parseOdds = v => typeof v === 'number' ? v : (parseFloat(String(v).replace(',', '.')) || 0);
    const groups = new Map();
    for (const m of matches) { const g = m.group || (Math.floor(groups.size / 2) + 1); if (!groups.has(g)) groups.set(g, []); groups.get(g).push({ league: m.league, teams: m.match, tip: m.tip, odds: parseOdds(m.odds), kickoff: m.kickoff }); }
    ok(matches.length >= 6 && groups.size === 3 && [...groups.values()].every(g => g.length === 2 && g.every(x => x.odds > 1 && x.league && x.teams && x.tip && !isNaN(new Date(x.kickoff)))), 'mobil: 3 skupiny po 2, kurzy, nazvy, tipy a vykopy citelne');
    ok([...groups.values()].flat().some(x => x.tip === 'Over 5.5' && x.league.startsWith('HOCKEY |')), 'mobil: hokejovy zapas s tipem Over 5.5 zobrazitelny');
    ok(JSON.parse('[]').length < 6, 'mobil: prazdny hot.json -> "Not enough quality matches today" (zadny vcerejsi tiket)');
    ok(!isTodayContent([], '2026-12-19', '2026-12-19T08:30:00Z'), 'zaloha: prazdny hot.json neni dnesni tiket -> zalozni beh zkusi znovu');
    ok(isTodayContent(base, '2026-12-19', '2026-12-19T08:30:00Z'), 'zaloha: smiseny hot.json rozpoznan jako dnesni');
}

// --- API: limity, spravne endpointy, chyby bez castecneho vystupu
{
    let clock = 0;
    const sleepFn = async ms => { clock += ms; };
    const lim = createLimiter({ sleepFn, nowFn: () => clock });
    const times = [];
    for (let i = 0; i < 300; i++) { await lim(); times.push(clock); clock += 5; }
    const maxIn = w => { let m = 0, j = 0; for (let i = 0; i < times.length; i++) { while (times[i] - times[j] >= w) j++; m = Math.max(m, i - j + 1); } return m; };
    ok(maxIn(1000) <= 4 && maxIn(60000) <= 240, 'limiter: max 4 req/s a 240 req/min (' + maxIn(1000) + '/s, ' + maxIn(60000) + '/min)');

    const headers = { get: k => ({ 'x-ratelimit-requests-remaining': '7000', 'x-ratelimit-requests-limit': '7500' })[k.toLowerCase()] ?? null };
    const jsonRes = (data, status = 200) => ({ ok: status >= 200 && status < 300, status, headers, json: async () => data });
    const urls = [];
    let n429 = 0;
    const fetchImpl = async (url, opts) => {
        urls.push(url + ' key=' + opts.headers['x-apisports-key']);
        if (url.includes('/games?') && n429++ === 0) return jsonRes({}, 429);
        if (url.includes('/games?date=2026-12-19')) return jsonRes({ errors: [], response: [
            { id: 1, date: '2026-12-19T19:00:00+01:00', status: { short: 'NS' }, league: { id: 64, name: 'AIHL', season: 2026 }, country: { name: 'Australia' }, teams: { home: { name: 'H1' }, away: { name: 'A1' } } },
        ] });
        if (url.includes('/games?')) return jsonRes({ errors: [], response: [] });
        if (url.includes('hockey') && url.includes('/odds?game=1&bet=52')) return jsonRes({ errors: [], response: resp(52, 'Over 5.5', [2.2, 2.3, 2.4]) });
        if (url.includes('football') && url.includes('/odds?fixture=5&bet=5')) return jsonRes({ errors: [], response: resp(5, 'Over 2.5', [2.0, 2.0, 2.0]) });
        return jsonRes({ errors: [], response: [] });
    };
    const ffx = { fixture: { id: 5, date: '2026-12-19T20:00:00+01:00', status: { short: 'NS' } }, league: { id: 969, name: 'Primeira Divisao', country: 'Macau', round: 'Regular Season - 3' }, teams: { home: { name: 'H5' }, away: { name: 'A5' } } };
    const base = { footballFixtures: [ffx], nowMs: NOW, footballKey: 'FK', hockeyKey: 'HK', groupFn: balanceGroups, fetchImpl, sleepFn, baseDir: new URL('.', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1') };
    const r = await generateMixedHot(base);
    ok(urls.some(u => u.startsWith('https://v1.hockey.api-sports.io/games?date=2026-12-19&timezone=Europe%2FPrague key=HK')), 'API: hokej /games s hokejovym klicem a Prahou');
    ok(urls.some(u => u.startsWith('https://v1.hockey.api-sports.io/odds?game=1&bet=52 key=HK')), 'API: hokej /odds bet=52');
    ok(urls.some(u => u.startsWith('https://v3.football.api-sports.io/odds?fixture=5&bet=5 key=FK')), 'API: fotbal /odds bet=5 s fotbalovym klicem');
    ok(r.requests.hockey === urls.filter(u => u.includes('hockey')).length && r.requests.football === 1, 'API: pocitadlo pozadavku vcetne opakovani po 429');
    ok(r.picks.length === 0 && !r.ok && r.output === null, 'API: 2 vyhovujici zapasy bez ID tymu -> neutralni OVER SCORE pod hranici, bez historie, zadny vystup');
    ok(r.remaining.hockey === 7000, 'API: zbyvajici denni limit z hlavicek');
    ok(JSON.stringify(pragueDates(Date.parse('2026-12-18T22:10:00Z'), Date.parse('2026-12-19T22:10:00Z'))) === '["2026-12-18","2026-12-19"]' && JSON.stringify(pragueDates(NOW, NOW + ACCA.windowMs)) === '["2026-12-19","2026-12-20"]', 'data: prazske dny celeho okna');
    await rejects(generateMixedHot({ ...base, hockeyKey: '' }), 'API: chybejici API_HOCKEY_KEY -> chyba (ne cisty fotbal)');
    await rejects(generateMixedHot({ ...base, fetchImpl: async () => jsonRes({ errors: { token: 'bad' } }) }), 'API: chyba API -> vyjimka, zadny castecny vyber');
    await rejects(generateMixedHot({ ...base, fetchImpl: async () => jsonRes({}, 500) }), 'API: opakovane 5xx -> vyjimka');
}

// --- OVER SCORE (over-score.mjs): sdilene vektory s over_score.py, parsovani 90 min / REG60
{
    const V = JSON.parse(readFileSync(new URL('./over_score_vectors.json', import.meta.url), 'utf-8'));
    for (const c of V.compute) {
        const r = compute(c.k, c.p0, c.home, c.away, c.season, c.matches, c.h2h, c.now);
        const e = c.expected;
        ok(Math.abs(r.score - e.score) < 1e-9 && r.key === e.key, 'OVER SCORE vektor ' + c.name + ': ' + r.score + ' = ' + e.score + ' (Python)');
        ok(Object.entries(e.metrics).every(([k, v]) => Math.abs(r.metrics[k] - v) < 1e-9) && JSON.stringify(r.samples) === JSON.stringify(e.samples), 'OVER SCORE vektor ' + c.name + ': 5 metrik a vzorky shodne s Pythonem');
    }
    ok(V.poisson_over.every(v => Math.abs(poissonOver(v.lam, v.k) - v.value) < 1e-12), 'OVER SCORE: Poisson T(L) shodny s Pythonem');
    ok(V.neutral_goals.every(v => Math.abs(neutralGoals(v.p0, v.k) - v.lambda0) < 1e-9), 'OVER SCORE: neutralni goly L0 shodne s Pythonem');
    ok(WEIGHTS.map(w => w[1]).join() === '0.3,0.25,0.2,0.15,0.1' && Math.abs(WEIGHTS.reduce((s, w) => s + w[1], 0) - 1) < 1e-12, 'OVER SCORE: vahy 30/25/20/15/10 %');
    ok(OVER_SPORTS.football.overGoals === 3 && OVER_SPORTS.hockey.overGoals === 6, 'OVER SCORE: fotbal Over 2.5 (3+ goly), hokej Over 5.5 (6+ golu)');
    const empty = compute(3, 0.35, 1, 2, 2026, [], [], 1e9);
    ok(Math.abs(empty.score - 35) < 1e-6 && Object.values(empty.metrics).every(v => Math.abs(v - 35) < 1e-6), 'OVER SCORE: bez historie neutralne 100*p0 (35 %)');
    const f = (st, ft, et) => parseFootball({ fixture: { id: 1, timestamp: 100, status: { short: st } }, league: { id: 9, season: 2026, round: 'Regular Season - 1' }, teams: { home: { id: 1 }, away: { id: 2 } }, goals: { home: ft[0] + et[0], away: ft[1] + et[1] }, score: { fulltime: { home: ft[0], away: ft[1] } } });
    ok(f('AET', [1, 1], [1, 0]).hg + f('AET', [1, 1], [1, 0]).ag === 2 && f('PEN', [0, 2], [0, 0]).ag === 2, 'fotbal: AET/PEN = skore po 90 min');
    ok(['NS', 'PST', 'CANC', 'ABD', 'AWD', 'WO', '1H'].every(s => f(s, [2, 1], [0, 0]) === null), 'fotbal: nedohrane/zrusene/kontumace se nepocitaji');
    const h = (st, periods, scores, stage = 'Regular Season') => parseHockey({ id: 1, timestamp: 100, status: { short: st }, stage, league: { id: 9, season: 2025 }, teams: { home: { id: 1 }, away: { id: 2 } },
        periods: periods ? { first: periods[0], second: periods[1], third: periods[2], overtime: '1-0', penalties: null } : {}, scores: { home: scores[0], away: scores[1] } });
    const aot = h('AOT', ['1-1', '1-1', '0-0'], [3, 2]);
    ok(aot.hg === 2 && aot.ag === 2, 'hokej: AOT = REG60 2:2 (prodlouzeni se nepocita)');
    ok(h('AP', ['2-2', '1-1', '0-0'], [4, 3]).hg === 3 && h('FT', null, [4, 3]).hg === 4, 'hokej: AP bez najezdu; FT bez tretin = konecne skore');
    ok(h('AOT', null, [4, 3]) === null && h('FT', ['1-1', '1-1', '1-1'], [3, 3], 'Play Offs') === null && h('NS', ['1-1', '1-1', '1-1'], [3, 3]) === null, 'hokej: REG60 neznamy / play-off / NS se nepocita');
}

// --- hranice OVER SCORE: golovost souteze + 4.0 b. (sdilene vektory s over_score.py)
{
    const V = JSON.parse(readFileSync(new URL('./over_score_vectors.json', import.meta.url), 'utf-8'));
    ok(OVER_SCORE_MIN_MARGIN === 4.0 && MARGIN_TOLERANCE === 1e-9, 'hranice: OVER_SCORE_MIN_MARGIN 4.0 b., tolerance 1e-9');
    ok(V.threshold.length >= 16, 'hranice: sdilene vektory (' + V.threshold.length + ')');
    for (const c of V.threshold) {
        const req = requiredScore({ over: c.over, played: c.played });
        ok(Math.abs(req - c.required) < 1e-9 && passes(c.score, req) === c.pass, 'hranice vektor ' + c.name + ' (Python: ' + (c.pass ? 'PASS' : 'SKIP') + ')');
    }
    ok(requiredScore({ over: 70, played: 100 }) === 74 && requiredScore({ over: 55, played: 100 }) === 59 && requiredScore({ over: 35, played: 100 }) === 39, 'hranice: 70 -> 74, 55 -> 59, 35 -> 39 (absolutni body)');
    ok(passes(64.0, 64) && !passes(63.999, 64) && !passes(63.9999995, 64) && passes(64.0000001, 64), 'hranice: inkluzivni, nezaokrouhlene hodnoty');
    ok(requiredScore({ over: 97, played: 100 }) === 101 && !passes(100, 101), 'hranice nad 100 se neomezuje -> nelze splnit');
    ok(Math.abs(leaguePct({ over: 33, played: 47 }) - 70.21276595744681) < 1e-12, 'hranice: golovost souteze nezaokrouhlena');
    const audit = V.threshold.filter(c => c.name.startsWith('audit 26.12.2026'));
    ok(audit.length === 5 && audit.map(c => c.pass).join() === 'true,false,false,false,false', 'audit 26.12.2026: City Club PASS, Hyde / St Johnstone / RAAL / Portsmouth SKIP');

    const pick = { median: q => q.m, kickoffMs: q => q.k, id: q => q.id, label: q => 'Z' + q.id };
    const L = { country: 'C', league: 'L', over: 60, played: 100 };
    const fixed = scores => { const s = async (lg, qs) => { s.calls++; return qs.map(q => withScore(compute(3, lg.over / lg.played, null, null, null, [], [], 0), scores[q.id])); }; s.calls = 0; return s; };
    const choose = async (qs, scores, league = L) => { const lines = [], tally = newTally(), sc = fixed(scores);
        const r = await chooseBest(qs, sc, league, pick, l => lines.push(l), tally); return { r, lines, tally, calls: sc.calls }; };
    const q = (id, m, k = id) => ({ id, m, k });
    let c = await choose([], {});
    ok(c.r === null && c.calls === 0 && c.lines.length === 0, 'chooseBest: 0 kandidatu -> bez hodnoceni');
    c = await choose([q(1, 1.9)], { 1: 64 });
    ok(c.r && c.r.item.id === 1 && c.r.required === 64 && c.calls === 1, 'chooseBest: jediny kandidat presne na hranici 64.0 -> vybran');
    c = await choose([q(1, 1.9)], { 1: 63.999 });
    ok(c.r === null && c.tally.skipped === 1 && c.lines.some(l => l.includes('SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 63.9990 (Z1) < pozadovane 64.0000 (golovost 60.0000 % + 4.0 b.)')), 'chooseBest: jediny kandidat pod hranici -> soutez preskocena');
    c = await choose([q(1, 2.5), q(2, 1.9)], { 1: 65, 2: 70 });
    ok(c.r.item.id === 2 && c.tally.passed === 2 && c.tally.picked === 1, 'chooseBest: vice kandidatu, nejvyssi OVER SCORE (ne kurz) splni hranici');
    ok(c.lines.some(l => /Z2 \| median 1\.9 \| M1 .* \| OVER SCORE 70\.0000 \| rozdil vs golovost \+10\.0000 b\. \| PASS \| VYBRAN/.test(l)) && c.lines.some(l => /Z1 .* \| PASS \| nevybran/.test(l)), 'log: metriky, rozdil, PASS/SKIP, vybran');
    c = await choose([q(1, 2.5), q(2, 1.9)], { 1: 63.9999995, 2: 50 });
    ok(c.r === null && c.tally.passed === 0 && c.tally.candidates === 2, 'chooseBest: zadny kandidat (ani 63.9999995 nezaokrouhlene) hranici nesplni');
    c = await choose([q(1, 2.096), q(2, 2.104)], { 1: 70, 2: 70 });
    ok(c.r.item.id === 2, 'chooseBest: shoda skore -> vyssi nezaokrouhleny median');
    c = await choose([q(1, 2.0, 5), q(2, 2.0, 4)], { 1: 70, 2: 70 });
    ok(c.r.item.id === 2, 'chooseBest: shoda skore i medianu -> drivejsi vykop');
    c = await choose([q(2, 2.0, 4), q(1, 2.0, 4)], { 1: 70, 2: 70 });
    ok(c.r.item.id === 1, 'chooseBest: pak nizsi ID');
    c = await choose([q(1, 2.0), q(2, 2.0)], { 1: 63.5, 2: 63.5 });
    ok(c.r === null, 'chooseBest: shoda pod hranici -> soutez preskocena');
    for (const [over, played, score, exp] of [[90, 100, 94, true], [90, 100, 93.99, false], [35, 100, 39, true], [35, 100, 38.99, false]]) {
        c = await choose([q(1, 2.0)], { 1: score }, { country: 'C', league: 'L', over, played });
        ok((c.r !== null) === exp, 'chooseBest: soutez ' + over + ' % skore ' + score + ' -> ' + (exp ? 'PASS' : 'SKIP'));
    }
    c = await choose([q(1, 2.0)], { 1: 100 }, { country: 'C', league: 'L', over: 97, played: 100 });
    ok(c.r === null && c.lines[0].includes('pozadovane min. OVER SCORE 101.0000'), 'chooseBest: pozadovane skore 101 -> nelze splnit');
    for (const a of audit) {
        c = await choose([q(1, 2.0)], { 1: a.score }, { country: 'C', league: 'L', over: a.over, played: a.played });
        ok((c.r !== null) === a.pass, 'chooseBest ' + a.name);
    }
    await rejects(chooseBest([q(1, 2.0), q(2, 2.0)], async () => [compute(3, 0.6, null, null, null, [], [], 0)], L, pick), 'chooseBest: pocet vysledku != kandidatu -> chyba');
    await rejects(chooseBest([q(1, 2.0)], async () => { throw new Error('HTTP 500'); }, L, pick), 'chooseBest: technicka chyba se nezamenuje za skore');
    ok(summary({ leagues: 3, candidates: 5, passed: 2, skipped: 2, picked: 1 }, 7) === 'OVER SCORE souhrn: hodnocenych soutezi 3 | hodnocenych kandidatu 5 (PASS 2, SKIP 3) | preskocenych soutezi 2 | vybranych zapasu 1 | dodatecnych API pozadavku na OVER SCORE 7'
        && summary(newTally()).endsWith('neevidovano'), 'summary: shodny text s Pythonem');
}

// --- OVER SCORE ve vyberu: hodnoti se 1+ vyhovujici zapasy souteze, vyber jen pri OVER SCORE >= golovost + 4.0 b.
{
    const DAY = 864e5;
    const ffix = (id, lid, ms, h, a, g) => ({ fixture: { id, timestamp: Math.floor(ms / 1000), status: { short: 'FT' } }, league: { id: lid, season: 2026, round: 'Regular Season - 3' },
        teams: { home: { id: h }, away: { id: a } }, score: { fulltime: { home: g[0], away: g[1] } } });
    const hgame = (id, lid, ms, h, a, p, status = 'FT') => ({ id, timestamp: Math.floor(ms / 1000), status: { short: status }, stage: 'Regular Season', week: null, league: { id: lid, season: 2026 },
        teams: { home: { id: h }, away: { id: a } }, periods: { first: p[0], second: p[1], third: p[2] }, scores: { home: 0, away: 0 } });
    let hid = 1000;
    // tym `home` odehral 5 zapasu doma, tym `away` 5 zapasu venku (souper 99)
    const teamHist = (make, lid, home, away, res) => Array.from({ length: 5 }, (_, i) => [make(hid++, lid, NOW - (i + 1) * 7 * DAY, home, 99, res), make(hid++, lid, NOW - (i + 1) * 7 * DAY, 99, away, res)]).flat();
    const FB_OVER = [4, 2], FB_UNDER = [0, 0], HK_OVER = ['4-2', '3-2', '2-1'], HK_UNDER = ['1-1', '0-0', '0-0'];
    const fakeApi = routes => { const paths = []; return { paths, get: async p => { paths.push(p); for (const [prefix, v] of routes) if (p.startsWith(prefix)) { if (v instanceof Error) throw v; return { errors: [], response: typeof v === 'function' ? v(p) : v }; } return { errors: [], response: [] }; } }; };
    const fbHist = {
        '/fixtures?league=10&season=2026': [...teamHist(ffix, 10, 21, 22, FB_OVER), ...teamHist(ffix, 10, 23, 24, FB_UNDER)],
        '/fixtures?league=30&season=2026': teamHist(ffix, 30, 51, 52, FB_OVER),
        '/fixtures?league=50&season=2026': teamHist(ffix, 50, 71, 72, FB_OVER),
        '/fixtures?league=70&season=2026': [...teamHist(ffix, 70, 31, 32, FB_OVER), ...teamHist(ffix, 70, 33, 34, FB_OVER)],
        '/fixtures?league=80&season=2026': teamHist(ffix, 80, 91, 92, FB_OVER),
    };
    const hkHist = {
        '/games?league=20&season=2026': [...teamHist(hgame, 20, 11, 12, HK_OVER), ...teamHist(hgame, 20, 13, 14, HK_UNDER)],
        '/games?league=40&season=2026': teamHist(hgame, 40, 61, 62, HK_OVER),
        '/games?league=60&season=2026': teamHist(hgame, 60, 81, 82, HK_OVER),
        '/games?league=81&season=2026': teamHist(hgame, 81, 93, 94, HK_OVER),
    };
    const setup = (fbRoutes = Object.entries(fbHist), hkRoutes = Object.entries(hkHist)) => {
        const fb = fakeApi(fbRoutes), hk = fakeApi(hkRoutes);
        return { fb, hk, scorer: createScorer({ fb, hk, nowMs: NOW }) };
    };
    const ranking = [R('football', 10, 90, 100), R('hockey', 20, 35, 100), R('football', 30, 60, 100), R('hockey', 40, 50, 100), R('football', 50, 45, 100), R('hockey', 60, 40, 100), R('football', 70, 30, 100)];
    const t = (h, a, hrs) => ({ season: 2026, homeId: h, awayId: a, kickoff: at(hrs) });
    const fixtures = [fx('football', 1, 10, t(21, 22, 3)), fx('football', 2, 10, t(23, 24, 4)), fx('hockey', 3, 20, t(11, 12, 3)), fx('hockey', 4, 20, t(13, 14, 4)),
        fx('football', 5, 30, t(51, 52, 3)), fx('hockey', 6, 40, t(61, 62, 3)), fx('football', 7, 50, t(71, 72, 3)), fx('hockey', 8, 60, t(81, 82, 3)),
        fx('football', 9, 70, t(31, 32, 3)), fx('football', 19, 70, t(33, 34, 4))];
    const odds = { 'football:1': [1.90, 1.90, 1.90], 'football:2': [2.50, 2.50, 2.50], 'hockey:3': [2.00, 2.00, 2.00], 'hockey:4': [2.55, 2.55, 2.55],
        'football:5': GOOD, 'hockey:6': GOOD, 'football:7': GOOD, 'hockey:8': GOOD, 'football:9': GOOD, 'football:19': GOOD };
    const ids = r => r.picks.map(p => p.sport + ':' + p.id).join();
    const s1 = setup(), lines1 = [];
    const res = await run(ranking, fixtures, odds, { scorer: s1.scorer, log: l => lines1.push(l) });
    ok(res.ok && ids(res) === 'football:1,football:5,hockey:6,football:7,hockey:8,hockey:3', 'OVER SCORE: vyssi skore (1.90 / 2.00) vyhrava nad vyssim kurzem (2.50 / 2.55) u fotbalu 90 % i hokeje 35 %');
    ok(res.picks.every(p => p.overScore && passes(p.overScore.score, requiredScore(p.ranking))), 'OVER SCORE: kazdy vybrany zapas (i jediny kandidat) splnuje golovost + 4.0 b.');
    ok(res.picks[0].overScore.score >= 94 && res.picks[5].overScore.score >= 39, 'OVER SCORE: fotbal 90 % (min. 94) i hokej REG60 35 % (min. 39)');
    ok(JSON.stringify(res.overScore) === JSON.stringify({ leagues: 6, candidates: 8, passed: 6, skipped: 0, picked: 6 }), 'OVER SCORE: pocitadla behu (' + JSON.stringify(res.overScore) + ')');
    ok(JSON.stringify(s1.fb.paths) === JSON.stringify(['/fixtures?league=10&season=2026', '/fixtures/headtohead?h2h=21-22', '/fixtures/headtohead?h2h=23-24',
        '/fixtures?league=30&season=2026', '/fixtures/headtohead?h2h=51-52', '/fixtures?league=50&season=2026', '/fixtures/headtohead?h2h=71-72']), 'OVER SCORE API fotbal: historie souteze 1x + H2H vyhovujicich kandidatu (' + s1.fb.paths.join(' ') + ')');
    ok(JSON.stringify(s1.hk.paths) === JSON.stringify(['/games?league=40&season=2026', '/games/h2h?h2h=61-62', '/games?league=60&season=2026', '/games/h2h?h2h=81-82',
        '/games?league=20&season=2026', '/games/h2h?h2h=11-12', '/games/h2h?h2h=13-14']), 'OVER SCORE API hokej: /games league+season + /games/h2h');
    ok(s1.scorer.requests().football === 7 && s1.scorer.requests().hockey === 7 && s1.scorer.http().football === 7, 'OVER SCORE: pocitadlo pozadavku na historii');
    ok(!s1.fb.paths.some(p => p.includes('league=70')), 'OVER SCORE: po naplneni 6 zapasu se dalsi soutez nehodnoti');
    ok(lines1.some(l => l.includes('OVER SCORE | Country10 / League 10 | golovost souteze 90.0000 % | pozadovane min. OVER SCORE 94.0000 (golovost + 4.0 b.) | vyhovujicich kandidatu 2')), 'log: golovost, pozadovane minimum, pocet kandidatu');
    ok(lines1.some(l => /H1 - A1 \| median 1\.9 \| M1 doma\/venku 100\.00 \(5\+5\) .* \| PASS \| VYBRAN/.test(l)) && lines1.some(l => /H2 - A2 \| median 2\.5 \| M1 doma\/venku 0\.00 .* \| SKIP \| nevybran/.test(l)), 'log: metriky M1-M5, PASS/SKIP a vyber u kazdeho kandidata');
    ok(lines1.some(l => /H11 - A11|H3 - A3/.test(l) && /M1 doma\/venku 100\.00 .* \| PASS \| VYBRAN/.test(l)), 'log: hokej REG60');
    const out = buildMixedOutput(res.picks, balanceGroups);
    assertMixedHot(out); pass++;
    ok(out.every(m => Object.keys(m).join() === 'fixtureId,league,match,kickoff,tip,odds,group'), 'OVER SCORE: hot.json kontrakt beze zmen (bez skore v JSON)');
    ok(out.find(m => m.fixtureId === 1).odds === '1.90' && out.find(m => m.fixtureId === 3 && m.tip === 'Over 5.5').odds === '2.00', 'OVER SCORE: kurz vybraneho zapasu nezmenen');

    // jediny vyhovujici zapas se hodnoti (historie jen pro nej); mimo kurz / 2 bookmakeri se nehodnoti
    const s2 = setup();
    const r2 = await run(ranking, fixtures, { ...odds, 'football:2': [2.61, 2.61, 2.61], 'hockey:4': [2.2, 2.2] }, { scorer: s2.scorer });
    ok(r2.picks[0].id === 1 && r2.picks[5].id === 3 && r2.picks.every(p => p.overScore !== null), 'OVER SCORE: jediny vyhovujici zapas se hodnoti a splnuje hranici');
    ok(JSON.stringify(s2.fb.paths.slice(0, 2)) === JSON.stringify(['/fixtures?league=10&season=2026', '/fixtures/headtohead?h2h=21-22']) && !s2.fb.paths.includes('/fixtures/headtohead?h2h=23-24')
        && s2.hk.paths.includes('/games/h2h?h2h=11-12') && !s2.hk.paths.includes('/games/h2h?h2h=13-14'), 'OVER SCORE: historie jen pro vyhovujici kandidaty');
    // jediny kandidat pod hranici -> soutez preskocena, pokracuje se dalsi soutezi
    const s6 = setup(), lines6 = [];
    const r6 = await run(ranking, fixtures, { ...odds, 'football:1': [2.61, 2.61, 2.61] }, { scorer: s6.scorer, log: l => lines6.push(l) });
    ok(r6.ok && ids(r6) === 'football:5,hockey:6,football:7,hockey:8,hockey:3,football:9', 'OVER SCORE: jediny kandidat (Under historie) pod min. 94 -> soutez preskocena, vybira se z dalsi souteze (30 %)');
    ok(lines6.some(l => l.includes('-> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE') && l.includes('(H2 - A2) < pozadovane 94.0000 (golovost 90.0000 % + 4.0 b.), pokracuje se dalsi soutezi')), 'log: duvod preskoceni souteze');
    ok(r6.overScore.skipped === 1 && r6.overScore.picked === 6 && s6.fb.paths.includes('/fixtures?league=70&season=2026'), 'OVER SCORE: dalsi soutez se hodnoti az po preskoceni');
    const s3 = setup();
    await run(ranking, fixtures, odds, { scorer: s3.scorer, guard: c => (c.sport === 'football' && c.id === 2 ? 'duplicita' : null) });
    ok(!s3.fb.paths.includes('/fixtures/headtohead?h2h=23-24') && s3.fb.paths.includes('/fixtures/headtohead?h2h=21-22') && s3.hk.paths.length === 7, 'OVER SCORE: dedup (guard) pred hodnocenim - zablokovany kandidat se nehodnoti');
    // limit zeme se uplatni pred hodnocenim
    const s4 = setup();
    const rc = [R('football', 80, 75, 100, 'Spain'), R('hockey', 81, 74, 100, 'Spain'), R('football', 10, 70, 100, 'Spain')];
    const fc = [fx('football', 80, 80, { ...t(91, 92, 3), country: 'Spain' }), fx('hockey', 81, 81, { ...t(93, 94, 3), country: 'Spain' }),
        fx('football', 1, 10, { ...t(21, 22, 3), country: 'Spain' }), fx('football', 2, 10, { ...t(23, 24, 4), country: 'Spain' })];
    const r4 = await run(rc, fc, { ...odds, 'football:80': GOOD, 'hockey:81': GOOD }, { scorer: s4.scorer });
    ok(ids(r4) === 'football:80,hockey:81' && r4.stats['limit zeme'] === 1 && !s4.fb.paths.some(p => p.includes('league=10')), 'OVER SCORE: soutez nad limitem 2 zapasu ze zeme se nehodnoti');
    // chybejici scorer = chyba programu
    await rejects(selectMixed({ ranking: buildCombinedRanking(ranking), fixtures, fetchOdds: mockOdds(odds), nowMs: NOW }), 'OVER SCORE: selectMixed bez scorer -> chyba');

    // shoda skore: vyssi NEZAOKROUHLENY median, pak drivejsi vykop, pak nizsi ID
    const tie = [R('football', 10, 90, 100)];
    const n = passingScorer();
    const rt = await run(tie, [fx('football', 1, 10, { kickoff: at(3) }), fx('football', 2, 10, { kickoff: at(4) })], { 'football:1': [2.096, 2.096, 2.096], 'football:2': [2.104, 2.104, 2.104] }, { scorer: n });
    ok(rt.picks[0].id === 2 && rt.picks[0].odds === '2.10', 'shoda: oba 2.10 po zaokrouhleni -> vyssi nezaokrouhleny median 2.104');
    ok(n.calls.join() === 'football:10=1/2', 'shoda: scorer volan jednou pro oba kandidaty');
    const rk = await run(tie, [fx('football', 3, 10, { kickoff: at(5) }), fx('football', 4, 10, { kickoff: at(4) })], { 'football:3': GOOD, 'football:4': GOOD });
    ok(rk.picks[0].id === 4, 'shoda: stejny median -> drivejsi vykop');
    const ri = await run(tie, [fx('football', 6, 10, { kickoff: at(4) }), fx('football', 5, 10, { kickoff: at(4) })], { 'football:5': GOOD, 'football:6': GOOD });
    ok(ri.picks[0].id === 5, 'shoda: stejny median i vykop -> nizsi ID');

    // chybejici historie (prazdna odpoved) = neutralni skore = golovost souteze < hranice; technicka chyba / neplatna odpoved = vyjimka
    const s5 = setup([], []), lines5 = [];
    const r5 = await run(ranking, fixtures, odds, { scorer: s5.scorer, log: l => lines5.push(l) });
    ok(r5.picks.length === 0 && !r5.ok && r5.overScore.leagues === 7 && r5.overScore.skipped === 7, 'chybejici data: neutralni skore pod hranici -> vsechny souteze preskoceny, bez uvolneni podminek');
    ok(s5.fb.paths.includes('/fixtures?league=10&season=2025') && s5.fb.paths.includes('/fixtures?league=70&season=2026'), 'chybejici data: predchozi sezona stejne souteze; prochazi se cely zebricek');
    ok(lines5.some(l => /H1 - A1 \| median 1\.9 \| M1 doma\/venku 90\.00 \(0\+0\) .*\| M5 H2H 90\.00 \(0\/5\) \| OVER SCORE 90\.0000 \| rozdil vs golovost [+-]0\.0000 b\. \| SKIP \| nevybran/.test(l)), 'log: neutralni kandidat = golovost souteze, SKIP');
    await rejects(run(ranking, fixtures, odds, { scorer: setup([['/fixtures/headtohead', new Error('football /fixtures/headtohead: HTTP 500 (po 3 pokusech)')]]).scorer }), 'OVER SCORE: technicka chyba H2H -> vyjimka (ne 0 %)');
    await rejects(run(ranking, fixtures, odds, { scorer: setup([['/fixtures?league=10', () => null]]).scorer }), 'OVER SCORE: neplatna odpoved historie -> vyjimka');
    const capped = setup();
    const capScorer = createScorer({ fb: capped.fb, hk: capped.hk, nowMs: NOW, maxRequests: 2 });
    let capErr = '';
    try { await run(ranking, fixtures, odds, { scorer: capScorer }); } catch (e) { capErr = e.message; }
    ok(/limit 2 pozadavku/.test(capErr) && capped.fb.paths.length === 2, 'OVER SCORE: pojistka max. pozadavku na historii');
    ok(ACCA.overScoreMaxRequests === 500, 'OVER SCORE: vychozi pojistka 500 pozadavku na sport a beh (fotbal i hokej)');

    // cely beh generateMixedHot: endpointy historie se spravnym klicem, cache dvojic, pocitadla, souhrn v logu
    const urls = [], logs = [];
    const headers = { get: k => ({ 'x-ratelimit-requests-remaining': '7000', 'x-ratelimit-requests-limit': '7500' })[k.toLowerCase()] ?? null };
    const jsonRes = data => ({ ok: true, status: 200, headers, json: async () => data });
    const aihl = [...teamHist(hgame, 64, 11, 12, HK_OVER), ...teamHist(hgame, 64, 13, 14, HK_UNDER)];
    const macau = [...teamHist(ffix, 969, 21, 22, FB_OVER), ...teamHist(ffix, 969, 23, 24, FB_UNDER)];
    const fetchImpl = async (url, opts) => {
        urls.push(url + ' key=' + opts.headers['x-apisports-key']);
        const r = response => jsonRes({ errors: [], response });
        if (url.includes('/games?date=2026-12-19')) return r([11, 13].map((h, i) => ({ id: 1 + i, date: '2026-12-19T19:00:00+01:00', status: { short: 'NS' }, league: { id: 64, name: 'AIHL', season: 2026 },
            country: { name: 'Australia' }, teams: { home: { id: h, name: 'H' + h }, away: { id: h + 1, name: 'A' + h } } })));
        if (url.includes('/games?league=64&season=2026')) return r(aihl);
        if (url.includes('/fixtures?league=969&season=2026')) return r(macau);
        if (url.includes('hockey') && url.includes('/odds?game=1&')) return r(resp(52, 'Over 5.5', [2.0, 2.0, 2.0]));
        if (url.includes('hockey') && url.includes('/odds?game=2&')) return r(resp(52, 'Over 5.5', [2.5, 2.5, 2.5]));
        if (url.includes('football') && url.includes('/odds?fixture=5&')) return r(resp(5, 'Over 2.5', [1.9, 1.9, 1.9]));
        if (url.includes('football') && url.includes('/odds?fixture=6&')) return r(resp(5, 'Over 2.5', [2.4, 2.4, 2.4]));
        return r([]);
    };
    const ffx = (id, h) => ({ fixture: { id, date: '2026-12-19T20:00:00+01:00', status: { short: 'NS' } }, league: { id: 969, name: 'Primeira Divisao', country: 'Macau', round: 'Regular Season - 3', season: 2026 },
        teams: { home: { id: h, name: 'H' + h }, away: { id: h + 1, name: 'A' + h } } });
    const g = await generateMixedHot({ footballFixtures: [ffx(5, 21), ffx(6, 23)], nowMs: NOW, footballKey: 'FK', hockeyKey: 'HK', groupFn: balanceGroups, fetchImpl, sleepFn: async () => {},
        log: l => logs.push(l), baseDir: new URL('.', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1') });
    const hist = urls.filter(u => /league=|h2h/.test(u));
    ok(JSON.stringify(hist) === JSON.stringify([
        'https://v1.hockey.api-sports.io/games?league=64&season=2026 key=HK', 'https://v1.hockey.api-sports.io/games/h2h?h2h=11-12 key=HK', 'https://v1.hockey.api-sports.io/games/h2h?h2h=13-14 key=HK',
        'https://v3.football.api-sports.io/fixtures?league=969&season=2026 key=FK', 'https://v3.football.api-sports.io/fixtures/headtohead?h2h=21-22 key=FK', 'https://v3.football.api-sports.io/fixtures/headtohead?h2h=23-24 key=FK']),
        'API OVER SCORE: endpointy historie a H2H se spravnym klicem sportu');
    ok(g.picks.map(p => p.sport + ':' + p.id).join() === 'hockey:1,football:5' && !g.ok && g.output === null, 'API OVER SCORE: vybran golovejsi par nad hranici (AIHL 92.21 % i Macau 87.78 %), neuplny tiket se nepublikuje');
    ok(g.overScoreRequests.football === 3 && g.overScoreRequests.hockey === 3 && g.requests.football === 5, 'API OVER SCORE: pozadavky na historii zapocteny do pocitadla API');
    ok(logs.includes('OVER SCORE souhrn: hodnocenych soutezi 2 | hodnocenych kandidatu 4 (PASS 2, SKIP 2) | preskocenych soutezi 0 | vybranych zapasu 2 | dodatecnych API pozadavku na OVER SCORE 6 (fotbal 3, hokej 3)'), 'log: souhrn OVER SCORE na konci behu');
    // souhrn se vypise i pri technicke chybe
    const elogs = [];
    await rejects(generateMixedHot({ footballFixtures: [ffx(5, 21), ffx(6, 23)], nowMs: NOW, footballKey: 'FK', hockeyKey: 'HK', groupFn: balanceGroups, sleepFn: async () => {},
        fetchImpl: async (url, opts) => (url.includes('/games/h2h') ? jsonRes({ errors: { requests: 'limit' } }) : fetchImpl(url, opts)), log: l => elogs.push(l),
        baseDir: new URL('.', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1') }), 'API OVER SCORE: chyba/limit API pri historii -> vyjimka');
    ok(elogs.some(l => l.startsWith('OVER SCORE souhrn: hodnocenych soutezi 0')), 'log: souhrn i pri technicke chybe');
}

console.log('\ntest-acca-hot: ' + pass + ' passed, ' + fail + ' failed');
if (fail) process.exit(1);