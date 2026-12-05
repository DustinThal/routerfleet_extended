# RouterFleet Helm chart

Deploys RouterFleet (Django application, nginx sidecar, PostgreSQL, scheduler,
monitoring and an optional backup CronJob) on Kubernetes.

The chart is written to run on a small single-node k3s as well as on a company
cluster. The differences are values, not templates.

## Install

```bash
# k3s at home
helm install routerfleet ./charts/routerfleet -f ./charts/routerfleet/values-home.yaml \
  --namespace routerfleet --create-namespace

# company cluster: copy values-company.yaml and fill in the placeholders
helm install routerfleet ./charts/routerfleet -f my-company-values.yaml \
  --namespace routerfleet --create-namespace
```

Before installing, change `serverAddress` and `ingress.hosts` to the name the
installation is reached at. The application derives `ALLOWED_HOSTS` and
`CSRF_TRUSTED_ORIGINS` from `serverAddress`. If the ingress listens on a
non-standard port (a NodePort, for example), include it in `serverAddress`
(`routerfleet.example.com:32416`) so the CSRF origin matches; the ingress
`host` itself must be a DNS name — Kubernetes rejects an IP address there.

`serverAddress` may be `localhost:8080` together with `ingress.enabled=false`
for a first test through `kubectl port-forward`.

## What the chart creates

| Resource | Notes |
|---|---|
| Deployment (app + nginx sidecar) | One pod; Django and nginx share an `emptyDir` for the collected static files |
| Service `routerfleet` | Fixed name: the scheduler and monitoring images call `http://routerfleet:8001` |
| StatefulSet + headless Service | PostgreSQL 16.11 with a PVC, unless `postgresql.enabled=false` |
| Deployment (scheduler) | Runs the cron container; it calls the app's `/cron/` endpoints |
| Deployment (monitoring) | `fping`, needs `NET_RAW`; set `monitoring.hostNetwork=true` if ICMP needs the host network |
| CronJob (backup) | Optional: `pg_dump` plus the `app_secrets` archive on a PVC |
| Secret (app secrets) | `secret_key`, `encryption_key`, `setup_token`, `cron_secret`, `monitoring_key` |

Migrations and `collectstatic` run in an init container. The application runs
with one replica and `strategy: Recreate`; see the comments in `values.yaml`.

## Secrets

Without `appSecrets.existingSecret`, the chart generates the five keys on the
first install and keeps the Secret across upgrades (`lookup` plus
`helm.sh/resource-policy: keep`). That is convenient for a home installation,
but the Secret is then the only copy of the encryption key.

For a production installation, create the Secret from your secret store and
set `appSecrets.existingSecret`:

```bash
kubectl -n routerfleet create secret generic routerfleet-app-secrets \
  --from-literal=secret_key="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')" \
  --from-literal=encryption_key="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
  --from-literal=setup_token="$(python -c 'import uuid; print(uuid.uuid4())')" \
  --from-literal=cron_secret="$(python -c 'import uuid; print(uuid.uuid4())')" \
  --from-literal=monitoring_key="$(python -c 'import uuid; print(uuid.uuid4())')"
```

Back up that Secret with the database. The `encryption_key` is required to read
the stored router passwords.

**GitOps warning.** The generated-secret path uses Helm's `lookup` to keep the
values across upgrades. Argo CD, Flux and any workflow that renders with
`helm template` do not have a live cluster during rendering, so `lookup` returns
nothing and the encryption key would change on every sync. For those workflows
`appSecrets.existingSecret` (and `postgresql.auth.existingSecret`) are required.

## PostgreSQL

- `postgresql.enabled=true` (default): one PostgreSQL StatefulSet with a PVC.
  Suitable for home and small installations; there is no failover.
- `postgresql.enabled=false`: set `externalDatabase.host`, `port`, `database`,
  `username` and either `existingSecret` (key `password`) or `password`. This is
  the path for a company-managed database.

## Ingress and TLS

The chart terminates TLS at the ingress. Set `ingress.className` (for example
`traefik` on k3s, `nginx` in many company clusters), the host, and either a
`tls` secret or a cert-manager annotation. The nginx sidecar speaks plain HTTP
on port 8080 inside the pod.

## Images

The default images are the fork's published images:

- `ghcr.io/dustinthal/routerfleet`
- `ghcr.io/dustinthal/routerfleet-cron`
- `ghcr.io/dustinthal/routerfleet-monitoring`
- `ghcr.io/dustinthal/routerfleet-nginx` (used with a custom command; the
  ingress terminates TLS)

The published images are currently `linux/amd64`. An installation on a
Raspberry Pi (arm64) needs a multi-arch build first; the build workflow has to
add `platforms: linux/amd64,linux/arm64`.

## Tested on

The chart was installed and upgraded on a kubeadm v1.32.13 cluster with three
control-plane nodes (no taints), Calico, ingress-nginx and a Ceph RBD default
StorageClass:

- install and several upgrades, including the `lookup`-kept application
  secret (the encryption key stayed the same); the scheduler and monitoring
  deployments use `Recreate`, so an upgrade does not run two cron callers or
  two monitors at once;
- both PVCs and the backup PVC bound, migrations and `collectstatic` ran;
- scheduler `/cron/` calls returned 200, monitoring recovered after the app
  restart and fetched the (empty) router list;
- the backup CronJob was run manually and produced the database dump and the
  secrets archive;
- the first administrator was created with the setup token, login and the
  dashboard, router list, status and message-center pages returned 200;
- ingress-nginx routed the request to the application by its configured host.

The images used by that test were the published `latest` images, which predate
the SMTP/ntfy, sorting and RouterOS 6 commits in this repository. A new image
build is needed to see those changes in the cluster.

### Upgrading from the first chart version

The first chart version created the scheduler and monitoring Deployments with
the API-defaulted `RollingUpdate`. The chart now uses `Recreate` so an upgrade
cannot run two schedulers at once. Kubernetes keeps the defaulted
`spec.strategy.rollingUpdate` field on those older objects, and `Recreate`
rejects it, so an upgrade from that version needs a one-time patch:

```bash
kubectl -n <namespace> patch deployment <release>-scheduler \
  --type=merge -p '{"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}'
kubectl -n <namespace> patch deployment <release>-monitoring \
  --type=merge -p '{"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}'
```

New installations do not need this.

## Known limitations

- One application replica only. Sessions are stored in the database and media
  on a ReadWriteOnce volume; the init container runs migrations.
- The scheduler and monitoring images contain the URL `http://routerfleet:8001`.
  Keep `internalServiceName: routerfleet` unless you rebuild them.
- The chart does not install an ingress controller, cert-manager or a storage
  provisioner; the cluster is expected to provide them.
- The images run as root, as they do under Docker Compose. A namespace with
  Pod Security Admission `restricted` will refuse them; `baseline` works only
  if it allows `NET_RAW` for the monitoring container. The company values
  assume the platform permits this or runs the monitoring container outside
  the cluster.
- The application's entrypoint writes the database password into a Python
  file. A generated password is alphanumeric; if you bring an external
  database password, avoid single quotes and backslashes (a pre-existing
  limitation of the entrypoint, not of the chart).
- On k3s at home, add the ingress host to your DNS or `/etc/hosts`; the chart
  does not create a name.
