# P1 spike: sandboxed apps with SSO (access ticket + storage script)

Throwaway-friendly spike for the two P1 unknowns in 05 Charter & Roadmap (D1):

| Spike | HLD | Question |
|---|---|---|
| Access ticket | HD-03 | Can a page served with an enforced CSP `sandbox` (no `allow-same-origin`, so an opaque origin that sends no usable cookies) still load its files and call the store, using a ticket in the URL path `/a/<id>/t/<ticket>/`? |
| Storage script | HD-04, FR-31 to FR-33 | Can a script inserted at publish replace `localStorage` / `sessionStorage` in that page and save to the platform store, without changing the app? |

Results and design knock-ons: [FINDINGS.md](FINDINGS.md).

## What is in here

```
api/marsa_spike/main.py      FastAPI: open + access check, ticket issue, Nginx auth target,
                             storage script, store API, stub portal (upload, export, audit)
api/marsa_spike/tickets.py   signed tickets with idle + absolute expiry
api/marsa_spike/publish.py   publish step: strip old platform script, insert new one, switch "live"
api/marsa_spike/storage.js   the storage script served into each page
nginx/marsa.conf.template    gateway: ticket check (auth_request), sandbox + CSP, log masking
testapps/                    synthetic test apps (no real data):
  dashboard/                 single-file dashboard patterns
  questionnaire/             one-key multi-respondent form patterns (per-viewer scope)
  multipage/                 multi-file .zip app (relative links, sub-folder page)
  probe/                     CSP 'self' probe
  selfcheck/                 in-page pass/fail table: open by hand in each real browser
tests/e2e.mjs                Playwright checks (T01 to T58)
api/test_unit.py             unit tests for publish + tickets
```

Stand-ins (not what the spike tests): SQLite for PostgreSQL (same app-data table shape), a local folder for object storage, a stub sign-in for Keycloak (users alice = owner, carol = editor, bob = read-only viewer, dave = not on the list).

## Run it

Option A, Docker Compose:

```bash
cd spikes/p1-sandbox
docker compose up --build
```

Option B, no Docker (needs nginx with `auth_request`, python3 + `pip install -r api/requirements.txt`, `envsubst`):

```bash
./run-local.sh      # ./stop-local.sh to stop
```

Then open http://portal.localhost:8080/ , sign in as a stub user and open an app.

Chrome, Edge and Firefox resolve `*.localhost` by themselves. For Safari and for the Node test runner, add this line to `/etc/hosts` (Windows: `C:\Windows\System32\drivers\etc\hosts`):

```
127.0.0.1 apps.localhost portal.localhost fonts-ok.localhost fx-ok.localhost blocked.localhost
```

## Test it

Automated (Playwright's Chromium, Firefox and WebKit, plus installed Chrome / Edge):

```bash
cd tests && npm install && npx playwright install chromium firefox webkit
BROWSERS=chromium,firefox,webkit,msedge,chrome node e2e.mjs
```

By hand in real browsers (the exit gate names Edge, Chrome, Safari and Firefox): sign in at
`http://apps.localhost:8080/_sso/login?as_=alice&next=/a/check8x3v7/` and read the table. Then press the manual buttons (download, print, mailto, clipboard, alert).

With the real sample apps (they hold employer data: run locally only, never commit them): upload each in the portal (blank app id = new app), open the link, use the app, reload, open as carol and bob.

Unit tests: `cd api && python -m pytest -q`
