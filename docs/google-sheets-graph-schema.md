# Google Sheets — Identity Graph Schema (v2)

This document defines the **required Google Sheets layout** for the Identity Graph feature.

**Status**: v2 (no encryption / no secure storage in this phase)

> IMPORTANT: Even though encryption is deferred, this Spreadsheet may contain secrets.
> Treat it as sensitive. Do NOT share broadly.

---

## Spreadsheet overview

One Spreadsheet contains:

- `INDEX` — optional, used for navigation + schema version
- `ENUMS` — optional, dropdown values for data validation
- `IDENTITIES` — required
- `LINKS` — required (identity -> service links)
- `ACCOUNT_LINKS` — recommended (account -> account links)
- `PROFILE_LINKS` — recommended (profile -> account links)
- `AUTH_METHODS` — recommended (API/browser auth inventory)
- `ACCOUNT_AUTH_LINKS` — recommended (account -> auth method bindings)
- `SVC_*` — 0..N service sheets (each service = one sheet)

### What `Init schema` creates now

When you run **Init schema** from the app:

- required sheets are created if missing: `INDEX`, `ENUMS`, `IDENTITIES`, `LINKS`, `ACCOUNT_LINKS`, `PROFILE_LINKS`, `AUTH_METHODS`, `ACCOUNT_AUTH_LINKS`
- if there are no `SVC_*` sheets yet, `SVC_DEFAULT` is created automatically
- header rows are written for all initialized sheets
- lightweight table formatting is applied (frozen header row, header style, basic filter, auto-sized columns)

### Naming rules

- Service sheets MUST be named `SVC_<ServiceName>` (prefix `SVC_`).
- `IDENTITIES`, `LINKS`, `ACCOUNT_LINKS`, `PROFILE_LINKS`, `AUTH_METHODS`, `ACCOUNT_AUTH_LINKS` are matched case-insensitively.

---

## INDEX (recommended)

Used for:

- schema version
- links to service sheets

Recommended cells:

- `A1`: `schema_version`
- `B1`: `1`

---

## IDENTITIES (required)

One row = one **identity account** (e.g. Gmail).

### Required columns

- `identity_id` — stable unique id (string)
- `login` — email/username

### Optional columns

- `provider`
- `status`
- `password`
- `cookies`
- `tags`
- `note`
- `updated_at`

---

## LINKS (required)

One row = one **link** (edge) Identity -> ServiceAccount.

### Required columns

- `from_identity_id`
- `to_service_sheet` — must equal a sheet name like `SVC_TikTok`
- `to_service_account_id`

### Strongly recommended

- `link_id` — stable unique id (UUID)
- `is_primary` — TRUE/FALSE

### Optional

- `link_type` — oauth/password/recovery/phone/unknown
- `status` — ok/broken/unknown
- `confidence` — manual/inferred/imported
- `note`
- `updated_at`

### Primary rule

For each `(to_service_sheet, to_service_account_id)` there should be **0 or 1** primary link (`is_primary=TRUE`).
Multiple non-primary links are allowed.

---

## ACCOUNT_LINKS (recommended)

One row = one **account -> account** relation edge.

### Required columns

- `account_link_id`
- `from_account_provider`
- `from_account_login`
- `to_account_provider`
- `to_account_login`
- `link_type`

### Optional columns

- `is_primary`
- `status` — ok/broken/unknown/deleted
- `confidence` — manual/inferred/imported
- `source_system`
- `source_ref`
- `tool_call_id`
- `correlation_id`
- `updated_at`

---

## PROFILE_LINKS (recommended)

One row = one **profile -> account** relation edge.

### Required columns

- `profile_link_id`
- `profile_alias`
- `account_provider`
- `account_login`
- `relation_type`

### Optional columns

- `profile_path`
- `status` — active/inactive/deleted
- `source_system`
- `source_ref`
- `tool_call_id`
- `correlation_id`
- `updated_at`

---

## AUTH_METHODS (recommended)

One row = one authentication method (API key/browser session/OAuth token/device flow).

### Required columns

- `auth_method_id`
- `auth_type` — `api_key` / `browser_session` / `oauth_token` / `device_flow`
- `provider`

### Optional columns

- `principal_provider`
- `principal_login`
- `secret_ref` (**reference only, never raw secret**)
- `key_fingerprint`
- `client_name`
- `scopes`
- `status`
- `expires_at`
- `source_system`
- `source_ref`
- `tool_call_id`
- `correlation_id`
- `updated_at`

---

## ACCOUNT_AUTH_LINKS (recommended)

One row = one binding from account to auth method.

### Required columns

- `account_auth_link_id`
- `account_provider`
- `account_login`
- `auth_method_id`
- `channel` — `api` / `browser` / `cli`

### Optional columns

- `client_name`
- `profile_alias`
- `is_primary`
- `status`
- `source_system`
- `source_ref`
- `tool_call_id`
- `correlation_id`
- `updated_at`

---

## SVC\_\* (service sheets)

One row = one **service account**.

### Required columns

- `service_account_id`
- `login`

### Optional columns

- `status`
- `password`
- `cookies`
- `profile_id`
- `tags`
- `note`
- `updated_at`
- `primary_identity_id` (shortcut only; graph truth is LINKS)
