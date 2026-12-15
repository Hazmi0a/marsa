# P1 spike: sandboxed apps with SSO (access ticket + storage script)

Throwaway-friendly spike for the two P1 unknowns in 05 Charter & Roadmap (D1):

| Spike | HLD | Question |
|---|---|---|
| Access ticket | HD-03 | Can a page served with an enforced CSP `sandbox` (no `allow-same-origin`, so an opaque origin that sends no usable cookies) still load its files and call the store, using a ticket in the URL path `/a/<id>/t/<ticket>/`? |
| Storage script | HD-04, FR-31 to FR-33 | Can a script inserted at publish replace `localStorage` / `sessionStorage` in that page and save to the platform store, without changing the app? |

Results and design knock-ons: [FINDINGS.md](FINDINGS.md).

## What is in here

```
app.py                       Vercel entrypoint (imports server/marsa_spike/main.py)
server/marsa_spike/main.py   FastAPI: open + access check, ticket issue, Nginx auth target,
                             storage script, store API, stub portal (upload, export, audit);
                             in single mode also the ticket check + headers + file serving
server/marsa_spike/tickets.py   signed tickets with idle + absolute expiry
server/marsa_spike/publish.py   publish step: strip old platform script, insert new one, switch "live"
server/marsa_spike/storage.js   the storage script served into each page
nginx/marsa.conf.template    gateway: ticket check (auth_request), sandbox + CSP, log masking
testapps/                    synthetic test apps (no real data):
  dashboard/                 single-file dashboard patterns
  questionnaire/             one-key multi-respondent form patterns (per-viewer scope)
  multipage/                 multi-file .zip app (relative links, sub-folder page)
  probe/                     CSP 'self' probe
  selfcheck/                 in-page pass/fail table: open by hand in each real browser
tests/e2e.mjs                Playwright checks (T01 to T58)
tests/samples.mjs            runs a folder of real-app copies through the platform (copies not in the repo)
server/test_unit.py             unit tests for publish + tickets
```

Stand-ins (not what the spike tests): SQLite, or PostgreSQL when `DATABASE_URL` / `POSTGRES_URL` is set, (same app-data table shape), a local folder for object storage, a stub sign-in for Keycloak (users alice = owner, carol = editor, bob = read-only viewer, dave = not on the list).

## Two modes

| Mode | Where | Gateway job (ticket check, sandbox + CSP headers, file serving) | Hosts |
|---|---|---|---|
| gateway (default) | Docker Compose or `run-local.sh` | Nginx, as in the HLD | `apps.localhost`, `portal.localhost` |
| single (`MARSA_MODE=single`, automatic on Vercel) | Vercel, or `uvicorn app:app` | The FastAPI app itself | one host; portal under `/portal/` |

Both pass the same browser checks (Chromium: 49 of 49 in gateway mode, 48 of 48 in single mode with PostgreSQL; the log check needs Nginx).

## Hosted test copy on Vercel (no local setup)

**Synthetic data only.** Vercel is not in KSA: never upload the real sample apps or any employer data there.

1. In Vercel: Add New → Project → import `hazmi0a/marsa`.
2. Set **Root Directory** to `spikes/p1-sandbox`. Framework is detected as FastAPI (from `pyproject.toml`); leave build settings as they are.
3. Under Environment Variables add `MARSA_SPIKE_PASSWORD` (any password; the stub sign-in asks for it) and `MARSA_TICKET_SECRET` (any long random text). Deploy.
4. In the project: Storage → create a Postgres database (Neon) and connect it to the project, then Redeploy. Without it the data lives in the function's temporary disk and can vanish between requests.
5. Settings → Deployment Protection: turn off Vercel Authentication for previews, or test on the production URL. Sandboxed pages cannot send Vercel's login cookie, so a protected deployment blocks their files.

Then open `https://<your-deployment>/portal/`, sign in as alice with the password, and open "Spike self-check" in each browser (also on your phone). Outside hosts on the hosted copy are real: Google Fonts and `open.er-api.com` are on the allowlist, `api.github.com` stands in for a host that is not.

## Run it locally

Option A, Docker Compose:

```bash
cd spikes/p1-sandbox
docker compose up --build
```

Option B, no Docker (needs nginx with `auth_request`, python3 + `pip install -r server/requirements.txt`, `envsubst`):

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

With dummy-data copies of the real apps (made-up values, same code; still kept out of the repo):

```bash
cd tests && SAMPLES_DIR=/path/to/copies node samples.mjs   # results/samples/samples.json + screenshots
```

Unit tests: `cd server && python -m pytest -q`
