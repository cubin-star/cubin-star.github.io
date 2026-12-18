// Rozhodnuti planovaneho / rucniho behu daily-picks.yml podle OVERENEHO stavu dnesnich vystupu.
// Rezimy: full (kompletni generovani), hot-only (jen hot.json / hot-football.json + best.json),
// skip (nic delat), blocked (nejasny stav - nic neprepisovat).
// Pouziti v GitHub Actions: KIND=main|backup|manual MANUAL_MODE=full|hot-only FORCE=true|false node backup-plan.mjs
import { execFileSync } from 'child_process';
import { readFileSync, existsSync, appendFileSync } from 'fs';
import { pragueDate } from './engine-picks.mjs';

// Soubory ranniho behu, ktere urcuji, zda "ostatni" denni vystupy uz byly publikovany.
export const DAILY_FILES = ['react1.json', 'react2.json', 'react3.json', 'tips-kombik.json'];
// ACCA a QUAD 4 - po publikaci se uz nikdy neprepisuji.
export const PROTECTED_FILES = ['react2.json', 'react3.json'];
export const HOT_ONLY_FILES = ['hot.json', 'hot-football.json', 'best.json'];
// hot.json = mobilni ACCA (smiseny fotbal + hokej), hot-football.json = THE OVER 6.
// best.json vznika z hot-football.json, proto se zapisuje vzdy jen spolu s nim.
export const HOT_FILES = ['hot.json', 'hot-football.json'];
const targetsOf = files => files.flatMap(f => f === 'hot-football.json' ? ['hot-football.json', 'best.json'] : [f]);
export const HOT_COUNT = 6;
// Generator bere zapasy od okamziku startu do +24 h. Commit vznika az po
// generovani (cekani na ENGINE, API), proto se start odhaduje commit - MAX_RUN.
export const WINDOW_MS = 24 * 3600e3;
export const MAX_RUN_MS = 6 * 3600e3; // limit jobu GitHub Actions
// Vykop musi mit explicitni casovou zonu (Z nebo +hh:mm) - jinak nelze urcit okamzik.
const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;

// Obsah je dnesni, kdyz:
//  - commit souboru probehl dnes (Europe/Prague, vcetne DST pres Intl),
//  - je to neprazdne pole a kazda polozka ma match, tip a vykop s casovou zonou,
//  - vsechny vykopy padaji do realneho okna generatoru [commit - MAX_RUN, commit + 24 h].
// Cokoli neurciteho vraci false (vede na BLOCKED / HOT ONLY, nikdy na falesny dnesni stav).
export function isTodayContent(items, today, commitTime) {
    const c = typeof commitTime === 'string' ? Date.parse(commitTime) : NaN;
    if (!Number.isFinite(c) || pragueDate(new Date(c)) !== today) return false;
    if (!Array.isArray(items) || items.length === 0) return false;
    return items.every(m => {
        if (!m || typeof m !== 'object' || !m.match || !m.tip) return false;
        if (typeof m.kickoff !== 'string' || !ISO_TZ_RE.test(m.kickoff)) return false;
        const t = Date.parse(m.kickoff);
        return Number.isFinite(t) && t >= c - MAX_RUN_MS && t <= c + WINDOW_MS;
    });
}

// state: { [file]: { commitTime: ISO|null, items: array|null } }
// opts: { manualMode: 'full'|'hot-only', force: boolean }
export function decideRun({ kind, today, state, manualMode = 'full', force = false }) {
    const fresh = f => isTodayContent(state[f]?.items, today, state[f]?.commitTime);
    const committedToday = f => { const t = Date.parse(state[f]?.commitTime); return Number.isFinite(t) && pragueDate(new Date(t)) === today; };
    // Hot soubor je dnesni jen s presne 6 zapasy (THE OVER 6 backend i ACCA mobil jinak
    // tiket nezobrazi). Dnesni prazdny hot.json (ACCA bez 6 vyhovujicich zapasu) se
    // tak v zaloznim behu zkusi vybrat znovu - podle stejnych, neuvolnenych pravidel.
    const staleHot = HOT_FILES.filter(f => !(fresh(f) && state[f].items.length === HOT_COUNT));
    const hotFresh = staleHot.length === 0;
    const targets = targetsOf(staleHot);

    if (kind === 'manual') {
        if (manualMode !== 'hot-only') return { mode: 'full', reason: 'rucni spusteni FULL - kompletni generovani (puvodni chovani)' };
        if (hotFresh && !force) return { mode: 'skip', reason: 'rucni HOT ONLY: hot.json i hot-football.json jsou uz dnesni a kompletni - bez potvrzeni force se neprepisuji' };
        if (force) return { mode: 'hot-only', targets: [...HOT_ONLY_FILES], reason: 'rucni HOT ONLY (potvrzeno force - pregenerovani vsech hot souboru)' };
        return { mode: 'hot-only', targets, reason: 'rucni HOT ONLY: ' + staleHot.join(', ') };
    }
    const dailyFresh = DAILY_FILES.filter(fresh);
    const dailyTouched = DAILY_FILES.filter(committedToday);
    const protectedFresh = PROTECTED_FILES.every(fresh);

    if (hotFresh && dailyFresh.length === DAILY_FILES.length)
        return { mode: 'skip', reason: 'dnesni vystupy vcetne hot.json a hot-football.json jsou publikovane' };
    if (protectedFresh && dailyFresh.length === DAILY_FILES.length && !hotFresh)
        return { mode: 'hot-only', targets, reason: 'ostatni dnesni soubory publikovane, neni dnesni/kompletni: ' + staleHot.join(', ') };
    const hotTouched = HOT_FILES.filter(committedToday);
    if (dailyTouched.length === 0 && hotTouched.length === 0)
        return { mode: 'full', reason: 'dnes jeste neprobehlo zadne generovani' };
    return {
        mode: 'blocked',
        reason: 'nejednoznacny stav dnesnich vystupu (commit dnes: ' + [...dailyTouched, ...hotTouched].join(', ')
            + '; overeny dnesni obsah: ' + [...dailyFresh, ...HOT_FILES.filter(f => !staleHot.includes(f))].join(', ') + ') - nic se neprepisuje',
    };
}

