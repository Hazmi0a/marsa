# Project Marsa (codename)

Saudi-hosted platform for publishing AI-made HTML apps behind SSO, in an enforced browser sandbox.
MVP (02 PRD): upload → fixed link (S1), SSO sandboxed viewing (S2), re-upload keeps the same link (S3),
plus the upload scan with data-owner review, the shared app-data store, audit log, admin pages and prompt gallery.

| Path | What |
|---|---|
| `platform/api/` | Python package `marsa`: portal API, apps-domain open flow + access tickets + store API, app server, scan-and-publish worker. One image, role by `MARSA_ROLE` (HD-13) |
| `platform/api/marsa/static/storage.js` | Storage script added to every served page (HD-04, FR-31): localStorage → shared store, sessionStorage per tab (S-8), cookie and clipboard shims |
| `platform/portal/` | Portal front end (React, neutral default design), built per client against the API contract (HD-05) |
| `platform/gateway/` | Nginx: both domains, ticket check, sandbox + CSP headers, ticket masking (HD-02, HD-03, S-5) |
| `platform/keycloak/` | Development realm (test users) and the settings a real realm needs |
| `deploy/compose/` | Compose package for private-cloud VMs (D2), with log forwarding to the SIEM (HD-07) |
| `scripts/dev-native.sh` | Runs the whole stack as local processes, no Docker (used by the end-to-end test and CI) |
| `tests/e2e/mvp.mjs` | Browser test of the MVP against the full stack |
| `spikes/p1-sandbox/` | P1 spike, closed 15 Dec 2026 ([findings](spikes/p1-sandbox/FINDINGS.md)) |

## Run it locally (no Docker)

Needs PostgreSQL 15+, Java 21, Nginx, Python 3.12+, Node 22.

```sh
scripts/dev-native.sh start        # first run downloads Keycloak and builds the portal
open http://portal.localhost:8080/ # users alice (owner), carol, bob, dave, dana (data owner), adam (admin), audrey (auditor)
node tests/e2e/mvp.mjs             # password for all dev users: Marsa-dev-2026
scripts/dev-native.sh stop
```

Chrome, Edge and Firefox resolve `*.localhost` themselves; for Safari add `portal.localhost` and `apps.localhost` to `/etc/hosts`.

## Defaults chosen in the build

Each is a setting or one-line change; see the PR that introduced it.

| Item | Default |
|---|---|
| Who can publish | Any signed-in user (`MARSA_PUBLISH_ROLE` restricts it) |
| Scan findings that need a data owner | Personal data only (admin setting); other findings are "will not work here" warnings to the owner |
| Data-owner areas | Any `marsa-data-owner` reviews any app until areas are supplied |
| Notifications | In the portal only (email later) |
| Expiry | End of the chosen day, Riyadh time |
| Group and account changes in Keycloak | Take effect within 2 minutes, also in open apps (`MARSA_ACCESS_RECHECK_SECONDS`) |
| Links from an app to other sites | Blocked, like every other way out; the scan lists them for the owner |
| Upload limit, ticket idle / max, store quota | 20 MB, 15 min / 10 h, 5 MB per app (admin settings) |

Design documents (Business Case, PRD, HLD, Security & Privacy Design, Charter & Roadmap) live outside this repo.
