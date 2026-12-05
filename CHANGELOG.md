# Changelog

All notable changes to this fork are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). This fork has no
numbered releases yet, so the entries are grouped by date.

## Unreleased

### Added

- **Email (SMTP) notification channel** with host, port, STARTTLS/SSL, sender,
  optional username/password and recipient. The server certificate is
  verified; a self-signed relay can opt out. The test button and the cron
  delivery share the sending code.
- **Self-hosted ntfy**: the ntfy channel accepts a base URL and an access token
  (sent as a Bearer header); an empty server keeps `https://ntfy.sh`.
- **Helm chart** in `charts/routerfleet/`. It deploys the application with an
  nginx sidecar, PostgreSQL (or an external database), the scheduler, the
  monitoring container and an optional backup CronJob. `values-home.yaml`
  covers a single-node k3s; `values-company.yaml` is the starting point for a
  company cluster. Migrations and `collectstatic` run in an init container;
  the application's five secrets are generated once and kept across upgrades,
  or supplied through an existing Secret.

### Changed

- The Helm chart's scheduler and monitoring deployments use `Recreate`, so an
  upgrade cannot briefly run two schedulers (two sets of `/cron/` calls) or
  two monitoring containers.
- **Router list sorting** treats IPv4 addresses and `YYYY-MM-DD HH:MM:SS`
  timestamps as values, so `.2` sorts before `.100` and dates sort
  chronologically. The DataTables pages that show links keep working because
  the cell text is used.

### Fixed

- **RouterOS 6 backups** use `hide-sensitive` instead of `show-sensitive` when
  the backup profile enables sensitive data. RouterOS 7 keeps
  `show-sensitive`. The version is read from the router information record or
  asked over the existing SSH session.

## 2026-12-05

### Added

- **Single sign-on with Keycloak / OpenID Connect.** A new **SSO / Keycloak**
  page (permission level 50) configures any OIDC provider from the web
  interface: issuer URL, client ID and secret, scopes, claim names, group
  mappings, user creation, local-login fallback and the login button. The
  authorization, token, userinfo, JWKS and end-session endpoints are read from
  the provider's discovery document, so nothing has to be duplicated into
  `.env` or an image layer. The client secret is encrypted with the same Fernet
  key as the stored router passwords and is redacted in the audit log.
- Group names are mapped to permission levels (`routerfleet-admins` 50,
  `routerfleet-managers` 40, `routerfleet-operators` 20, `routerfleet-viewers`
  10), with full Keycloak paths accepted. A first login links the local user to
  the stable `issuer` + `sub` pair; later logins and group changes update the
  account and its ACL level.
- The local username/password form stays as the break-glass path and can be
  switched off. Signing out uses RP-initiated logout, so the Keycloak session
  ends as well.
- `scripts/backup_routerfleet.ps1` and `scripts/backup_routerfleet.sh` dump
  PostgreSQL and archive `/app_secrets` together, because the encryption key is
  required to read the stored router credentials.
- A Django test suite covering the scheduler, task claims and aborts,
  monitoring authorization, encrypted SSH keys, host-key round trips, the
  RouterStatus/BackupSchedule signal and the SSO configuration, discovery,
  claim mapping and login page. 23 tests pass against PostgreSQL.

### Changed

- The production compose files build the local images instead of pulling the
  old published ones, and the dependent services wait for the application to
  become healthy.
- Container images are pinned to `postgres:16.11`, `nginx:1.31-alpine`,
  `python:3.12-slim-bookworm` and `ubuntu:24.04`.
- HTTPS is the production default (`HTTPS_REDIRECT_POLICY=always`). The nginx
  entrypoint generates a self-signed certificate with a SAN for
  `SERVER_ADDRESS`; HSTS is exported only when `HSTS_ENABLED=true`, so the
  self-signed setup cannot lock a browser out.
- `localhost` and `127.0.0.1` always answer and are trusted for forms, in
  addition to the configured `SERVER_ADDRESS`.

### Security

- The `/cron/` endpoints require a shared secret generated into
  `/app_secrets`, in addition to the network isolation. A call without the
  secret answers 404.
- nginx limits `/accounts/login/` to 5 requests per minute per address, on top
  of the application's per-worker throttle.
- Healthchecks were added for the application, PostgreSQL and nginx.

## 2026-12-04

### Security

- Fleet Commander tasks, schedule jobs and backups are claimed atomically with
  a token before they execute, so a second cron tick cannot send a firmware
  install or a backup twice. Aborted and stale running tasks are handled and
  the final result write is guarded by the claim token.
- SSH host keys are pinned on first use (TOFU); `manage.py trust_ssh_host_key`
  manages the pins. SSH private keys and message/integration tokens are
  encrypted at rest.
- Monitoring status changes require an operator level and a POST (the
  monitoring container keeps using its key). Toasts escape router names,
  backup results and message text before AdminLTE inserts them as HTML,
  closing a stored-XSS path.
- Destructive user, message, integration, import and backup actions are POST
  with CSRF; a plain GET only renders the confirmation form. The router delete
  requires an explicit second POST before it removes the backup history.
- The first administrator needs the setup token (or a localhost request).
- `SECRET_KEY` is persisted, secure cookies and HSTS are enabled outside
  `DEBUG`/`HTTPS_REDIRECT_POLICY=never`, and nginx no longer redirects to a
  forged `Host` header.
- Outbound HTTP and SSH calls have timeouts.

### Fixed

- Editing a schedule, or switching a command or variant off, now aborts the
  tasks it had already dispatched; the executor refuses a task whose command
  or variant is no longer enabled. A single-run schedule now really has a next
  run at its start time.
- The shipped RouterOS update payload uses the space form of the menu path, so
  it works on RouterOS 6 as well as 7. Existing variants are rewritten by
  migration `0013`, and the bootloader command verifies the result after the
  reboot.
- The `ScheduleDefaults` name column is 32 characters, so creating the default
  row no longer fails on PostgreSQL.
- A missing backup profile no longer aborts the whole backup queue; retention
  and `max_retry` reject values that would silently delete data or skip the
  first run.
- `RouterStatus` and `BackupSchedule` are backfilled; saving a router no longer
  drops a due backup; pending backups are not deleted by retention.
- The daily status report is no longer blocked by a missing backup channel,
  and the status page uses the bundled Chart.js instead of an unversioned CDN.
- The debug backup endpoint and the WireGuard launcher require an appropriate
  ACL, and message errors no longer store the channel token.

### Changed

- The executor writes `payload_executed` before the payload runs, so a worker
  that dies during an update does not send the install a second time;
  gunicorn's timeout covers the 600 s update verification and the 900 s
  RouterBOARD verification.