// Kontrola pred commitem v rezimu hot-only: zmenene smi byt jen cilove hot soubory,
// best.json nikdy bez hot-football.json (neuspesny vyber nesmi publikovat osamely
// best.json), hot-football.json jen s 6 zapasy, hot.json s 6 zapasy nebo prazdny
// (ACCA bez 6 vyhovujicich zapasu). items: { [soubor]: obsah }.
export function assertHotOnlyChanges(changedFiles, items, targets = HOT_ONLY_FILES) {
    const files = changedFiles.filter(Boolean);
    const allowed = HOT_ONLY_FILES.filter(f => targets.includes(f));
    const bad = files.filter(f => !allowed.includes(f));
    if (bad.length) throw new Error('HOT ONLY: zmenene nepovolene soubory: ' + bad.join(', '));
    if (files.length === 0) return;
    if (files.includes('best.json') && !files.includes('hot-football.json')) throw new Error('HOT ONLY: best.json zmenen bez hot-football.json');
    const n = f => Array.isArray(items?.[f]) ? items[f].length : -1;
    if (files.includes('hot-football.json') && n('hot-football.json') !== HOT_COUNT) throw new Error('HOT ONLY: hot-football.json nema ' + HOT_COUNT + ' zapasu');
    if (files.includes('hot.json') && n('hot.json') !== HOT_COUNT && n('hot.json') !== 0) throw new Error('HOT ONLY: hot.json nema ' + HOT_COUNT + ' zapasu ani neni prazdny');
}
export function parseTargets(value) {
    const t = String(value || '').split(',').map(x => x.trim()).filter(f => HOT_ONLY_FILES.includes(f));
    return t.length ? t : [...HOT_ONLY_FILES];
}

function gitCommitTime(file) {
    try { return execFileSync('git', ['log', '-1', '--format=%cI', 'HEAD', '--', file], { encoding: 'utf-8' }).trim() || null; } catch { return null; }
}
function readItems(file) {
    try { return existsSync(file) ? JSON.parse(readFileSync(file, 'utf-8')) : null; } catch { return null; }
}

if (process.argv[1] && process.argv[1].endsWith('backup-plan.mjs')) {
    if (process.argv[2] === '--assert-hot-only') {
        const changed = execFileSync('git', ['diff', '--cached', '--name-only'], { encoding: 'utf-8' }).split('\n').map(s => s.trim()).filter(Boolean);
        const items = Object.fromEntries(HOT_FILES.map(f => [f, readItems(f)]));
        try { assertHotOnlyChanges(changed, items, parseTargets(process.env.HOT_TARGETS)); console.log('HOT ONLY: staged ' + (changed.join(', ') || 'nic')); }
        catch (e) { console.log('::error title=HOT ONLY::' + e.message); process.exit(1); }
    } else {
        const today = pragueDate(new Date());
        const state = {};
        for (const f of [...HOT_FILES, ...DAILY_FILES]) state[f] = { commitTime: gitCommitTime(f), items: readItems(f) };
        const d = decideRun({ kind: process.env.KIND || 'main', today, state, manualMode: process.env.MANUAL_MODE || 'full', force: process.env.FORCE === 'true' });
        console.log('Rezim behu: ' + d.mode + (d.targets ? ' [' + d.targets.join(', ') + ']' : '') + ' (' + d.reason + ')');
        for (const f of Object.keys(state)) console.log('   ' + f + ': commit ' + (state[f].commitTime || '-') + ', dnesni obsah ' + isTodayContent(state[f].items, today, state[f].commitTime));
        if (d.mode === 'blocked') {
            console.log('::warning title=Denni vyber - nejasny stav::' + d.reason
                + '. Bezpecny postup: zkontrolujte react2/react3/hot.json/hot-football.json v origin/main; je-li ACCA/QUAD 4 dnesni, spustte workflow rucne s rezimem hot-only, jinak rucne FULL.');
        }
        if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, 'mode=' + d.mode + '\n' + 'targets=' + (d.targets || []).join(',') + '\n');
    }
}
