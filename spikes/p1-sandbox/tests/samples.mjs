// Runs dummy-data copies of real user-built apps through the platform.
// The copies are NOT in the repo. Pass their folder: SAMPLES_DIR=/path node samples.mjs
// For each file: open it plain (file://, no platform) as a baseline, then upload it and open it
// through the platform as carol (editor), bob (read-only viewer) and alice (owner).
// Reports uncaught errors, CSP refusals, storage kept across reloads, and screenshots.
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';

const pw = createRequire(import.meta.url)('playwright');

const APPS = process.env.APPS_ORIGIN || 'http://apps.localhost:8080';
const PORTAL = process.env.PORTAL_ORIGIN || 'http://portal.localhost:8080';
const UPLOAD = process.env.UPLOAD_PATH || '/upload';
const LOGIN = process.env.PORTAL_LOGIN || '/login';
const PW = process.env.MARSA_SPIKE_PASSWORD || '';
const DIR = process.env.SAMPLES_DIR;
const OUT = process.env.OUT_DIR || 'results/samples';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
fs.mkdirSync(OUT, { recursive: true });

function watch(page) {
  const w = { errors: [], csp: [], dialogs: 0 };
  page.on('pageerror', (e) => w.errors.push(String(e.message).split('\n')[0].slice(0, 160)));
  page.on('console', (m) => {
    const t = m.text();
    if (/Content Security Policy|Refused to/i.test(t)) w.csp.push(t.replace(/\/t\/[^/]+\//g, '/t/***/').slice(0, 200));
    else if (m.type() === 'error') w.errors.push('console: ' + t.slice(0, 160));
  });
  page.on('dialog', (d) => { w.dialogs++; w.dialogTypes = [...new Set([...(w.dialogTypes || []), d.type()])]; (d.type() === 'beforeunload' ? d.accept() : d.dismiss()).catch(() => {}); });
  return w;
}

// What the app keeps in "localStorage" (through the platform this is the platform store).
const keysOf = (page) => page.evaluate(() => { try { return Object.keys(localStorage).sort(); } catch (e) { return 'throws: ' + e.name; } });
const visibleText = (page) => page.evaluate(() => document.body ? document.body.innerText.length : 0);

async function signIn(ctx, user) {
  const p = await ctx.newPage();
  await p.goto(`${APPS}/_sso/login?as_=${user}&pw=${encodeURIComponent(PW)}&next=/`);
  await p.goto(`${PORTAL}${LOGIN}?as_=${user}&pw=${encodeURIComponent(PW)}`);
  await p.close();
}

// One user action per app that should be saved by the app itself, then survive a reload.
const ACTIONS = {
  facilities: async (p) => { // theme switch, saved by the app in localStorage
    const b = p.locator('button[aria-label*="dark" i], button[title*="dark" i], #theme, .theme').first();
    if (await b.count()) { await b.click({ timeout: 3000 }).catch(() => {}); return 'clicked theme switch'; }
    return 'no theme button found';
  },
  contracts: async (p) => { // the app's own password gate (made-up password in the dummy copy)
    const i = p.locator('input[type="password"]:visible').first();
    if (!(await i.count())) return 'no gate shown';
    await i.fill(process.env.SAMPLE_GATE_PW || 'Demo@2026'); await i.press('Enter'); await sleep(1500);
    return (await p.locator('input[type="password"]:visible').count()) ? 'gate still shown' : 'passed app gate';
  },
  questionnaire: async (p) => { // tick "I fill" on the first system
    const c = p.locator('table input[type="checkbox"]:visible').first();
    if (await c.count()) { await c.check({ timeout: 3000 }).catch(() => {}); return 'ticked first system'; }
    return 'no checkbox found';
  },
};
const kindOf = (f) => (/facilit/.test(f) ? 'facilities' : /contract/.test(f) ? 'contracts' : 'questionnaire');

const browser = await pw.chromium.launch();
const results = [];
const files = fs.readdirSync(DIR).filter((f) => f.endsWith('.html')).sort();
const ctx = {};
for (const u of ['alice', 'carol', 'bob']) { ctx[u] = await browser.newContext({ acceptDownloads: true }); await signIn(ctx[u], u); }

for (const f of files) {
  const kind = kindOf(f), full = path.resolve(DIR, f), r = { file: f, sizeMB: +(fs.statSync(full).size / 1048576).toFixed(2) };
  // 1. baseline: plain file, no platform
  { const c = await browser.newContext(); await c.route(/^https?:/, (rt) => rt.abort()); const p = await c.newPage(); const w = watch(p);
    await p.goto('file://' + full); await sleep(2500);
    r.plain = { errors: w.errors, text: await visibleText(p), keys: await keysOf(p) }; await c.close(); }
  // 2. upload as alice
  const up = await ctx.alice.request.post(`${PORTAL}${UPLOAD}`, { multipart: { file: { name: f, mimeType: 'text/html', buffer: fs.readFileSync(full) }, scope: kind === 'questionnaire' ? 'viewer' : 'shared' } });
  const upj = up.ok() ? await up.json() : { status: up.status(), body: (await up.text()).slice(0, 200) };
  r.upload = up.ok() ? 'ok' : upj; if (!up.ok()) { results.push(r); continue; }
  const id = upj.app_id;
  // 3. carol (editor): open, act, reload, check kept
  { const p = await ctx.carol.newPage(); const w = watch(p);
    await p.goto(`${APPS}/a/${id}/`); await sleep(3000);
    const diag = await p.evaluate(() => (window.marsa && window.marsa._diag) ? { user: window.marsa.user, canWrite: window.marsa.canWrite, installed: window.marsa._diag.installed, errors: window.marsa._diag.errors } : null);
    const k1 = await keysOf(p); const act = await ACTIONS[kind](p); await sleep(2500);
    const k2 = await keysOf(p);
    await p.screenshot({ path: `${OUT}/${kind}-carol.png` });
    await p.reload(); await sleep(3000);
    const k3 = await keysOf(p);
    const gateAgain = await p.locator('input[type="password"]:visible').count() > 0;
    r.carol = { storageScript: diag, errors: w.errors, cspRefusals: [...new Set(w.csp)], dialogs: w.dialogs, dialogTypes: w.dialogTypes || [], text: await visibleText(p),
      keysAfterLoad: k1, action: act, keysAfterAction: k2, keysAfterReload: k3,
      appPasswordAskedAgainAfterReload: gateAgain, keptAfterReload: Array.isArray(k2) && Array.isArray(k3) && k2.every((k) => k3.includes(k)) };
    await p.close(); }
  // 4. bob (read-only viewer): opens and works, nothing saved
  { const p = await ctx.bob.newPage(); const w = watch(p);
    await p.goto(`${APPS}/a/${id}/`); await sleep(3000);
    await ACTIONS[kind](p); await sleep(1500);
    await p.screenshot({ path: `${OUT}/${kind}-bob.png` });
    r.bob = { errors: w.errors, text: await visibleText(p) }; await p.close(); }
  // 5. owner export holds what carol saved
  const ex = await ctx.alice.request.get(`${PORTAL}${process.env.EXPORT_PREFIX || ''}/apps/${id}/export`);
  r.ownerExport = ex.ok() ? Object.fromEntries(Object.entries(await ex.json()).map(([s, v]) => [s, Object.keys(v).length + ' keys'])) : ex.status();
  results.push(r);
}
await browser.close();
fs.writeFileSync(`${OUT}/samples.json`, JSON.stringify(results, null, 2));
console.log(JSON.stringify(results, null, 2));
