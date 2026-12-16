# Keycloak realm (development and tests)

`realm-dev.json` is a **development** realm: local test users, one shared password
(`MARSA_DEV_PASSWORD`), no directory link. Keycloak replaces `${...}` placeholders
from environment variables at import.

A real install does not import test users. It creates the `marsa` realm with:

| Item | Setting |
|---|---|
| Identity provider | The client's Entra ID (OIDC or SAML) or AD (LDAP user federation) |
| Roles | `marsa-admin`, `marsa-auditor`, `marsa-data-owner`, `marsa-power-user`, mapped from directory groups |
| Clients | `marsa-portal` (public, PKCE S256) and `marsa-apps` (confidential, PKCE S256, service account with `view-users`, `query-users`, `query-groups` for viewer-list search) |
| Groups claim | Group membership mapper (`groups`, short names) on both clients |
| Sessions | Idle 15 min, max 10 h (working defaults, NFR-19) |
| MFA | From the client's SSO; else a required OTP / WebAuthn flow for `marsa-admin` (HD-08) |
| Install accounts | Bootstrap admin removed after install; one break-glass admin in the vault (NFR-20) |

The Terraform / Ansible scripts and the install checklist apply these settings.
