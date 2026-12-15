# P1 spike findings: access ticket (HD-03) and storage script (HD-04)

Date: 10 December 2026 · Status: **browser gate closed (15 December 2026): Chromium automated; Chrome 158, Safari 26.6 and Edge by hand on the hosted copy. Firefox deferred by Abdullah. Dummy-data copies of the three real sample apps pass locally and on the hosted copy by hand (15 December 2026). P1 gate closed (Firefox deferred)** · Raw results: [results/chromium.txt](results/chromium.txt), [results/samples-local.txt](results/samples-local.txt)

## Answer first

Both designs work as written in the HLD, in Chromium 158 (the engine of Chrome and Edge), with synthetic copies of the sample apps' patterns: 49 of 49 automated checks pass, 4 more are information only. Nothing found so far needs an HLD redesign. The spike adds six small design changes (below) that 03 and 04 should pick up.

Update 15 December 2026: Safari, Edge and Chrome passed by hand on the hosted copy, and dummy-data copies of the three real sample apps run through the platform with no errors (below). Firefox is deferred. Abdullah then opened the three copies on the hosted copy by hand: all work, including the Excel download and the JSON export. The P1 gate is closed.

## Exit gate (05 Charter, D1 and P1 gate)

| Gate item | Chromium (Chrome, Edge engine) | Firefox | Safari | Evidence |
|---|---|---|---|---|
| Access ticket: app files and store calls work without cookies | Pass (Edge: pass by hand) | Not run | Pass by hand | T03 to T22; self-check |
| Storage script replaces browser storage in the sandboxed page, with the app CSP | Pass (Edge: pass by hand) | Not run | Pass by hand | T24, T30 to T58; self-check |
| Tested with the three sample apps | Synthetic copies pass; dummy-data copies of the real apps pass (local, automated) | | | `tests/samples.mjs`; hosted copy by hand: all three work (15 December 2026) |

To close the gate: run `tests/e2e.mjs` with Firefox and WebKit, and open the self-check app in real Edge, Chrome, Safari and Firefox (README, "Test it"). The one step most likely to differ by browser is replacing `window.localStorage` in an opaque-origin page (`Object.defineProperty` on `window`); the self-check page shows it on its second row.

## What was proven (Chromium)

| Area | Result |
|---|---|
| Sandbox | Pages are served with the enforced `sandbox` header (no `allow-same-origin`); `self.origin` is `null` |
| Ticket | Open → access check → redirect to `/a/<id>/t/<ticket>/`; files, relative CSS/JS/JSON, sub-folder pages and links between pages keep the ticket |
| Ticket refusals | Tampered ticket, a ticket used on another app, a ticket used on another app's store: all 401 |
| Expiry | A reload with an expired ticket goes back through the access check and lands on the same page with a new ticket, with no sign-in screen while the SSO session lives; sub-resources with an expired ticket get 401 |
| Store calls | Arrive with `Origin: null` and no cookie; the ticket is the only credential, as the HLD says |
| Isolation | The app cannot reach the portal, a non-allowlisted host, or even another app's path (connect-src is the app's own path) |
| Outside hosts | Allowlisted font stylesheet and rate API work; no `Referer` (so no ticket) is sent |
| Logs | Tickets masked in the gateway log and absent from the API log |
| Storage script | `localStorage` and `sessionStorage` replaced before the app's scripts run; `instanceof Storage`, `getItem`/`setItem`/`key`/`length`, property style (`localStorage.theme`), `for…in`, `delete`, `in`, `JSON.stringify` all behave like the browser; over-quota write throws `QuotaExceededError` |
| Scopes | Shared: another viewer sees the data on next open. Per viewer: the one-key questionnaire keeps each viewer's answers apart; the owner exports one entry per viewer |
| Read-only viewer | Writes stay in page memory, no error, nothing saved; the first refused write per page is logged |
| Fallbacks | IndexedDB and `showOpenFilePicker` hidden, so apps take their own fallback (normal file picker); file import, merge of several JSON files, blob downloads, `confirm()` and `print()` work |
| Re-upload | A self-exported page (outerHTML, carries the platform script) re-uploads to the same link with exactly one platform script, and the data is kept |
| AI-runtime storage | Apps that try `window.claude.use('db')` first fall back to `localStorage` |

## Hosted copy results (Vercel, 10 December 2026)

| Browser | Self-check | Manual checks | Note |
|---|---|---|---|
| Safari 26.6 (macOS) | All pass except URL ticket rotation | Download, print, mailto, alert, copy work | Safari accepts `history.replaceState` but the page URL keeps the old ticket. Saving is unaffected (store calls use the new ticket in memory); after expiry a reload goes through the access check again (T10), so the viewer sees no sign-in. Accept |
| Edge | All pass | All work | |
| Chrome 158 (macOS) | All 15 pass, including URL ticket rotation | All work, including copy via the fallback | |

The async Clipboard API is refused in an opaque-origin page by Chromium but works in Safari, so the storage script now falls back to the older copy command (S-7).

## Dummy-data copies of the three real sample apps (15 December 2026)

The real apps hold employer data, so they never leave Abdullah's hands. Instead, each was copied with every real value replaced by made-up data: people, companies, departments, facilities, systems, figures, dates, images, logo, font, colours, emails, links and passwords. The code, layout and data shapes are unchanged. A leftover scan found none of the real names, emails or images in the copies. The copies are not in this repo.

