# RouterFleet

Welcome to **RouterFleet** - the next step in centralized router backup and management. This open source project is designed to revolutionize the way we handle backups and configurations for routers and network equipment, focusing primarily on simplifying and securing network management tasks.

## Introduction

**RouterFleet** is developed with the aim of easing the management of a fleet of devices, particularly focusing on Mikrotik devices during its initial launch phase. This project is a testament to countless hours of dedication towards developing a system that not only simplifies but also secures network management tasks across various devices.

## About this fork

This repository is a fork of [eduardogsilva/routerfleet](https://github.com/eduardogsilva/routerfleet) (forked at `d9e2aa4`) that continues the project with the work described below. Everything RouterFleet does is still here, and the deployment and upgrade instructions in this README already point at this fork's files and images. See [CHANGELOG.md](CHANGELOG.md) for what changed and when.

## Production deployment

The development stack (`docker-compose-dev.yml`) builds the images locally and is convenient for trying things out. For a deployment that is meant to stay, use `docker-compose.yml` with a `.env` of its own:

- Set a stable `SERVER_ADDRESS` (a DNS name is better than an IP), a strong `POSTGRES_PASSWORD`, and a strong first administrator password.
- Use `HTTPS_REDIRECT_POLICY=always`. The nginx container generates a self-signed certificate with a SAN for `SERVER_ADDRESS` when no certificate is mounted. For a trusted certificate, put `nginx.pem` and `nginx.key` into the `https_cert` volume before starting nginx. Only set `HSTS_ENABLED=true` when that certificate is trusted.
- The scheduler and the application share `/app_secrets/cron_secret`; the cron endpoints refuse a call without it. Do not publish the application's port `8001`.
- The app and PostgreSQL have Docker healthchecks; the scheduler, monitoring and nginx wait for the application to become healthy.
- The containers are pinned to specific image tags (`postgres:16.11`, `nginx:1.31-alpine`, `python:3.12-slim-bookworm`, `ubuntu:24.04`). Update them deliberately and rebuild.

**Back up the database and the secrets together.** The secrets archive contains `ENCRYPTION_KEY`, the cron secret and the setup token; without it the encrypted router passwords and tokens in a database dump cannot be read.

```powershell
# Windows, running from the repository root
.\scripts\backup_routerfleet.ps1 -ComposeFile docker-compose.yml
```

```bash
# Linux
./scripts/backup_routerfleet.sh docker-compose.yml
```

Schedule that script (Windows Task Scheduler, cron, or a systemd timer) and store the `.sql` and the `routerfleet-secrets-*.tar.gz` together, outside the Docker volumes.

## What this fork adds

### Verified commands

Up to now a command counted as successful as soon as the router answered, which says nothing about the result: a device that reboots while it is being updated never returns an exit code at all, and a failed download does not necessarily make the install fail either.

A command variant can now define **verification commands** and the **result they have to show**. The verification runs after the payload and decides whether the task was successful:

- The payload runs **once**. A retry only verifies again, so a device that reboots in the middle of an update is never updated twice.
- Verification is repeated until the command's *verify timeout* has passed (default 300 s, one attempt every 30 s), which gives a rebooting device time to come back online.
- Every line of the expected result has to be found in the output of the verification commands. Regular expressions work, so `installed-version: 7\.1[67]\..*` is a valid expectation.
- Three placeholders are filled in from what RouterFleet knows about the router:
  - `{{ current_version }}` — the version the device runs
  - `{{ available_version }}` — the version RouterFleet read from the device's update channel
  - `{{ expected_version }}` — the version the payload itself reported as being offered (see below)
- A placeholder with no value fails **immediately** with a hint, instead of sitting in the queue until the verify timeout expires, so an expectation using `{{ current_version }}` or `{{ available_version }}` cannot pass on a router whose information was never read out. `{{ expected_version }}` needs no stored information — it comes from the payload itself.
- A task whose result was verified queues an information update, so the new version shows up in the router list right away.

The command details page shows the verification of every variant, the job details page and the device page mark the tasks whose result was verified, and the task details page shows the output the verification saw.

### Update commands that survive a channel change

The shipped update command changes the update channel (`/system package update set channel=long-term`). The version RouterFleet has stored for a router was read while that router was still on its **old** channel, so comparing the installed version against it reported a perfectly successful update as failed.

The update payload therefore reports the version the router offers **after** the channel was set:

```
/system package update set channel=long-term
/system package update check-for-updates
:delay 5s
:put ("expected-version=" . [/system package update get latest-version])
/system package update download
/system package update install
```

The menu path is written with spaces rather than slashes. RouterOS 6 reads the slash form of a command as a menu path and answers `expected command name`, so the slash form only worked on RouterOS 7; the space form works on both, and a variant belongs to a router type rather than to an OS version. Existing update payloads are rewritten by migration `0013`.

with the expectation `installed-version: {{ expected_version }}`. A payload that does not report an expected version fails right away with a hint how to add the line.

Commands that already exist are upgraded by data migrations when you upgrade. Every RouterOS command whose payload uses the package update gets the verification and a 600 s verify timeout (so a device that reboots during the install has time to come back), and a payload that installs a package also gets the `expected-version` line and the `{{ expected_version }}` expectation. A payload you wrote yourself is never replaced — the missing line is inserted into it — and a variant that defines its own verification is left alone.

### Stopping a running job or task

A job that was going wrong could only be waited out. The job list, the job details and the task details now offer a stop button (confirm by typing `abort`), which sets the tasks that have not finished yet to *aborted*.

The executor notices the abort and stops the payload before its next command — an update that was stopped during the download does not install afterwards. A command that is already running on the router cannot be interrupted from another process, so the abort takes effect before the next command or verification.

The same change fixes the run count: every execution used to increment the retry count, including the attempts of a verification, so a task with `max_retry 3` could show a run count of 8. Only a run of the payload counts as a retry now; the verification attempts are counted separately and bounded by the verify timeout. `max_retry` is the number of attempts a command makes in total, the first run included.

**The device in a job leads to its settings.** A task list is where a command that went wrong is looked at, and what is wanted next is the device itself — its address, to connect to it. The name of the router in the task list of a job, and on the task details page, is a link to its settings, the same page the router list opens. A task outlives its router: the row keeps the name the device was run under, and a device that is gone has no page to open and stays plain text.

**Stopping a job does not stop the schedule that created it.** A schedule runs again, so a job that was stopped only stops one run: the schedule stays switched on and creates the next job when it comes around. The job details page says so while that is the case, with the next run and a link to the page where the schedule can be switched off.

**Switching a schedule off, deleting it, or changing it, stops what it has already started.** A schedule hands out a *job*, and the tasks of that job are performed one after the other by the cron — cancelling the schedule used to leave them pending, so the command still went out after it, which is not what cancelling a schedule means. The tasks that have not finished yet are set to *aborted* with the reason written on them, the job they belong to is finished, and the executor skips a pending task whose schedule is switched off. A schedule is also switched off by itself, with the same effect, when its command has no enabled variant or no device left to run on. **Editing** a schedule stops the run it has already handed out as well: that run belongs to the configuration from before the change, and leaving it pending made a save look like it had triggered the schedule.

**Switching a command or a variant off stops its queued work.** Disabling a command only kept the next schedule from making a job; tasks that were already pending still went to the devices. The switch now aborts them, and the executor refuses a task whose command or variant has been switched off in the meantime. This also covers the window in which the executor has already picked a task up: its status is no longer written back over an abort.

**A single run really is a single run.** A schedule with an empty repeat interval or `0` used to have no `next_run` at all, so it never executed. It is now due at its start time, has no next run after it has run or was missed, and can be scheduled again by giving it a new start time.

**A run that was missed is not performed late.** The scheduler asks every minute whether a schedule is due, and a schedule is only ever waiting for a moment in the future when it is written — so one that lies behind means nothing was running when its moment came: the application was down, the scheduler container was stopped, a tick never arrived. That run does not happen afterwards, because a command is meant for a moment of the day: one that was set for three in the morning is not the same thing sent at nine, with the devices in use. The missed moment is recorded on the schedule and shown in the list of schedules, and the schedule carries on with its next run — on its own grid, so a daily schedule that was missed this morning runs tomorrow morning, not twenty-four hours from whenever something looked again. A schedule that has no repeat left and was missed has no next run at all. The window is two minutes; an installation whose scheduler asks less often can set `SCHEDULE_LATE_LIMIT_MINUTES`. Backups are deliberately not treated this way — a nightly backup that did not happen is wanted as soon as possible, a command is not.

**The endpoints under `/cron/` are not public.** They are called by the scheduler container on the internal network, on a loop, and they carry no authentication of their own — whoever reaches them makes the installation work. The shipped nginx does not pass them on and answers `404` for them, and the application refuses a request that arrived through a reverse proxy as well (it carries `X-Real-IP`, which the scheduler container does not set). A deployment that puts its own proxy in front, or publishes the application's port, has to keep those paths to itself.

### Router Manager

- **Bulk edit:** select routers in the list and press **Edit** to change port, username, password, SSH key, backup profile, monitoring, enabled state and internal notes for all of them at once. A blank field leaves the current value alone. The selection is handed over in a POST request and kept in the session, so editing a few hundred routers no longer overflows the URL length limit. This also fixed the same problem for *Groups* and *Run Command*.
- **Update Information:** the device page refreshes a router's information immediately and reports the result instead of only queueing it. The router list has an **Update Information** button for the selected routers. Queued-by-hand routers are served before the regular refresh queue, and the cron task works through the whole due queue for up to 50 seconds, so a manual refresh no longer takes hours.
- **Available version and upgrades:** during the regular information update RouterFleet now finds out what the device could be upgraded to. RouterOS asks its update server, OpenWrt is compared against its release index (only releases that still ship images for the device's board are offered), airOS stays empty. The version is shown on the device page and in the router list, highlighted when an upgrade is available.
- **Router list filters:** the **Filter** button opens a line of text fields under the column titles — one per column — and each one filters its own column as you type. **Show/Hide Columns** works alongside it. Hiding the filter row clears the filters, so the list is never filtered without a visible reason. The row of filters and what stands in them are remembered in the browser, so a reload comes back to the list you were looking at; a filter is remembered by the name of its column, not by its position, so it survives showing and hiding columns and it is picked up again when that column is shown once more.
- **Search terms:** what a column filter and the search box of the list understand. Everything is matched without regard to case.
  - `text` — the cell contains it.
  - `!text` — the cell does not contain it. `!7.16` shows every router that is not on 7.16. The term is taken literally, so a `.` or a `[` in it stays a character, and a bare `!` clears the search again.
  - `^pattern` — a regular expression of your own. A column filter matches it against the cell, so `^7\.1[67]` shows the routers whose version starts with 7.16 or 7.17; the search box looks for the pattern anywhere in the row, where an anchor at the start would only ever see the first column. `!^pattern` asks for the routers that do not match it.
  - `(empty)` — only meaningful in a column filter: the rows where this column has no value. That is an empty cell as well as the `---` this list writes where there is nothing, so `(empty)` in *Groups* finds the routers that are in no group. `!(empty)` is the other way round and shows the rows that do have a value.
  - A pattern that does not compile yet — `^(` on the way to `^(a|b)` — leaves the list as it stands and marks the box until the pattern is finished.
- **Router list colours:** the firmware version is green while it is on the OS version and red while it stayed behind it. The OS version is green while it is the version the router offers, red while an update is waiting, and yellow while there is no version to compare with (a device whose update check failed, or an airOS device, which has no update check). A device that was never read out has no versions at all and stays uncoloured. Each colour carries the reason in its tooltip.
- **Address links:** what a click on the address in the router list does is a setting of your own, under **My Settings** (the gear icon in the top right of every page): nothing, **Open with SSH** (`ssh://user@address:port`), **Open with Winbox** (`winbox://address`, RouterOS devices only) or **Show a menu (SSH / Winbox)**, where moving the mouse over the address opens a small menu with both. Devices that cannot offer an action stay plain text — a monitoring device and a device without a username for SSH, anything that is not a RouterOS device for Winbox. Passwords are never part of a link.
- **CSV export:** the button beside **Select All** writes the router list into a CSV file — the rows the current search shows (the search box, the column filters and the group are all respected), across all pages, in the order they are sorted in, and with the columns that are visible. The file carries a byte order mark, so Excel opens the umlauts and accents correctly, and its name carries the date.
- **Select All** now selects what the search shows, not every router in the list. Rows that the search filtered out stay in the page (hidden), so they used to be selected as well.

### Status page

The status page shows how the fleet stands with its OS versions: how many devices are **up to date**, how many are **missing an update** and how many have **no information** at all — a device that was never read out, one whose update check failed, or a device type that has no update check (airOS). The three numbers are the colours of the router list counted up, so the overview and the list can not tell two different stories. A device that is only monitored has no version at all and stays out of all three.

### Schedules that leave a device out

A command schedule can **exclude** devices and groups. An exclusion always wins, however a device came into the schedule: a device that is selected on its own, or that belongs to a selected group, is still not executed when it stands in an excluded group or was excluded itself. That is how a device that is in both a *Location* group that should run and a *Type* group that should not is left out — exclude the *Type* group and the device is no longer run, without taking it out of any group.

A single device is excluded the same way, without touching its groups. The list of schedules says what each one runs on (`3 devices, 1 excluded`), and a schedule whose every device is excluded is refused when it is saved instead of being left behind doing nothing. Remove an exclusion and the devices are picked up again on the next run.

### Schedule defaults

A schedule needs a moment to begin at and an interval to repeat in, and both are usually the same for all of them — the hour the maintenance window opens, the week it comes back. **Schedule Defaults** (from the Fleet Commander page) sets them once:

- **Default Start Time** — the time of day. A schedule that is created starts at the *next* time this comes around, so it does not begin in the past.
- **Default Repeat Interval** — `7d`, `24h`, `30m`, or empty/`0` for a single run.

Only the form of a **new** schedule is filled from here. Schedules that already exist keep the start time and the interval they were saved with, so changing a default never moves a job that is already set up.

Editing a schedule shows its start and end time again as well: they were written into the date/time fields in a form the browser does not accept, so they came up empty and the moment had to be typed in again for every change.

The same values can be set from the command line, which is also how an installation is configured from a script or a container:

```
python manage.py schedule_defaults                          # show what is in use
python manage.py schedule_defaults --start-time 03:00 --repeat 7d
python manage.py schedule_defaults --repeat 0               # new schedules run once
python manage.py schedule_defaults --reset                  # back to 03:00 / 7d
```

In the container that is `docker compose exec routerfleet python manage.py schedule_defaults --start-time 03:00 --repeat 7d`.

### What a backup changed

Every backup now records whether it brought a different configuration than the backup before it — the field the little branch icon in the backup list has been promising without anything ever filling it. A backup that failed to read a configuration is looked past, so the comparison always reaches the last configuration that was really seen, and the very first backup of a device is no change: it is the one the later backups are measured against, not a change of anything.

The **Router Manager** list has a **Last Config Change** column (`Show/Hide Columns`, it is off by default) with the moment the configuration of that device last changed, and `---` for a device whose configuration never did. The **backup overview** marks the backups that changed something.

Clicking either one opens the change **on the page you are on** — no page navigation — as a line by line diff against the backup before it, next to a button that opens the full comparison for a change longer than the three lines of context around it. Backups you already have are filled in when you upgrade: a migration walks the history of every device and applies the same rule.

### Passwords and secrets

Passwords are no longer stored in cleartext:

- `Router.password`, the password of an import task and the passwords inside an imported CSV are encrypted with [Fernet](https://cryptography.io/en/latest/fernet/) symmetric encryption. Everything that connects to a router keeps reading the plaintext, so nothing else had to change.
- Existing rows are encrypted by a migration when you upgrade.
- The import details page shows bullets instead of the password, and the stored copy of the uploaded CSV keeps the password column masked.

The encryption key is generated automatically the first time the container starts and is kept in the `app_secrets` volume (`/app_secrets/encryption_key`). There is nothing to configure — but **do keep a copy of that volume**: without the key the stored passwords can no longer be decrypted, and you would have to enter them again.

### Single sign-on with Keycloak / OpenID Connect

Signing in through an OpenID Connect provider is supported without putting anything into `.env`, an image layer or the repository. A user with permission level 50 opens **SSO / Keycloak** in the sidebar, enters the realm's issuer URL, the client ID and the client secret, and saves. The page then reads `/.well-known/openid-configuration` and fills in the authorization, token, userinfo and JWKS endpoints itself; nothing has to be typed twice.

The provider side needs a **confidential client** with these values:

- **Valid redirect URI:** `https://<your-routerfleet-host>/oidc/callback/`
- **Valid post logout redirect URI:** `https://<your-routerfleet-host>/accounts/login/`
- A **group membership mapper** that puts the groups into the token, with the claim name the page expects (`groups` by default).

Groups are mapped to RouterFleet permission levels: `routerfleet-admins` → 50, `routerfleet-managers` → 40, `routerfleet-operators` → 20, `routerfleet-viewers` → 10. Full Keycloak paths such as `/routerfleet-admins` work too — the last path segment is compared. A user in several groups gets the highest level; a user in none is refused unless **require group** is turned off. The same names and levels are editable on the page, so another provider and other group names work as well.

The first successful login creates a local user and links it to the provider's `issuer` + `sub` pair. Later logins are matched on that pair, not on the username or the email address, so renaming an account in Keycloak does not create a second RouterFleet user. Changing a user's groups changes the local permission level on the next login.

The local username/password form stays as the **break-glass path** and is on by default. It is hidden on the login page only when **local login** is turned off; the Django admin is not exposed by the container either, so turning it off really does leave SSO as the only way in. Keep it on unless you have another way back into the container (an existing session, or a shell) for the day Keycloak is unreachable. Signing out ends the Keycloak session as well (RP-initiated logout), so the next click on the SSO button asks for credentials again.

The client secret is encrypted at rest with the same Fernet key as the router passwords, is never rendered in the admin or the change log (which records `(set)` / `(empty)`), and is not part of a backup of the repository — a database backup *and* the `app_secrets` volume are both required to restore it.

### Notifications: Email (SMTP) and self-hosted ntfy

The message center has an **Email (SMTP)** channel next to CallMeBot, Telegram and ntfy. A channel carries the SMTP host, port, STARTTLS/SSL setting, sender address, optional username and password, and the recipient. The server certificate is verified by default; **Verify TLS certificate** can be turned off for a self-signed relay. The **Send test message** button and the cron delivery use the same code path.

The **ntfy** channel now accepts a self-hosted base URL (`https://ntfy.example.com`) and an access token, sent as `Authorization: Bearer`. Leaving the server empty keeps the previous behaviour and posts to `https://ntfy.sh`.

### Router list sorting

IPv4 addresses and timestamps in the router list (and the other DataTables pages) are sorted by value instead of by text: `192.168.1.2` now comes before `192.168.1.100`, and `2026-12-04 23:59:59` before `2026-12-05 00:00:00`. Cells that contain links are read by their text; host names and IPv6 addresses keep the normal text order.

### RouterOS 6 backups

The sensitive export flag follows the device: `show-sensitive` is used on RouterOS 7, `hide-sensitive` on RouterOS 6. The version comes from the router information record, or is asked over the SSH session that is already open. A RouterOS 6 backup with **sensitive** enabled no longer fails with `expected command name`.

### Import tool

A router group used in the CSV that did not exist aborted the whole import with `Router Group 'x' does not exist`. The import form now collects *every* missing group and asks about all of them at once: without the new **Create missing Router Groups automatically** checkbox the error lists each unknown group, with the box ticked the groups are created while the CSV is saved. They are created with `get_or_create`, so re-importing a CSV cannot create duplicates.

### Audit log

A new sidebar entry **Audit Log** holds two read-only histories, one tab each. Both are visible from permission level 50, the same level as the User Manager.

**Login History** records every attempt to sign in — successful or not — with the account, the moment, the address it came from and the browser or client it came from. A row whose session is still open is marked as such and is closed when the account signs out. A refused attempt is recorded with the name that was typed, including a name that belongs to nobody, which is how a run of attempts is noticed.

The address is read from `X-Real-IP` first, which the nginx of this project sets to the address of the connection itself. Without it the last entry of `X-Forwarded-For` is used — that is the one the proxy in front appended, and the only entry a client cannot have written — and the whole chain is stored beside the address, so what a client claimed can be read rather than believed. Hovering over the address shows it.

**A browser never sends the hostname of the device it runs on.** Nothing in HTTP, TLS or TCP carries it and JavaScript cannot read it, so the log records the address and the `User-Agent` line (operating system and browser, not a name). There is no reverse-DNS lookup: a PTR record says what DNS claims about an address, is often empty on a local network, and can hang.

**Change Log** records what was changed in the configuration and by whom: routers, router groups, SSH keys, backup profiles, Fleet Commander commands, variants, schedules and schedule defaults, message channels and settings, external integrations, and accounts together with their permission level. Each entry opens field by field — before and after — in the same popup the backup change uses, without leaving the page. A save that changed nothing writes nothing, so a job writing its own progress does not fill the log.

Work that is not a person's is not recorded row by row:

- A bulk operation — a retention sweep, a bulk edit, adding many devices to a group — is **one entry** that names what it was about and how many rows it touched.
- Things the application makes for itself, such as the default commands seeded when the Fleet Commander is first opened, are not recorded at all.

Passwords, private keys and tokens are compared on their real value and written as `(set)` or `(empty)`: the log proves that a secret changed without holding a second copy of it. Changes made from a management command appear as `command line` and changes made by the cron container as `cron`.

**Entries cannot be removed from the interface** — there is no button, the Django admin is registered read-only, and deleting a row in any other way is refused with an error naming the command below. That is deliberate: an audit trail the person being audited can clear is not one. Old entries are kept until you remove them yourself:

```
python manage.py prune_audit_log --older-than 365 [--dry-run] [--login-history | --change-log]
```

`--older-than` is a number of days and is required, so it cannot wipe the history by accident. Without a flag both logs are pruned.

### Kubernetes / Helm

A Helm chart lives in [`charts/routerfleet/`](charts/routerfleet/). It deploys the application with an nginx sidecar, PostgreSQL (or an external database), the scheduler, the monitoring container and an optional backup CronJob. Start with `charts/routerfleet/values-home.yaml` for a single-node k3s, or copy `charts/routerfleet/values-company.yaml` and fill in the ingress class, storage class, registry and database details the platform provides. The chart README explains the secrets, the fixed `routerfleet` Service name and the current limitations.

### Deployment

Docker images are built and published to `ghcr.io/dustinthal` by a GitHub Actions workflow on every push to `main`, and the compose files in this repository already use them. `docker compose pull` therefore picks up this fork's images, not upstream's.

**The machine's own names always answer.** The container writes `ALLOWED_HOSTS` from `SERVER_ADDRESS` alone, so the installation answered that one name and refused every other — including `127.0.0.1` on the machine it runs on — with a bare `400 Bad Request`, which reads like the application being down rather than like an address that was not configured. A browser keeps `localhost` and `127.0.0.1` apart even though they are the same installation, so both are allowed now whatever `SERVER_ADDRESS` says, and both are trusted for forms as well — without that second half, signing in from one of them would come back as a CSRF error. The configured address is still added on top, so nothing about a normal installation changes.

## Features

- **Centralized Backup Management:** Easily manage backups for your routers and network equipment from a single interface.
- **Backup diffing:** Compare backups to identify changes and track configuration history.
- **Multiple backup profiles:** Create multiple backup profiles to manage different schedules and retention polices.
- **Mikrotik Device Compatibility:** Initial support for Mikrotik devices with plans to expand based on community feedback.
- **Continuous Updates:** Regular updates to introduce new functionalities, performance enhancements, and bug fixes.
- **Integration with wireguard:** Integration with [wireguard_webadmin](https://github.com/eduardogsilva/wireguard_webadmin) to easily manage WireGuard VPNs.
- **Single sign-on:** Keycloak/OpenID Connect login with group-to-permission mapping, configured in the web interface, with the local login kept as a break-glass path.
- **Open Source:** Dive into the code, contribute, and be a part of a growing community.

## Screenshots
### Backup comparison view (diff)
Easily compare backups to identify changes and track configuration history.
![Backup comparison view](screenshots/backup-diff.png)
### Multiple Backup Profiles
Create multiple backup profiles to manage different schedules and retention policies.
![Multiple Backup Profiles](screenshots/backup-profiles.png)
### Router Details
View detailed information about your routers, including the complete backup history.
![Router Details](screenshots/router-details.png)
### User Management
Manage users and their permissions to ensure secure access to RouterFleet.
![User Management](screenshots/user-manager.png)


## Deployment Instructions

These steps will guide you through deploying the RouterFleet project:

### Step 1: Prepare the Environment

Create a dedicated directory for the RouterFleet project and navigate into it. This directory will serve as your working environment for the deployment.

```bash
mkdir routerfleet && cd routerfleet
```

### Step 2: Fetch the Docker Compose File

Download the appropriate `docker-compose.yml` file directly into your working directory to ensure you're using the latest deployment configuration. Choose one of the following based on your deployment scenario:

#### With Postgres (default setup)

This is the recommended setup for production environments. Download the `docker-compose.yml` that includes the Postgres database container:

```bash
wget -O docker-compose.yml https://raw.githubusercontent.com/DustinThal/routerfleet_extended/main/docker-compose.yml
```

#### Without Postgres (sqlite or remote database)

If you prefer to use SQLite or a remote database, download the `docker-compose-no-postgres.yml` file:

```bash
wget -O docker-compose.yml https://raw.githubusercontent.com/DustinThal/routerfleet_extended/main/docker-compose-no-postgres.yml
```

### Step 3: Create the `.env` File

Generate a `.env` file in the same directory as your `docker-compose.yml` with the necessary environment variables:

```env
# Configure SERVER_ADDRESS to match the address of the server. If you don't have a DNS name, you can use the IP address.
# A missconfigured SERVER_ADDRESS will cause the app to have CSRF errors.
SERVER_ADDRESS=my_server_address
DEBUG_MODE=False
# Choose a timezone from https://en.wikipedia.org/wiki/List_of_tz_database_time_zones
TIMEZONE=America/Sao_Paulo

# Available options are 'sqlite', 'postgres'
DATABASE_ENGINE=postgres
# If you want to use sqlite or postgres outside of docker, you should use docker-compose-no-postgres.yml
# and provide POSTGRES_HOST, POSTGRES_PORT below.
#POSTGRES_HOST=
#POSTGRES_PORT=
POSTGRES_DB=routerfleet
POSTGRES_USER=routerfleet
POSTGRES_PASSWORD=your_database_password
```

Adjust the variables according to your setup.

### Step 4: Run Docker Compose

If you are upgrading from a previous version, you should consider running ```docker compose pull``` to ensure you are using the latest images.

Start the RouterFleet services using Docker Compose:

```bash
docker compose up -d
```

### Step 5: Update SSL Certificates (Optional)

If you prefer to use your own SSL certificates instead of the auto-generated self-signed certificate:

- Access the `certificates` volume.
- Replace `nginx.pem` and `nginx.key` with your certificate files.

### Step 6: Access the Web Interface

Visit `https://yourserver.example.com` in your web browser to access the RouterFleet web interface. Remember, if you're using the self-signed certificate, you'll need to accept the certificate exception in your browser.

Following these steps will set up RouterFleet on your server, ensuring you're utilizing the latest configurations for optimal performance and security.

## Upgrade Instructions for RouterFleet

To maintain security, performance, and access to new features in RouterFleet, it's important to follow these steps when upgrading:


### Step 1: Prepare the Environment
  
   Begin by navigating to your routerfleet directory:
   ```bash
   cd path/to/routerfleet
   ```

### Step 2: Backup Database

   Before starting the upgrade, it's crucial to back up your database. This step ensures you can revert to the previous state if the upgrade encounters problems. For the database, we recommend manually running a `pg_dump` command to create a backup.
```bash
docker exec -e PGPASSWORD=your_password routerfleet-postgres pg_dump -U routerfleet -d routerfleet > /root/routerfleet-$(date +%Y-%m-%d-%H%M%S).sql
```

   Also back up the `app_secrets` volume, which holds the key that the router passwords in your database are encrypted with. A database backup without that key cannot restore the passwords. Compose prefixes the volume with the project name — the name of your `routerfleet` directory — so substitute yours (listed by `docker volume ls`) for `<project>`:
```bash
docker run --rm -v <project>_app_secrets:/secrets -v "$PWD":/backup alpine tar czf /backup/app_secrets-$(date +%Y-%m-%d-%H%M%S).tar.gz -C /secrets .
```

### Step 3: Shutdown Services

   Prevent data loss by stopping all RouterFleet services gracefully:
   ```bash
   docker compose down
   ```

### Step 4: Update Docker Compose File

   Download the latest `docker-compose.yml` file from the repository to ensure you're using the most recent version:
   ```bash
   wget -O docker-compose.yml https://raw.githubusercontent.com/DustinThal/routerfleet_extended/main/docker-compose.yml
   ```
   Alternatively, if you're using SQLite or a remote database, download the `docker-compose-no-postgres.yml` file:
   ```bash
   # (alternative) No postgres container 
   wget -O docker-compose.yml https://raw.githubusercontent.com/DustinThal/routerfleet_extended/main/docker-compose-no-postgres.yml
   ```

### Step 5: Update image files

   Pull the latest images to ensure you're using the most recent versions:
   ```bash
   docker compose pull
   ```

### Step 6: Run Docker Compose

   Start the RouterFleet services using Docker Compose:

   ```bash
   docker compose up -d
   ```

### Post-Upgrade Checks

   - **Verify Operation:** After the services start, access the web interface to ensure routerfleet functions as expected. Examine the application logs for potential issues.
   - **Support and Troubleshooting:** For any complications or need for further information, consult the project's [Discussions](https://github.com/DustinThal/routerfleet_extended/discussions) page or relevant documentation.

Following these instructions will help ensure a smooth upgrade process for your RouterFleet installation, keeping it secure and efficient.


## Contributing

As an open source project, RouterFleet thrives on community support. Whether you're a developer, a network engineer, or just someone interested in network management, there are many ways you can contribute:

- **Code Contributions:** Submit pull requests with bug fixes, new features, and improvements.
- **Feedback:** Share your experiences, suggest improvements, and help shape the future of RouterFleet.
- **Documentation:** Help improve the documentation to make RouterFleet more accessible to everyone.
- **Testing:** Report bugs, test new features, and help ensure RouterFleet is stable and reliable.


## Support and Community

Join our community to get support, share ideas, and collaborate:

- [GitHub Issues](https://github.com/DustinThal/routerfleet_extended/issues) for reporting bugs and feature requests.
- [Discussions](https://github.com/DustinThal/routerfleet_extended/discussions) for sharing ideas and getting help from the community.

Your support and involvement are crucial in shaping the future of RouterFleet. Let's make network management easier and more secure together!

## License

RouterFleet is released under the [MIT License](LICENSE). Feel free to explore, modify, and distribute the software as per the license agreement.

---

We look forward to your contributions and are excited to see how RouterFleet evolves with your help and feedback. Let's build a robust community around efficient and secure network management. Thank you for your support!
