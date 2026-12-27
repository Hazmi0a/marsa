# Portal interface specification

Version 1.0 · 16 December 2026 · Project Marsa (codename)

One specification of every portal page, component, state and behaviour (02 PRD D4, 03 HD-05). For each client, Claude fits it to the client's design system: look and wording style change; pages, behaviour, API calls and test hooks do not. The API contract is [`api/openapi.json`](api/openapi.json) (02 NFR-22). The neutral default design is `platform/portal/`.

## Rules for every client build

| # | Rule |
|---|---|
| R1 | Same pages, fields, states and API calls as this spec. Only layout, colour, type, icons and copy tone change |
| R2 | Talk to the API only (`/api/v1`, Bearer token from Keycloak, client `marsa-portal`, OIDC code flow with PKCE). No other backend, no outside calls, no analytics |
| R3 | Keep every `data-testid` in this spec, so the same end-to-end test (`tests/e2e/mvp.mjs`) passes for every client |
| R4 | Runtime settings from `/config.json` (`issuer`, `clientId`, `productName`); one image per release |
| R5 | Text kept apart from code (`src/strings.ts`), ready for Arabic with right-to-left layout (NFR-16) |
| R6 | Works under the portal CSP: `script-src 'self'`, no inline scripts, no outside fonts or images (host fonts in the image) |
| R7 | Accessibility: labels on every input, keyboard reachable, visible focus, contrast per the agreed level (D7, WCAG 2.1 AA proposed) |
| R8 | Errors from the API are shown as the `detail` text, never hidden. 401 restarts sign-in |

## Navigation

Top bar: product name · My apps · Shared with me · New app (if `me.can_publish`) · Prompt gallery · Reviews (data owner or admin) · Admin (admin) · Audit log (admin or auditor) · unread notifications count · user name (`whoami`) · Sign out.

| Route | Page | Who |
|---|---|---|
| `/apps` | My apps | Everyone |
| `/apps/:id` | App page | Owners, co-owners; admins (admin actions); auditors (read) |
| `/shared` | Shared with me | Everyone |
| `/new` | New app | `can_publish` |
| `/gallery` | Prompt gallery | Everyone |
| `/reviews` | Reviews | Data owners, admins |
| `/admin` | Admin (register, settings, data-subject requests) | Admins (register: auditors read) |
| `/audit` | Audit log | Admins, auditors |
| `/callback` | Sign-in return | — |

## Pages

### My apps (`my-apps`, `notifications`)
- Calls: `GET /apps?view=mine`, `GET /notifications`, `POST /notifications/read`.
- Table: title (link to app page), status badge if not active, open access-request count, live version, latest upload with state badge, viewer count, expiry (or "expired"), Open link.
- Unread notifications panel above the table, each linking to its app; "Mark all read".
- Empty state: "You have not published any apps yet." with New app button.

### Shared with me
- `GET /apps?view=shared`. Table: title, owner, classification, Open.

### New app (`new-app`, `rules`, `viewers`, `editors`, `coowners`)
- If `me.rules_acked` is false, show the platform rules first (FR-26) with "I have read the rules" → `POST /me/rules-ack`.
- Fields: file (.html/.htm/.zip, size ≤ `limits.upload_limit_mb`), title, viewers (people or groups, at least one), expiry date (optional), classification (from `limits.classifications`), holds personal data (yes / no, no default), processing purpose. Optional section: browser storage (shared / private per viewer), who can change shared data (all viewers / named editors + editors list), co-owners.
- Submit disabled until file, title, one viewer, classification, purpose and the personal-data answer are set (FR-03, FR-36). Hint names what is missing.
- `POST /apps` (multipart: `file`, `meta` JSON) → go to the app page with "Uploaded. Your link is ready…".

### App page (`app-detail`, `app-link`, `live-version`, `versions`, `findings`, `access-requests`)
- Header: title, status badge, Open app button. Link box with Copy. Line: live version, latest upload state, owner, classification, personal data, expiry, status reason.
- While the latest version is scanning or approved, poll `GET /apps/:id` every second.
- Tabs (owners and co-owners):
  - **Versions**: upload a new version (`POST /apps/:id/versions`), table of versions (number, live badge, state badge, decision reason, uploader and time, size, findings count, "Make live" for published non-live versions → `POST …/rollback`). Findings panel for the selected version (`GET …/versions/:vid`), grouped by category, with the reasons it went to review.
  - **Access**: open access requests with Grant / Refuse; viewers, write rule, editors, co-owners editors; Save (`PATCH /apps/:id`). Note: "Changes apply on the next open; no re-upload needed."
  - **Details**: title, classification, personal data, purpose, expiry (with "No expiry"); Save. Delete app (confirm) → `DELETE /apps/:id`.
  - **Data**: Export JSON (`GET …/data/export`; zip of one file per viewer for private apps). Shared apps: seed from a JSON file (`POST …/data/import`).
- Admins who are not owners see only Take down / Restore with a required reason.

### Reviews (`review`)
- `GET /reviews`. One card per waiting version: app, version, owner, time, classification, personal-data answer, purpose, review reasons, findings. Reason (required) then Approve / Reject → `POST /reviews/:vid`. Empty: "Nothing is waiting for a review."

### Admin (`register`, `settings`)
- **App register**: status filter, "No expiry date only", Export CSV (`format=csv`), and with the no-expiry filter a review note + "Record review" (`POST /admin/register/review`, FR-38).
- **Settings** (`GET/PUT /admin/settings`): outside-host allowlist (one per line), upload limit, app data quota, app session idle and maximum, scan categories that need a data owner, privacy notice English and Arabic (saving new text bumps the notice version), retention days (0 = forever).
- **Data-subject requests** (FR-39): search by username (`GET /admin/dsr`), export their audit entries (CSV), delete their data (`POST /admin/dsr/delete`, confirm).

### Audit log (`audit`)
- Filters: from, to, app id, user, action (`*` wildcard). Table: time, user, action, result, app, detail. Export CSV.

### Prompt gallery (`prompt`)
- `GET /gallery`. Template picker (id, title, summary). Each `[[blank]]` in the prompt becomes an input; live preview with blanks filled; Copy prompt (clipboard, with the copy-command fallback). Shows template version and output type.

## Components and states

| Component | Behaviour |
|---|---|
| State badge | Version states: scanning, invalid (Not accepted), pending_review (Waiting for data owner), approved (Approved, publishing), rejected, published. App states: active, takendown, deleted. Tones: ok / warn / bad |
| Principal picker | Type (person / group), search box with directory hits (`GET /directory?q=`, ≥ 2 characters), Enter or Add for free text, chips with remove |
| Findings | Grouped by category (personal data, outside calls, code the sandbox blocks, storage not redirected, links, not scanned, not accepted); ✓ for outside calls that pass; file and line; values already masked by the API |
| Rules | The seven platform rules in `strings.ts`; shown once |
| Messages | Success as a status line; API errors as an alert with the API's `detail` |

## Pages outside the portal (apps domain, served by the API)

Not part of the per-client front end, but their text follows the client's notice and wording: privacy notice (classification, notice in English and Arabic, purpose, Continue · متابعة), no access (Request access / Access requested), expired (date, owner), taken down (owner), not published yet, app not found, account not active, access cannot be checked right now.

The app itself opens in a frame of a small platform page (the shell, `static/shell.html`) that shows nothing of its own. The shell lets the frame load only that app's pages, so an app cannot leave for another address with data. Links to other sites inside an app do not open.
