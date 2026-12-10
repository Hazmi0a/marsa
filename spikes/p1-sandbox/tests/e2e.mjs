// Project Marsa P1 spike: browser checks for the access ticket (HD-03) and
// the storage script (HD-04) against the synthetic test apps.
//
//   node tests/e2e.mjs                       # every browser Playwright can launch
//   BROWSERS=chromium,firefox,webkit,msedge node tests/e2e.mjs
//
// Writes results/<browser>.json and prints a pass/fail table.
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

const require = createRequire(import.meta.url);
const pw = require('playwright');

const APPS = process.env.APPS_ORIGIN || 'http://apps.localhost:8080';
const PORTAL = process.env.PORTAL_ORIGIN || 'http://portal.localhost:8080';
const ACCESS_LOG = process.env.ACCESS_LOG || '';
const OUT = path.join(path.dirname(new URL(import.meta.url).pathname), '..', 'results');
const IDS = { dash: 'dash7k2m9q', quest: 'quest4n8w2', multi: 'multi3p6r1', probe: 'probe5s1lf', check: 'check8x3v7' };
const LAUNCH = {
  chromium: () => pw.chromium.launch(),
  chrome: () => pw.chromium.launch({ channel: 'chrome' }),
  msedge: () => pw.chromium.launch({ channel: 'msedge' }),
  firefox: () => pw.firefox.launch(),
  webkit: () => pw.webkit.launch(),
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ticketOf = (url) => (url.match(/\/t\/([^/]+)\//) || [])[1];

async function signIn(ctx, user) {
  const p = await ctx.newPage();
  await p.goto(`${APPS}/_sso/login?as_=${user}&next=/`);
  await p.close();
}

async function open(ctx, user, id, sub = '') {
  const page = await ctx.newPage();
  page.__console = [];
  page.on('console', (m) => page.__console.push(m.text()));
  page.on('dialog', (d) => { page.__dialogs = (page.__dialogs || 0) + 1; d.accept(); });
  await page.goto(`${APPS}/a/${id}/${sub ? '?next=/' + sub : ''}`);
  await page.waitForLoadState('load');
  await sleep(400);
  return page;
}

async function runBrowser(name) {
  const results = [];
  const check = (id, title, ok, note = '') => results.push({ id, title, ok: ok === null ? null : !!ok, note: String(note).slice(0, 300) });
  let browser;
  try { browser = await LAUNCH[name](); } catch (e) { return { name, skipped: String(e.message).split('\n')[0] }; }
  const version = browser.version();
  const mk = async (user) => {
    const ctx = await browser.newContext({ acceptDownloads: true });
    await signIn(ctx, user);
    return ctx;
  };
  const alice = await mk('alice'), carol = await mk('carol'), bob = await mk('bob'), dave = await mk('dave');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'marsa-e2e-'));

  try {
    // ---------------- Spike: access ticket ----------------
    const anon = await browser.newContext();
    const ap = await anon.newPage();
    await ap.goto(`${APPS}/a/${IDS.dash}/`);
    check('T01', 'Open without sign-in goes to sign-in', ap.url().includes('/_sso/login'), ap.url().replace(/t\/[^/]+/, 't/***'));
    await anon.close();

    const dp = await dave.newPage();
    const resp = await dp.goto(`${APPS}/a/${IDS.dash}/`);
    check('T02', 'User not on viewer list is refused (403, request access)', resp.status() === 403, resp.status());
    await dp.close();

    const d1 = await open(alice, 'alice', IDS.dash);
    const t1 = ticketOf(d1.url());
    check('T03', 'Open redirects into /a/<id>/t/<ticket>/', !!t1, d1.url().replace(t1 || '#', '***'));
    const mainResp = await alice.request.get(d1.url());
    const csp = mainResp.headers()['content-security-policy'] || '';
    check('T04', 'Served page carries enforced CSP sandbox without allow-same-origin',
      csp.startsWith('sandbox ') && !csp.includes('allow-same-origin') && csp.includes('allow-top-navigation-to-custom-protocols'), csp.slice(0, 120));
    const R = await d1.evaluate(() => window.__app);
    check('T05', 'Page runs with an opaque origin', R.origin === 'null', `self.origin=${R.origin}`);
    check('T06', 'App files load through the ticket (page, inline script, data: image)',
      await d1.evaluate(() => document.getElementById('logo').naturalWidth === 1) && R.errors.length === 0, JSON.stringify(R.errors));

    const bad = await alice.request.get(`${APPS}/a/${IDS.dash}/t/${t1.slice(0, -3)}xyz/index.html`, { maxRedirects: 0, headers: { 'Sec-Fetch-Dest': 'script' } });
    check('T07', 'Tampered ticket is refused for a file (401)', bad.status() === 401, bad.status());
    const cross = await alice.request.get(`${APPS}/a/${IDS.multi}/t/${t1}/css/style.css`, { maxRedirects: 0, headers: { 'Sec-Fetch-Dest': 'style' } });
    check('T08', 'Ticket for app A is refused on app B (401)', cross.status() === 401, cross.status());
    const crossApi = await alice.request.get(`${APPS}/a/${IDS.quest}/t/${t1}/_marsa/api/items`);
    check('T09', 'Ticket for app A cannot read app B\'s store (401)', crossApi.status() === 401, crossApi.status());

    const exp = await (await alice.request.get(`${PORTAL}/_test/expired-ticket?app_id=${IDS.multi}&user=alice`)).json();
    const ep = await alice.newPage();
    await ep.goto(`${APPS}/a/${IDS.multi}/t/${exp.ticket}/page2.html`);
    await ep.waitForLoadState('load');
    const t2 = ticketOf(ep.url());
    check('T10', 'Reload with an expired ticket re-checks access and lands on the same page with a new ticket',
      t2 && t2 !== exp.ticket && ep.url().endsWith('/page2.html'), ep.url().replace(t2 || '#', '***'));
    const expSub = await alice.request.get(`${APPS}/a/${IDS.multi}/t/${exp.ticket}/css/style.css`, { maxRedirects: 0, headers: { 'Sec-Fetch-Dest': 'style' } });
    check('T11', 'Expired ticket on a sub-resource is refused (401)', expSub.status() === 401, expSub.status());
    await ep.close();

    // Storage call from the sandboxed page: origin, cookies, ticket rotation.
    await sleep(1100); // so the renewed ticket differs from the one issued at open
    const batchWait = d1.waitForResponse((r) => r.url().includes('/_marsa/api/batch'), { timeout: 5000 }).catch(() => null);
    await d1.click('#theme');
    const br = await batchWait;
    let bj = {};
    if (br) bj = await br.json().catch(() => ({}));
    check('T12', 'Store write from the sandboxed page reaches the API (CORS, text/plain, no preflight)', br && br.ok(), br ? br.status() : 'no request');
    check('T13', 'Store calls arrive with Origin: null and no cookie (ticket is the only credential)',
      bj.origin === 'null' && bj.cookieSeen === false, `origin=${bj.origin} cookieSeen=${bj.cookieSeen}`);
    await sleep(200);
    const diag = await d1.evaluate(() => window.marsa._diag);
    const t3 = ticketOf(d1.url());
    check('T14', 'Renewed ticket replaces the one in the page URL (history.replaceState)', diag.replaceState === 'ok' && t3 !== t1, diag.replaceState);
    await d1.reload(); await sleep(300);
    check('T15', 'Reload after rotation works and keeps the data', (await d1.evaluate(() => localStorage.theme)) === 'dark');

    // Outside calls, referrer, portal.
    const R2 = await d1.evaluate(() => window.__app);
    check('T16', 'Allowlisted outside API works (connect-src allowlist)', R2.fx && R2.fx.SAR_per_USD === 3.75, JSON.stringify(R2.fx));
    check('T17', 'No Referer (so no ticket) is sent to outside hosts', R2.fx && R2.fx.referer === '', `referer="${R2.fx && R2.fx.referer}"`);
    check('T18', 'Host not on the allowlist is blocked', R2.blocked === 'blocked', R2.blocked);
    check('T19', 'Portal is not reachable from an app', R2.portal === 'blocked', R2.portal);
    const fontColor = await d1.evaluate(() => getComputedStyle(document.querySelector('.marsa-font-probe')).color);
    check('T20', 'Allowlisted web-font stylesheet loads (style-src allowlist)', fontColor === 'rgb(1, 2, 3)', fontColor);
    const otherApp = await d1.evaluate(async (u) => { try { await fetch(u); return 'reached'; } catch (e) { return 'blocked'; } },
      `${APPS}/a/${IDS.quest}/t/${ticketOf(d1.url())}/_marsa/api/items`);
    check('T21', 'An app cannot even call another app\'s path (connect-src is the app\'s own path)', otherApp === 'blocked', otherApp);

    if (ACCESS_LOG && fs.existsSync(ACCESS_LOG)) {
      const log = [ACCESS_LOG, process.env.API_LOG].filter((f) => f && fs.existsSync(f)).map((f) => fs.readFileSync(f, 'utf8')).join('\n');
      const leaked = [t1, t2, t3].filter((t) => t && log.includes(t));
      check('T22', 'Tickets are masked in the gateway and API logs', leaked.length === 0 && log.includes('/t/***/'), `${leaked.length} leaked`);
    } else check('T22', 'Tickets are masked in the gateway and API logs', null, 'ACCESS_LOG not set');

    // CSP 'self' probe.
    const pp = await open(alice, 'alice', IDS.probe);
    await sleep(300);
    const P = await pp.evaluate(() => window.__app);
    check('T23', "Info: does CSP 'self' match in an opaque-origin page?", null,
      `img=${P.img} script=${P.script || 'blocked'} fetch=${P.fetch} violations=${P.violations.length}`);
    await pp.close();

    // Self-check page (the one to open by hand in real browsers).
    const sc = await open(alice, 'alice', IDS.check);
    await sc.waitForFunction(() => window.__done, null, { timeout: 8000 }).catch(() => {});
    const S = await sc.evaluate(() => window.__app);
    const scFail = S.filter((x) => x.res === 'FAIL');
    check('T24', 'Self-check page: all in-page checks pass', scFail.length === 0 && S.length > 10, scFail.map((x) => x.name + ': ' + x.detail).join(' | ') || `${S.length} rows`);
    await sc.close();

    // ---------------- Spike: storage script ----------------
    check('T30', 'localStorage replaced by the storage script', diag.installed.localStorage === 'ok', diag.installed.localStorage);
    check('T31', 'sessionStorage replaced (page memory, per tab)', diag.installed.sessionStorage === 'ok' && R.session === 'open', diag.installed.sessionStorage);
    check('T32', 'Storage behaves like Storage (instanceof, keys, property access)',
      R.storageIsStorage && R.keys.includes('dash.opens') && R.keys.includes('dash.lastOpen'), JSON.stringify({ inst: R.storageIsStorage, keys: R.keys }));
    const api = await d1.evaluate(() => {
      localStorage.clear();
      localStorage.a = '1'; localStorage.setItem('b', 2);
      const out = { len: localStorage.length, k0: localStorage.key(0), b: localStorage.getItem('b'), missing: localStorage.getItem('zz'), dot: localStorage.zz };
      const forin = []; for (const k in localStorage) if (Object.prototype.hasOwnProperty.call(localStorage, k)) forin.push(k);
      out.forin = forin.join(',');
      delete localStorage.a; out.afterDelete = localStorage.length; out.inOp = 'b' in localStorage;
      out.json = JSON.stringify(localStorage);
      return out;
    });
    check('T33', 'Storage API details (length, key, getItem null, for-in, delete, in, JSON.stringify)',
      api.len === 2 && api.k0 === 'a' && api.b === '2' && api.missing === null && api.dot === undefined && api.forin === 'a,b' && api.afterDelete === 1 && api.inOp && api.json === '{"b":"2"}', JSON.stringify(api));
    const quota = await d1.evaluate(() => { try { localStorage.setItem('big', 'x'.repeat(6 * 1024 * 1024)); return 'stored'; } catch (e) { return e.name; } });
    check('T34', 'Over-quota write throws QuotaExceededError like a browser', quota === 'QuotaExceededError', quota);
    await d1.evaluate(() => { localStorage.theme = 'dark'; localStorage.setItem('dash.settings', JSON.stringify({ currency: 'SAR' })); });
    await d1.evaluate(() => window.marsa.store.flush());
    check('T35', 'IndexedDB hidden, app takes its fallback', R.idb === 'fallback', `${R.idb} / ${diag.installed.indexedDB}`);
    const chooser = d1.waitForEvent('filechooser', { timeout: 3000 }).catch(() => null);
    await d1.click('#pick');
    const fc = await chooser;
    const pick = await d1.evaluate(() => window.__app.pick);
    check('T36', 'File System Access hidden, app falls back to the normal file picker', pick === 'fallback' && !!fc, `${pick} / ${diag.installed.showOpenFilePicker}`);
    const csvPath = path.join(tmp, 'in.csv'); fs.writeFileSync(csvPath, 'team,closed\nA,1\nB,2\n');
    if (fc) await fc.setFiles(csvPath); else await d1.setInputFiles('#file', csvPath);
    await sleep(300);
    check('T37', 'In-browser file import works (FileReader / File.text)', (await d1.evaluate(() => window.__app.imported)) === 4);
    check('T38', 'document.cookie works in page memory instead of throwing', R.cookie === 'remember=1', R.cookie);
    const dl = d1.waitForEvent('download', { timeout: 3000 }).catch(() => null);
    await d1.click('#csv');
    const d = await dl;
    check('T39', 'Downloads work (blob + a[download], allow-downloads)', d && d.suggestedFilename() === 'kpi.csv', d ? d.suggestedFilename() : 'no download');
    await d1.evaluate(() => { window.confirm('x'); });
    check('T40', 'Modal dialogs work (allow-modals)', d1.__dialogs >= 1, d1.__dialogs);
    await d1.evaluate(() => window.print());
    const ignored = d1.__console.filter((m) => /ignored call to|sandbox/i.test(m));
    check('T41', 'print() is not blocked by the sandbox', ignored.length === 0, ignored.join(' | ') || 'no sandbox console messages');
    await d1.evaluate(() => window.marsa.store.flush());
    await sleep(300);

    // Shared scope: carol (editor) sees alice's data on next open.
    const c1 = await open(carol, 'carol', IDS.dash);
    check('T42', 'Shared scope: another viewer sees the data on next open', (await c1.evaluate(() => localStorage.theme)) === 'dark');
    // Read-only viewer.
    const b1 = await open(bob, 'bob', IDS.dash);
    const bobRun = await b1.evaluate(() => { try { localStorage.theme = 'light'; localStorage.setItem('x', '1'); return { ok: true, theme: localStorage.theme, can: window.marsa.canWrite }; } catch (e) { return { ok: false, e: e.name }; } });
    await sleep(300);
    const b2 = await open(bob, 'bob', IDS.dash);
    const after = await b2.evaluate(() => localStorage.theme);
    const auditRows = await (await alice.request.get(`${PORTAL}/_test/audit`)).json();
    const refused = auditRows.filter((r) => r.who === 'bob' && r.app === IDS.dash && r.event === 'write_refused').length;
    check('T43', 'Read-only viewer: writes stay in page memory, no error, nothing saved',
      bobRun.ok && bobRun.theme === 'light' && bobRun.can === false && after === 'dark', JSON.stringify({ ...bobRun, afterReopen: after }));
    check('T44', 'Read-only viewer: first refused write logged once per page', refused >= 1 && refused <= 2, `${refused} log rows for 2 page opens`);
    await Promise.all([c1.close(), b1.close(), b2.close(), d1.close()]);

    // Per-viewer scope (questionnaire).
    const qa = await open(alice, 'alice', IDS.quest);
    await qa.fill('#who', 'Alice'); await qa.click('#saveBtn'); await qa.evaluate(() => window.marsa.store.flush());
    const qc = await open(carol, 'carol', IDS.quest);
    const carolBefore = await qc.evaluate(() => Object.keys(window.__app.state.responses));
    await qc.fill('#who', 'Carol'); await qc.click('#saveBtn'); await qc.evaluate(() => window.marsa.store.flush());
    await sleep(200);
    const qa2 = await open(alice, 'alice', IDS.quest);
    const aliceAfter = await qa2.evaluate(() => Object.keys(window.__app.state.responses));
    check('T45', 'Per-viewer scope: one-key app keeps each viewer\'s answers separate',
      carolBefore.length === 0 && aliceAfter.join() === 'Alice', `carol saw ${JSON.stringify(carolBefore)}, alice sees ${JSON.stringify(aliceAfter)}`);
    const exportAll = await (await alice.request.get(`${PORTAL}/login?as_=alice`).then(() => alice.request.get(`${PORTAL}/apps/${IDS.quest}/export`))).json();
    check('T46', 'Owner exports all viewers\' data (one entry per viewer)', exportAll.alice && exportAll.carol, Object.keys(exportAll).join(','));
    check('T47', 'AI-runtime storage absent, app falls back to localStorage', (await qa2.evaluate(() => window.__app.usedRuntimeDb)) === false);
    const f1 = path.join(tmp, 'a.json'), f2 = path.join(tmp, 'b.json');
    fs.writeFileSync(f1, JSON.stringify({ responses: { X: { q1: 'Low' } } })); fs.writeFileSync(f2, JSON.stringify({ responses: { Y: { q1: 'High' } } }));
    await qa2.setInputFiles('#imp', [f1, f2]); await sleep(300);
    check('T48', 'Import and merge of several JSON files works', (await qa2.evaluate(() => window.__app.merged)) === 3);
    await qa2.evaluate(() => window.__app && navigator.clipboard ? null : null);
    await qa2.click('#copy'); await sleep(300);
    check('T49', 'Clipboard copy works on a click (legacy copy fallback)', (await qa2.evaluate(() => window.__app.clipboard)) === 'ok', await qa2.evaluate(() => window.__app.clipboard + ' via ' + window.marsa._diag.clipboard));
    const mailHref = await qa2.getAttribute('#mail', 'href');
    let mailNote = 'manual check needed';
    try {
      await qa2.click('#mail', { timeout: 2000 }); await sleep(300);
      const msgs = qa2.__console.filter((m) => /mailto|sandbox|navigation/i.test(m));
      mailNote = msgs.length ? msgs.join(' | ') : `clicked, no sandbox error; page still ${qa2.url().includes('/t/') ? 'on app' : qa2.url()}`;
    } catch (e) { mailNote = 'click failed: ' + e.message.split('\n')[0]; }
    check('T50', 'Info: mailto link (needs a mail client; confirm by hand)', null, `${mailHref} → ${mailNote}`);

    // Self-export -> re-upload keeps one platform script, same link, data kept.
    const sdl = qa2.waitForEvent('download', { timeout: 3000 }).catch(() => null);
    await qa2.click('#selfexport');
    const sd = await sdl;
    let reupload = 'no download';
    if (sd) {
      const p = path.join(tmp, 'self.html'); await sd.saveAs(p);
      const html = fs.readFileSync(p, 'utf8');
      const before = (html.match(/_marsa\/storage\.js/g) || []).length;
      const up = await alice.request.post(`${PORTAL}/upload`, { multipart: { file: { name: 'questionnaire-filled.html', mimeType: 'text/html', buffer: Buffer.from(html) }, app_id: IDS.quest } });
      const qa3 = await open(alice, 'alice', IDS.quest);
      const served = await alice.request.get(qa3.url());
      const after2 = ((await served.text()).match(/_marsa\/storage\.js/g) || []).length;
      const keys = await qa3.evaluate(() => Object.keys(window.__app.state.responses).length);
      reupload = { status: up.status(), scriptInExport: before, scriptServed: after2, responses: keys };
      check('T51', 'Re-upload of a self-exported file: same link, exactly one platform script, data kept',
        up.ok() && after2 === 1 && keys === 3 && ticketOf(qa3.url()), JSON.stringify(reupload));
      await qa3.close();
    } else check('T51', 'Re-upload of a self-exported file', false, reupload);
    await Promise.all([qa.close(), qc.close(), qa2.close()]);

    // Multi-file app.
    const m1 = await open(alice, 'alice', IDS.multi);
    await sleep(400);
    const M = await m1.evaluate(() => window.__app);
    check('T52', 'Relative CSS, JS and fetch keep the ticket and load', M.color === 'rgb(0, 128, 0)' && M.data === 2, JSON.stringify({ color: M.color, data: M.data }));
    check('T53', 'Root-relative link fails as expected (scan flags these)', M.rootRelative !== 200, M.rootRelative);
    check('T54', 'Platform store API (marsa.store get/set/list) works', M.storeApi && M.storeApi.list.length === 2 && (M.storeList || []).includes('multi.obj'), JSON.stringify({ v: M.storeApi, l: M.storeList }));
    await m1.evaluate(() => window.marsa.store.flush());
    await m1.click('#p2'); await m1.waitForLoadState('load'); await sleep(200);
    const P2 = await m1.evaluate(() => window.__app);
    check('T55', 'Link to page 2 keeps the ticket; localStorage shared across pages', ticketOf(m1.url()) && P2.counter === String(M.counter), JSON.stringify(P2));
    check('T56', 'sessionStorage does not survive a page change (page memory; HD-12 note)', null, `page2 sessionStorage=${P2.session}`);
    await m1.goBack(); await m1.click('#p3'); await m1.waitForLoadState('load'); await sleep(200);
    const P3 = await m1.evaluate(() => window.__app);
    check('T57', 'Sub-folder page gets the storage script (../_marsa/storage.js)', P3.marsa === true && P3.counter, JSON.stringify(P3));
    const m2 = await open(alice, 'alice', IDS.multi);
    const tabSession = await m2.evaluate(() => sessionStorage.getItem('multi.tab'));
    check('T58', 'sessionStorage is per tab (new tab starts fresh; app sets its own)', tabSession && tabSession.startsWith('tab-'), tabSession);
    await Promise.all([m1.close(), m2.close()]);
  } catch (e) {
    check('ERR', 'Test run error', false, e.stack);
  } finally {
    await browser.close();
  }
  return { name, version, results };
}

const names = (process.env.BROWSERS || 'chromium,firefox,webkit').split(',').map((s) => s.trim()).filter(Boolean);
fs.mkdirSync(OUT, { recursive: true });
let failed = 0;
for (const n of names) {
  const r = await runBrowser(n);
  if (r.skipped) { console.log(`\n## ${n}: not run (${r.skipped})`); continue; }
  fs.writeFileSync(path.join(OUT, `${n}.json`), JSON.stringify(r, null, 2));
  console.log(`\n## ${n} ${r.version}`);
  for (const x of r.results) {
    const mark = x.ok === null ? 'INFO' : x.ok ? 'PASS' : 'FAIL';
    if (x.ok === false) failed++;
    console.log(`${mark}  ${x.id}  ${x.title}${x.note ? '  — ' + x.note : ''}`);
  }
}
process.exitCode = failed ? 1 : 0;
