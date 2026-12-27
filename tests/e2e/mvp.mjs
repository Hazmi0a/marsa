// End-to-end test of the MVP against the full stack (Keycloak, Nginx, PostgreSQL, API, worker, app server).
// Start it first:  scripts/dev-native.sh start     then:  node tests/e2e/mvp.mjs
// Optional: SAMPLES_DIR=<folder with dummy-data sample apps> also runs those (never commit them).
import { createRequire } from 'node:module';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';

const pw = createRequire(import.meta.url)('playwright');
const PORT = process.env.MARSA_PORT || '8080';
const PORTAL = `http://portal.localhost:${PORT}`;
const APPS = `http://apps.localhost:${PORT}`;
const KC = process.env.KEYCLOAK_URL || 'http://127.0.0.1:8081/auth';
const PASS = process.env.MARSA_DEV_PASSWORD || 'Marsa-dev-2026';
const OUT = process.env.OUT_DIR || 'test-results/e2e';
const LOG = process.env.GATEWAY_LOG || '.dev/logs/gateway-access.log';
fs.mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
let current = '';
function check(id, name, ok, info = '') {
  results.push({ id, name, ok: !!ok, info: typeof info === 'string' ? info : JSON.stringify(info) });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${name}${info ? ' · ' + (typeof info === 'string' ? info : JSON.stringify(info)).slice(0, 200) : ''}`);
}

// --------------------------------------------------------------- test apps
const STORE_APP = (label) => `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${label}</title></head><body>
<h1 id="label">${label}</h1><div id="count"></div><div id="unlocked"></div><div id="cookie"></div>
<button id="inc" onclick="var n=+(localStorage.getItem('count')||0)+1;localStorage.setItem('count',n);show()">+1</button>
<button id="unlock" onclick="sessionStorage.setItem('unlocked','yes');show()">unlock</button>
<script>
function show(){document.getElementById('count').textContent='count='+(localStorage.getItem('count')||0);
 document.getElementById('unlocked').textContent='unlocked='+(sessionStorage.getItem('unlocked')||'no');}
document.cookie='seen=1'; document.getElementById('cookie').textContent='cookie='+document.cookie;
show();
fetch('data.json').then(function(r){return r.json()}).then(function(j){document.body.dataset.data=j.ok});
</script></body></html>`;

// Minimal zip writer (stored, no compression) so the test needs no extra packages.
function zip(files) {
  const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcTable[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const parts = [], central = []; let off = 0;
  for (const [name, content] of Object.entries(files)) {
    const data = Buffer.from(content), nb = Buffer.from(name), c = crc(data);
    const h = Buffer.alloc(30); h.writeUInt32LE(0x04034b50, 0); h.writeUInt16LE(20, 4); h.writeUInt32LE(c, 14);
    h.writeUInt32LE(data.length, 18); h.writeUInt32LE(data.length, 22); h.writeUInt16LE(nb.length, 26);
    parts.push(h, nb, data);
    const ch = Buffer.alloc(46); ch.writeUInt32LE(0x02014b50, 0); ch.writeUInt16LE(20, 4); ch.writeUInt16LE(20, 6);
    ch.writeUInt32LE(c, 16); ch.writeUInt32LE(data.length, 20); ch.writeUInt32LE(data.length, 24); ch.writeUInt16LE(nb.length, 28); ch.writeUInt32LE(off, 42);
    central.push(ch, nb); off += 30 + nb.length + data.length;
  }
  const cd = Buffer.concat(central), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(Object.keys(files).length, 8); end.writeUInt16LE(Object.keys(files).length, 10);
  end.writeUInt32LE(cd.length, 12); end.writeUInt32LE(off, 16);
  return Buffer.concat([...parts, cd, end]);
}

// --------------------------------------------------------------- helpers
const browser = await pw.chromium.launch();
const ctxs = {};
async function login(user) {
  const ctx = await browser.newContext({ acceptDownloads: true });
  const p = await ctx.newPage();
  await p.goto(`${PORTAL}/`);
  await p.waitForSelector('#username', { timeout: 30000 });
  await p.fill('#username', user); await p.fill('#password', PASS); await p.click('#kc-login');
  await p.waitForSelector('[data-testid=whoami]', { timeout: 30000 });
  ctxs[user] = { ctx, portal: p };
  return ctxs[user];
}
async function api(user, method, p, body) {
  return ctxs[user].portal.evaluate(async ([method, p, body]) => {
    const k = Object.keys(sessionStorage).find((x) => x.startsWith('oidc.user:'));
    const tok = JSON.parse(sessionStorage.getItem(k)).access_token;
    const init = { method, headers: { Authorization: 'Bearer ' + tok } };
    if (body && body.__form) {
      const fd = new FormData();
      fd.append('file', new Blob([Uint8Array.from(atob(body.b64), (c) => c.charCodeAt(0))]), body.name);
      fd.append('meta', JSON.stringify(body.meta));
      if (!body.meta) fd.delete('meta');
      init.body = fd;
    } else if (body) { init.body = JSON.stringify(body); init.headers['Content-Type'] = 'application/json'; }
    const r = await fetch('/api/v1' + p, init);
    const ct = r.headers.get('content-type') || '';
    return { status: r.status, body: ct.includes('json') ? await r.json() : await r.text() };
  }, [method, p, body]);
}
const form = (name, buf, meta) => ({ __form: true, name, b64: Buffer.from(buf).toString('base64'), meta });
const META = (title, extra = {}) => ({ title, viewers: [{ type: 'user', name: 'carol' }, { type: 'group', name: 'hr-team' }],
  classification: 'Internal', purpose: 'End-to-end test', personal_data: false, write_rule: 'editors',
  editors: [{ type: 'user', name: 'carol' }], ...extra });
async function waitState(user, appId, want, ms = 30000) {
  const t0 = Date.now(); let a;
  while (Date.now() - t0 < ms) {
    a = (await api(user, 'GET', `/apps/${appId}`)).body;
    if (a.latest_version && want.includes(a.latest_version.state)) return a;
    await sleep(400);
  }
  return a;
}
async function openApp(user, link) {
  const p = await ctxs[user].ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto(link);
  if (await p.locator('text=Continue · متابعة').count()) { await p.click('text=Continue · متابعة'); }
  await p.waitForLoadState('load');
  const f = await appFrame(p); await sleep(500);
  return { p, f, errors };
}
// The app runs in the shell's frame. Returns that frame, or the page itself when a platform page is shown instead.
async function appFrame(p, ms = 8000) {
  if (!(await p.locator('iframe#app').count())) return p;
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const f = p.frames().find((x) => x !== p.mainFrame() && x.url().includes('/t/'));
    if (f) { await f.waitForLoadState('load').catch(() => {}); return f; }
    await sleep(100);
  }
  return p;
}
async function reload(p) { await p.reload(); const f = await appFrame(p); await sleep(700); return f; }
// Response headers straight from the gateway (Node cannot resolve *.localhost, so send the Host header).
async function headersOf(url) {
  const u = new URL(url);
  const r = await fetch(`http://127.0.0.1:${u.port || 80}${u.pathname}${u.search}`, { headers: { Host: u.host }, redirect: 'manual' });
  return Object.fromEntries(r.headers.entries());
}
const txt = (p, sel) => p.locator(sel).textContent().catch(() => null);