`tests/samples.mjs` opens each copy plainly (no platform) as a baseline, then uploads it and opens it through the platform as an editor, a read-only viewer and the owner. Local stack, Chromium 158:

| App (dummy copy) | Size | Upload | Errors (plain / platform) | App action | Kept after reload | Read-only viewer | Owner export |
|---|---|---|---|---|---|---|---|
| Facilities dashboard (floor plans, seat list, theme) | 1.2 MB (5.3 MB version also passed) | OK | 0 / 0 | Theme switch, saved by the app in `localStorage` | Yes | Works, nothing saved | 1 shared key |
| Contracts dashboard (own password gate, Excel import, rates) | 0.7 MB | OK | 0 / 0 | Passed the app's own password gate | Nothing to keep | Works | Empty (app saved nothing) |
| Systems questionnaire (one-key state, per viewer) | 0.2 MB | OK | 0 / 0 | Ticked a system; the app saved its one key | Yes | Works | 1 key under the editor's name |

The storage script installed in all three (storage, cookie, IndexedDB hidden, file pickers hidden, clipboard). What the platform blocked, as designed:

- The contracts app calls three currency-rate services and a SharePoint sync link. All four were refused by the app CSP, because none is on the allowlist (the hosted copy allows one rate URL only). The app carried on without them. Adding approved rate services is an allowlist setting, not a code change.
- The Google Fonts stylesheet was refused locally (the local allowlist has only test hosts); the hosted copy allows it.

New finding (S-8 below): `sessionStorage` is kept in page memory, so a reload forgets it. The contracts app keeps "password already entered" there, so it asks for its own password again after a reload. A normal tab would not.

Hosted copy, by hand (Abdullah, 15 December 2026): all three copies work. The facilities dashboard's Excel download and the questionnaire's JSON export work.

Hosting note, Vercel only: a Vercel function accepts at most 4.5 MB per request, so the hosted copy cannot take uploads above that. The platform's own limit (20 MB) is unaffected; this is why the hand-run copies use smaller made-up images.

## Design changes the spike adds

| # | Finding | Change | Docs |
|---|---|---|---|
| S-1 | In an opaque-origin page even `fetch('data.json')` of the app's own file is cross-origin, so it fails without CORS | App files are served with `Access-Control-Allow-Origin: *` (no credentials). Safe because the ticket in the URL is the credential; it adds no access | 03 HD-03, 04 headers |
| S-2 | A fixed short ticket would break a dashboard left open, and the page cannot get a new ticket without cookies | Ticket has an idle expiry that slides on store calls and user activity, capped by an absolute maximum. Defaults follow the session limits (NFR-19): 15 min idle, 10 h max. The storage script puts the renewed ticket into the page URL (`history.replaceState`, works in the opaque-origin page), so later reloads and lazy file loads use it | 03 ticket table |
| S-3 | `document.cookie` throws a `SecurityError` in a sandboxed page, which would crash apps that read it | Storage script also keeps `document.cookie` in page memory | 03 storage script, 02 FR-31 |
| S-4 | Multi-file apps have `.html` pages in sub-folders | The script is inserted into every `.html` file (not only `index.html`), with a relative path that keeps the ticket (`../_marsa/storage.js`) | 03 publish flow |
| S-5 | The API server's own access log wrote full URLs, including tickets | Ticket masking applies to every hop that logs URLs: gateway, API, and on OCI the load balancer logs | 03 logging, 04 log masking control |
| S-7 | `navigator.clipboard.writeText` is refused in an opaque-origin page by Chromium (works in Safari) | Storage script falls back to the copy command on a click | 03 storage script, 02 FR-31 |
| S-6 | The gateway caches the ticket check for 30 s | A removed viewer can still load files for up to 30 s; store calls are checked every time. Accept as the default | 03 ticket table, 04 note |
| S-8 | `sessionStorage` in page memory is lost on reload, not only between pages. Real apps keep "already unlocked" or "current tab" flags there | Keep `sessionStorage` for the tab in the platform: a short-lived per-viewer store keyed by a tab id that travels in the URL like the ticket, cleared when the SSO session ends. Build in P2; until then a reload behaves like a new tab | 03 HD-12, 02 FR-31 |

Small decisions taken (Abdullah asked for momentum; easy to change):

- Store writes are sent as `text/plain` so they are "simple" CORS requests with no preflight.
- The CSP names the app's full path rather than `'self'`. `'self'` does match in Chromium (T23), but the full path also stops an app calling another app's path.
- `sessionStorage` stays in page memory, as HD-12 says. It is lost when moving between pages of a multi-page app in the same tab (T56). Keeping it via `window.name` is possible but could leak to another app opened in the same tab; left out.
- The storage script is generated per request with the viewer's data inside it, which is the "loads synchronously" step in the HLD without a synchronous XHR.

## To check by hand

| Item | Why |
|---|---|
| mailto link opens the mail client (FR-35) | Headless browser has no mail client; no sandbox error was seen |
| Clipboard copy | Failed with `NotAllowedError` in headless Chromium; may differ with a real click. The scan note already says it fails quietly |
| Print dialog | Headless print is silent; no sandbox block was logged |
| Docker Compose run | Written but not built here (Docker Hub rate limit); the same config ran with native nginx + uvicorn |

## Knock-ons if approved

03 HLD (S-1 to S-8), 04 Security & Privacy (S-1, S-5, S-6), 02 PRD (S-3, S-7 and S-8 wording in FR-31), 05 Charter (D1 status once the gate closes). 01 is not affected.
