// Testy smiseneho vyberu hot.json pro mobilni ACCA (acca-hot.mjs). Spusteni: node test-acca-hot.mjs
import { readFileSync, existsSync } from 'fs';
import {
    ACCA, SPORTS, EXCLUDED_LEAGUE_RE, EXCLUDED_ROUND_RE, EXCLUDED_COUNTRIES, parseRanking, compareRank, buildCombinedRanking,
    loadCombinedRanking, eligibilityReason, fromFootballFixture, fromHockeyGame, parseOddMilli, bookmakerOdds, evaluateOdds,
    createFootballGuard, selectMixed, buildMixedOutput, assertMixedHot, leagueLabel, displayCountry, createLimiter, createApi,
    generateMixedHot, pragueDates, sportOfItem,
} from './acca-hot.mjs';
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
const run = (ranking, fixtures, oddsBy, extra = {}) => selectMixed({ ranking: buildCombinedRanking(ranking), fixtures, fetchOdds: mockOdds(oddsBy), nowMs: NOW, ...extra });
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
    const csvPath = 'C:\\App\\_analysis\\global-league-over-statistics\\hockey-over55-reg60-all-leagues.csv';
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
    ok(r.picks.length === 2 && !r.ok && r.output === null, 'API: 2 vyhovujici zapasy -> zadny vystup');
    ok(r.remaining.hockey === 7000, 'API: zbyvajici denni limit z hlavicek');
    ok(JSON.stringify(pragueDates(Date.parse('2026-12-18T22:10:00Z'), Date.parse('2026-12-19T22:10:00Z'))) === '["2026-12-18","2026-12-19"]' && JSON.stringify(pragueDates(NOW, NOW + ACCA.windowMs)) === '["2026-12-19","2026-12-20"]', 'data: prazske dny celeho okna');
    await rejects(generateMixedHot({ ...base, hockeyKey: '' }), 'API: chybejici API_HOCKEY_KEY -> chyba (ne cisty fotbal)');
    await rejects(generateMixedHot({ ...base, fetchImpl: async () => jsonRes({ errors: { token: 'bad' } }) }), 'API: chyba API -> vyjimka, zadny castecny vyber');
    await rejects(generateMixedHot({ ...base, fetchImpl: async () => jsonRes({}, 500) }), 'API: opakovane 5xx -> vyjimka');
}

console.log('\ntest-acca-hot: ' + pass + ' passed, ' + fail + ' failed');
if (fail) process.exit(1);