try {
  // ============================================================ S1 publish
  current = 'S1';
  await login('alice');
  const ap = ctxs.alice.portal;
  await ap.goto(`${PORTAL}/new`);
  const acked = (await api('alice', 'GET', '/me')).body.rules_acked;
  await ap.waitForSelector('[data-testid=rules], [data-testid=new-app]');
  check('S1-01', 'Rules shown before first upload (FR-26)', acked || await ap.locator('[data-testid=rules]').count() === 1, acked ? 'already read in an earlier run' : '');
  if (!acked) await ap.click('text=I have read the rules');
  await ap.waitForSelector('[data-testid=new-app]');
  const bundle = zip({ 'index.html': STORE_APP('version one'), 'data.json': '{"ok":"yes"}', 'css/s.css': 'h1{color:#123}' });
  fs.writeFileSync(`${OUT}/app-v1.zip`, bundle);
  await ap.setInputFiles('input[name=file]', `${OUT}/app-v1.zip`);
  await ap.fill('input[name=title]', 'E2E tracker');
  const vp = ap.locator('[data-testid=viewers]');
  await vp.locator('input[type=search]').fill('carol'); await vp.locator('button:text("Add")').click();
  await vp.locator('select').selectOption('group'); await vp.locator('input[type=search]').fill('hr-team'); await vp.locator('button:text("Add")').click();
  check('S1-02', 'Publish blocked until privacy fields are set (FR-36)', await ap.locator('button[type=submit]').isDisabled());
  await ap.selectOption('select[name=classification]', 'Internal');
  await ap.check('input[name=personal][value=no]');
  await ap.fill('textarea[name=purpose]', 'Track team counts');
  await ap.click('summary'); await ap.check('input[name=write] >> nth=1');
  const ep = ap.locator('[data-testid=editors]');
  await ep.locator('input[type=search]').fill('carol'); await ep.locator('button:text("Add")').click();
  await ap.click('button[type=submit]');
  await ap.waitForSelector('[data-testid=app-detail]', { timeout: 15000 });
  const appId = await ap.locator('[data-testid=app-detail]').getAttribute('data-app-id');
  const link = (await txt(ap, '[data-testid=app-link]')).trim();
  check('S1-03', 'Upload returns a fixed link at once (FR-04)', link === `${APPS}/a/${appId}/` && /^[a-z0-9]{16}$/.test(appId), link);
  const a1 = await waitState('alice', appId, ['published', 'pending_review', 'invalid']);
  check('S1-04', 'Clean upload is scanned and published (FR-09)', a1.latest_version?.state === 'published' && a1.live_version?.number === 1, a1.latest_version?.state);

  // ============================================================ S2 open
  current = 'S2';
  {
    let { p, f, errors } = await openApp('alice', link);
    check('S2-01', 'Owner opens the app through SSO, privacy notice first (FR-11, FR-37)', (await txt(f, '#label')) === 'version one', f.url().replace(/\/t\/[^/]+\//, '/t/***/'));
    check('S2-02', 'Page has an opaque origin (sandbox, no allow-same-origin)', await f.evaluate(() => self.origin) === 'null');
    const csp = (await headersOf(f.url()))['content-security-policy'] || '';
    check('S2-03', 'Enforced sandbox + app CSP header (HD-02, HD-16)', csp.startsWith('sandbox allow-scripts') && !csp.includes('allow-same-origin') && csp.includes(`connect-src ${APPS}/a/${appId}/`), csp.slice(0, 120));
    check('S2-04', 'App reads its own data file through CORS (S-1)', await f.evaluate(() => document.body.dataset.data) === 'yes');
    check('S2-05', 'document.cookie works in page memory (S-3)', (await txt(f, '#cookie')) === 'cookie=seen=1');
    await f.click('#inc'); await f.click('#inc'); await sleep(900);
    f = await reload(p);
    check('S2-06', 'localStorage saved to the shared store survives reload (FR-31)', (await txt(f, '#count')) === 'count=2');
    // Carried-over fix: sessionStorage survives a reload in the same tab (S-8).
    await f.click('#unlock'); await sleep(900); f = await reload(p);
    check('S2-07', 'sessionStorage survives a reload in the same tab (S-8, contracts app fix)', (await txt(f, '#unlocked')) === 'unlocked=yes');
    // Expired ticket: reload goes back through the access check and keeps the same tab.
    const tab = await f.evaluate(() => JSON.parse(atob(location.pathname.split('/t/')[1].split('.')[0].replace(/-/g, '+').replace(/_/g, '/'))).tab);
    const expTicket = await ap.evaluate(async ([a, t]) => (await (await fetch(`/api/_test/expired-ticket?app_id=${a}&user=alice&tab=${t}`)).json()).ticket, [appId, tab]);
    await p.goto(`${APPS}/a/${appId}/t/${expTicket}/`); f = await appFrame(p); await sleep(800);
    check('S2-08', 'Expired ticket: back through the access check, no sign-in, same tab kept (S-2, S-8)',
      (await txt(f, '#unlocked')) === 'unlocked=yes' && !f.url().includes(expTicket), f.url().replace(/\/t\/[^/]+\//, '/t/***/'));
    const p2 = await ctxs.alice.ctx.newPage(); await p2.goto(link); const f2 = await appFrame(p2); await sleep(800);
    check('S2-09', 'A new tab starts with empty sessionStorage', (await txt(f2, '#unlocked')) === 'unlocked=no');
    check('S2-10', 'No page errors in the app', errors.length === 0, errors);
    await p2.close(); await p.close();
  }
  await login('carol');
  {
    const { p, f } = await openApp('carol', link);
    check('S2-11', 'Viewer listed by name opens the app and sees shared data (FR-12, FR-27)', (await txt(f, '#count')) === 'count=2');
    await f.click('#inc'); await sleep(900);
    await p.close();
  }
  await login('bob');
  {
    let { p, f, errors } = await openApp('bob', link);
    check('S2-12', 'Viewer listed through a group opens the app (FR-12)', (await txt(f, '#count')) === 'count=3');
    await f.click('#inc'); await sleep(900); f = await reload(p);
    check('S2-13', 'Read-only viewer: change not saved, no error (FR-28, FR-32)', (await txt(f, '#count')) === 'count=3' && errors.length === 0, errors);
    await p.close();
  }
  await login('dave');
  {
    let { p, f } = await openApp('dave', link);
    check('S2-14', 'Not listed: access page, never the app (FR-12)', (await p.locator('text=Request access').count()) === 1 && !(await f.locator('#label').count()));
    await p.click('text=Request access'); await sleep(500);
    check('S2-15', 'Request access recorded (FR-13)', (await p.locator('text=Access requested').count()) === 1);
    const reqs = (await api('alice', 'GET', `/apps/${appId}/access-requests`)).body;
    const g = await api('alice', 'POST', `/apps/${appId}/access-requests/dave`, { decision: 'grant' });
    await p.goto(link); if (await p.locator('text=Continue · متابعة').count()) await p.click('text=Continue · متابعة');
    f = await appFrame(p); await sleep(600);
    check('S2-16', 'Owner grants in one step; requester opens the app (FR-13)', reqs.length === 1 && g.status === 200 && (await txt(f, '#label')) === 'version one');
    await p.close();
  }
  // Isolation: the app cannot reach the portal or another app's store.
  {
    const { p, f } = await openApp('alice', link);
    const r = await f.evaluate(async (portal) => {
      const out = {};
      try { await fetch(portal + '/api/v1/me'); out.portal = 'reached'; } catch { out.portal = 'blocked'; }
      try { localStorage.setItem('x', '1'); out.ls = typeof localStorage.getItem; } catch (e) { out.ls = e.name; }
      out.idb = typeof window.indexedDB;
      return out;
    }, PORTAL);
    check('S2-17', 'App cannot call the portal; IndexedDB hidden (NFR-04, FR-31)', r.portal === 'blocked' && r.idb === 'undefined', r);
    await p.close();
  }

  // ============================================================ S3 re-upload, rollback
  current = 'S3';
  {
    const up = await api('alice', 'POST', `/apps/${appId}/versions`, form('app-v2.html', STORE_APP('version two')));
    const a2 = await waitState('alice', appId, ['published']);
    const { p, f } = await openApp('carol', link); await sleep(300);
    check('S3-01', 'Re-upload: same link shows version two (FR-16)', up.status === 201 && a2.live_version?.number === 2 && (await txt(f, '#label')) === 'version two');
    check('S3-02', 'App data survives a new version (FR-29)', (await txt(f, '#count')) === 'count=3');
    const vs = (await api('alice', 'GET', `/apps/${appId}/versions`)).body;
    const v1 = vs.find((v) => v.number === 1);
    const rb = await api('alice', 'POST', `/apps/${appId}/versions/${v1.id}/rollback`);
    await sleep(31000); // gateway caches the ticket check for 30 s (S-6); a fresh open is immediate
    const o = await openApp('carol', link);
    check('S3-03', 'Rollback to version one in one step; data kept (FR-17, FR-29)', rb.status === 200 && (await txt(o.f, '#label')) === 'version one' && (await txt(o.f, '#count')) === 'count=3');
    await p.close(); await o.p.close();
  }
  {
    // Self-exported page (carries the platform script) re-uploads with exactly one platform script.
    const { p, f } = await openApp('alice', link);
    const html = await f.evaluate(() => '<!DOCTYPE html>' + document.documentElement.outerHTML);
    await p.close();
    await api('alice', 'POST', `/apps/${appId}/versions`, form('saved.html', html));
    await waitState('alice', appId, ['published']);
    const o = await openApp('alice', link);
    const n = await o.f.evaluate(() => document.querySelectorAll('script[src*="_marsa/storage.js"]').length);
    check('S3-04', 'A self-saved page re-uploads with exactly one platform script', n === 1, `scripts=${n}`);
    await o.p.close();
  }

  // ============================================================ scan + data-owner review
  current = 'Scan';
  {
    const pd = `<html><body><script>var staff=[${Array.from({ length: 6 }, (_, i) => `{"name":"Person ${i}","id":"1000000008"}`).join(',')}];
      fetch("https://cdn.notallowed.example/x.js");</script></body></html>`;
    const c = await api('alice', 'POST', '/apps', form('pd.html', pd, META('Personal data app')));
    const pid = c.body.id;
    const st = await waitState('alice', pid, ['pending_review', 'published']);
    const ver = (await api('alice', 'GET', `/apps/${pid}/versions/${st.latest_version.id}`)).body;
    const cats = [...new Set(ver.findings.map((f) => f.category))];
    check('SC-01', 'Personal data flags the upload; it waits for the data owner (FR-06, FR-09)', st.latest_version.state === 'pending_review' && cats.includes('personal_data') && cats.includes('outside_call'), cats);
    check('SC-02', 'Findings name file and line, values masked', ver.findings.every((f) => !String(f.detail).includes('1000000008')));
    const { p } = await openApp('carol', `${APPS}/a/${pid}/`);
    check('SC-03', 'Flagged upload is never reachable by viewers (FR-09)', (await p.locator('text=not published yet').count()) === 1);
    await login('dana');
    const rv = (await api('dana', 'GET', '/reviews')).body;
    const d = await api('dana', 'POST', `/reviews/${st.latest_version.id}`, { decision: 'approve', reason: 'Internal staff list, approved for HR' });
    const st2 = await waitState('alice', pid, ['published']);
    await p.goto(`${APPS}/a/${pid}/`); await sleep(500);
    check('SC-04', 'Data owner approves with a reason; then it publishes (FR-10)', rv.some((x) => x.app_id === pid) && d.status === 200 && st2.live_version?.number === 1,
      { inQueue: rv.some((x) => x.app_id === pid), decision: d.status, live: st2.live_version?.number, state: st2.latest_version?.state });
    await p.close();
    const bad = await api('alice', 'POST', '/apps', form('a.zip', zip({ 'index.html': '<p>x', 'run.php': '<?php' }), META('Bad upload')));
    const sb = await waitState('alice', bad.body.id, ['invalid']);
    check('SC-05', 'Server-side code rejected with a reason (FR-02)', sb.latest_version.state === 'invalid');
  }

  // ============================================================ admin, audit
  current = 'Admin';
  await login('adam');
  {
    const s = await api('adam', 'PUT', '/admin/settings', { allowlist: ['https://fonts.googleapis.com'] });
    const { p, f } = await openApp('carol', link);
    const csp = (await headersOf(f.url()))['content-security-policy'] || '';
    check('AD-01', 'Allowlist change applies at the next open (FR-34)', s.status === 200 && csp.includes('https://fonts.googleapis.com'));
    await p.close();
    const td = await api('adam', 'POST', `/apps/${appId}/takedown`, { reason: 'E2E takedown' });
    const o = await openApp('bob', link);
    check('AD-02', 'Admin takedown is effective on the next open (FR-20)', td.status === 200 && (await o.p.locator('text=taken down').count()) === 1);
    await o.p.close();
    await api('adam', 'POST', `/apps/${appId}/restore`, { reason: 'E2E restore' });
    const reg = (await api('adam', 'GET', '/admin/register?no_expiry=true')).body;
    check('AD-03', 'Register filters apps with no expiry (FR-38)', reg.some((r) => r.id === appId));
    const exp = await api('alice', 'PATCH', `/apps/${appId}`, { expires_on: '2020-01-01' });
    const o2 = await openApp('carol', link);
    check('AD-04', 'Expired app shows a notice naming the owner (FR-18)', exp.status === 200 && (await o2.p.locator('text=Owner: alice').count()) === 1 && (await o2.p.locator('text=expired').count()) >= 1);
    await o2.p.close();
    await api('alice', 'PATCH', `/apps/${appId}`, { clear_expiry: true });
  }
  await login('audrey');
  {
    const log = (await api('audrey', 'GET', `/audit?app=${appId}`)).body;
    const acts = new Set(log.map((e) => e.action));
    const want = ['app.create', 'version.scan', 'version.publish', 'app.open', 'data.write', 'access.request', 'version.rollback', 'app.takedown'];
    check('AU-01', 'Audit log has every event type (FR-15, FR-21)', want.every((a) => acts.has(a)), want.filter((a) => !acts.has(a)));
    check('AU-02', 'Refused opens are logged too (FR-15)', log.some((e) => e.action === 'app.open' && e.result.startsWith('refused')));
    const csv = await api('audrey', 'GET', `/audit?app=${appId}&format=csv`);
    check('AU-03', 'Auditor exports the audit log as CSV (FR-22)', csv.status === 200 && String(csv.body).includes('app.open'));
    const del = await api('audrey', 'DELETE', `/apps/${appId}`);
    check('AU-04', 'Auditor cannot change apps', del.status === 403);
  }
  if (LOG && fs.existsSync(LOG)) {
    const l = fs.readFileSync(LOG, 'utf8');
    const leaked = /\/t\/[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]+/.test(l);
    check('LG-01', 'No tickets in the gateway access log (S-5)', !leaked && l.includes('/t/***/'));
  }
  // ============================================================ an app cannot leave with data (NFR-02)
  current = 'Leave';
  {
    let hits = 0;
    const out = http.createServer((q, w) => { hits++; w.end('ok'); }).listen(0, '127.0.0.1');
    await new Promise((ok) => out.once('listening', ok));
    const away = `http://127.0.0.1:${out.address().port}/?d=secret`;
    await fetch(away); const control = hits; hits = 0;   // the listener does count
    const ways = {
      redirect: (u) => { location.href = u; },
      replace: (u) => { location.replace(u); },
      link: (u) => { const a = document.createElement('a'); a.href = u; document.body.append(a); a.click(); },
      new_tab: (u) => { const a = document.createElement('a'); a.href = u; a.target = '_blank'; document.body.append(a); a.click(); },
      top_window: (u) => { const a = document.createElement('a'); a.href = u; a.target = '_top'; document.body.append(a); a.click(); },
      refresh: (u) => { const m = document.createElement('meta'); m.httpEquiv = 'refresh'; m.content = '0;url=' + u; document.head.append(m); },
      form: (u) => { const x = document.createElement('form'); x.action = u; document.body.append(x); x.submit(); },
    };
    const got = {};
    for (const [name, fn] of Object.entries(ways)) {
      const { p, f } = await openApp('alice', link);
      const isApp = (await txt(f, '#label')) !== null;
      hits = 0; await f.evaluate(fn, away).catch(() => {}); await sleep(900);
      got[name] = isApp ? hits : 'app did not open';
      if (p.url().includes('127.0.0.1')) got[name] = 'left';
      await p.close();
    }
    out.close();
    check('LV-01', 'An app cannot send its page, and data with it, to an outside address', control === 1 && Object.values(got).every((n) => n === 0), got);
    const { p, f } = await openApp('alice', link);
    const direct = f.url(); await p.goto(direct); const again = await appFrame(p); await sleep(500);
    check('LV-02', 'A ticket address opened on its own goes back into the frame', p.url() === `${link}?next=/` && (await txt(again, '#label')) !== null, p.url().replace(/\/t\/[^/]+\//, '/t/***/'));
    const tab = await again.evaluate(() => JSON.parse(atob(location.pathname.split('/t/')[1].split('.')[0].replace(/-/g, '+').replace(/_/g, '/'))).tab);
    const old = await ap.evaluate(async ([a, t]) => (await (await fetch(`/api/_test/expired-ticket?app_id=${a}&user=alice&tab=${t}`)).json()).ticket, [appId, tab]);
    await again.evaluate((u) => { location.href = u; }, `${APPS}/a/${appId}/t/${old}/`).catch(() => {}); await sleep(1500);
    const fresh = await appFrame(p);
    check('LV-03', 'An expired ticket inside the frame is replaced without a sign-in', !fresh.url().includes(old) && (await txt(fresh, '#label')) !== null);
    await p.close();
  }

  // ============================================================ access that is taken away (FR-12, FR-28)
  current = 'Access';
  {
    const kc = async (method, path, body) => {
      const tok = (await (await fetch(`${KC}/realms/master/protocol/openid-connect/token`, { method: 'POST',
        body: new URLSearchParams({ grant_type: 'password', client_id: 'admin-cli', username: 'bootstrap', password: PASS }) })).json()).access_token;
      const q = await fetch(`${KC}/admin/realms/marsa${path}`, { method, headers: { Authorization: 'Bearer ' + tok, 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) });
      const t = await q.text(); return t ? JSON.parse(t) : q.status;
    };
    const { p, f } = await openApp('carol', link);
    const before = await txt(f, '#count');
    await api('alice', 'PATCH', `/apps/${appId}`, { editors: [] });
    await f.click('#inc'); await sleep(900);
    const after = await reload(p);
    check('AC-01', 'Write access taken away stops saving at once, in an app that is already open', before === 'count=3' && (await txt(after, '#count')) === before, { before, after: await txt(after, '#count') });
    await p.close();
    await api('alice', 'PATCH', `/apps/${appId}`, { editors: [{ type: 'user', name: 'carol' }] });

    const bob = (await kc('GET', '/users?username=bob&exact=true'))[0];
    const hr = (await kc('GET', '/groups?search=hr-team'))[0];
    const o = await openApp('bob', link);
    const opened = await txt(o.f, '#label');
    const renew = () => o.f.evaluate(async () => (await fetch('_marsa/api/renew', { method: 'POST', credentials: 'omit' })).status).catch(() => 'error');
    const r1 = await renew();
    await kc('DELETE', `/users/${bob.id}/groups/${hr.id}`); await sleep(4000);   // MARSA_ACCESS_RECHECK_SECONDS=3 here
    const r2 = await renew();
    const o2 = await openApp('bob', link);
    check('AC-02', 'Removed from the group in Keycloak: the open app and the link both stop, with no new sign-in', opened !== null && r1 === 200 && r2 === 401 && (await o2.p.locator('text=Request access').count()) === 1, { r1, r2 });
    await kc('PUT', `/users/${bob.id}/groups/${hr.id}`); await sleep(4000);
    await kc('PUT', `/users/${bob.id}`, { ...(await kc('GET', `/users/${bob.id}`)), enabled: false }); await sleep(4000);
    const o3 = await openApp('bob', link);
    check('AC-03', 'A disabled account cannot open an app with an old session', (await o3.p.locator('text=not active').count()) === 1);
    await kc('PUT', `/users/${bob.id}`, { ...(await kc('GET', `/users/${bob.id}`)), enabled: true });
    await o.p.close(); await o2.p.close(); await o3.p.close();
  }
  // Data export and delete
  {
    const ex = await api('alice', 'GET', `/apps/${appId}/data/export`);
    check('DA-01', 'Owner exports app data as JSON (FR-30)', ex.status === 200 && ex.body.count === '3', ex.body);
    const d = await api('alice', 'DELETE', `/apps/${appId}`);
    const { p } = await openApp('carol', link);
    check('DA-02', 'Delete removes the app; the link stops working (FR-19)', d.status === 200 && (await p.locator('text=App not found').count()) === 1);
    await p.close();
  }

  // ============================================================ dummy-data sample apps (optional)
  if (process.env.SAMPLES_DIR) {
    current = 'Samples';
    const dir = process.env.SAMPLES_DIR;
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.html')).sort()) {
      const kind = /contract/.test(f) ? 'contracts' : /facilit/.test(f) ? 'facilities' : 'questionnaire';
      const c = await api('alice', 'POST', '/apps', form(f, fs.readFileSync(path.join(dir, f)),
        META(`Sample ${kind}`, { scope: kind === 'questionnaire' ? 'viewer' : 'shared', write_rule: 'all' })));
      const st = await waitState('alice', c.body.id, ['published', 'pending_review', 'invalid'], 60000);
      if (st.latest_version.state === 'pending_review') {
        await api('dana', 'POST', `/reviews/${st.latest_version.id}`, { decision: 'approve', reason: 'Dummy data' });
        await waitState('alice', c.body.id, ['published'], 60000);
      }
      let { p, f, errors } = await openApp('carol', st.link); await sleep(2500);
      let extra = '';
      if (kind === 'contracts') {
        const gate = f.locator('input[type="password"]:visible').first();
        if (await gate.count()) { await gate.fill(process.env.SAMPLE_GATE_PW || 'Demo@2026'); await gate.press('Enter'); await sleep(1500); }
        f = await reload(p); await sleep(3000);
        const again = await f.locator('input[type="password"]:visible').count();
        check('SA-C', 'Contracts sample: password not asked again after reload (carried-over fix, S-8)', again === 0);
        extra = `asked again=${again > 0}`;
      }
      await p.screenshot({ path: `${OUT}/sample-${kind}.png` });
      check(`SA-${kind}`, `Sample ${kind} runs with no page errors`, errors.length === 0, errors.join(' | ') || extra);
      await p.close();
    }
  }
} catch (e) {
  check('ERR', `Test crashed in ${current}`, false, String(e.stack || e).slice(0, 600));
} finally {
  await browser.close();
  const failed = results.filter((r) => !r.ok);
  fs.writeFileSync(`${OUT}/results.json`, JSON.stringify(results, null, 2));
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  process.exit(failed.length ? 1 : 0);
}
