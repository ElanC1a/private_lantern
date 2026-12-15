# Deployment

GitLab CI builds both images and deploys them to the course's Kubernetes cluster with the
[generic helm chart](https://gitlab.inf.ethz.ch/ou-ivia/generic-helm-chart) (OCI at
`harbor.ivia.ch`). Owner: Glib. Files: `.gitlab-ci.yml`, `helm/values.yaml`,
`helm/unlock-release.sh`, `helm/watch-rollout.sh`, the `Dockerfile` of `frontend/` and `backend/`.
Why it is set up this way: design decisions
22
and 23.

## Hosts

```
Browser ──HTTPS──▶ frontend ingress: nginx with the static React build      https://<project>.<BASE_URL>
       └──HTTPS──▶ backend ingress: FastAPI (backend/main.py)              https://be.<project>.<BASE_URL>
                   /api/...  and the live session under /live/http/scans/{id}/...
```

The app calls the backend at `https://be.<its own host>` (`frontend/src/api/config.js`); there is no
reverse proxy in the frontend image. `<project>` is the project name, shortened to 30 characters and
lower-cased.

## Pipeline

Deploy jobs run only on `main`. A newer pipeline on `main` cancels an older one still preparing or
building, so merging several MRs in a row deploys once; `deploy-app` itself is never interrupted.
CI builds and deploys; it runs no tests.

1. **prepare** — `export-environment` derives the shortened project name, `RELEASE_NAME`, the
   registry image path and the hostnames (`URL_FRONTEND`, `URL_BACKEND`).
2. **build** — `build:buildah` builds and pushes `frontend` and `backend` (runner tag
   `ivialab-student-cluster`), tagged with the commit (so the deploy runs exactly this build and the
   pods restart) and as `latest`; layer cache in the registry; 10 min limit, 2 retries.
3. **deploy** — `deploy-app` (one at a time, `resource_group: production`):
   1. `helm/unlock-release.sh` frees a release that a killed helm left locked (`pending-upgrade`
      older than 70 min), by rolling back to the newest deployed revision.
   2. `helm upgrade --install` of release `${RELEASE_NAME}` with chart version `HELM_CHART_VERSION`
      (4.10.0), `helm/values.yaml`, and `--set` for the image repositories and tags, the ingress
      hosts, the backend's `CORS_ORIGINS` (`https://${URL_FRONTEND}`) and its `ADMIN_TOKEN` (the CI/CD
      variable of that name). No `--wait` and no
      `--atomic`: Kubernetes starts the pods for as long as a busy cluster needs (moving the volume,
      pulling the image) instead of helm undoing everything at its timeout.
   3. `helm/watch-rollout.sh` prints the pods and their latest events every minute until the
      Deployments are up, and fails the job after 45 min (`ROLLOUT_WATCH_MINUTES`) without undoing
      anything.

| CI/CD variable | What |
|---|---|
| `BASE_URL` | DNS suffix of the public hosts (e.g. `xaiml26.ivia.isginf.ch`) |
| `KUBECONFIG_B64` | base64 kubeconfig for the deploy job |
| `K8S_NAMESPACE` | target namespace |
| `CI_REGISTRY_USER` / `CI_REGISTRY_PWD` | registry login (Buildah and `helm registry login`) |
| `ADMIN_TOKEN` | the backend's admin token (masked, protected): `DELETE /purge` and `GET /api/scans` need it as `Authorization: Bearer <token>`, and so does `GET /api/comparisons` without a filter (every comparison), `backend/tools/pull_scans.py` sends it ([api](../backend/api/README.md#admin-routes)). Not set or empty: the first two answer 404, as if they did not exist, and the comparisons list without a filter stays 400 `filter_required`. Use letters and digits only (`openssl rand -hex 32`): `--set-string` would split a value at a comma. |

## Helm values

One release with two components (`components.frontend`, `components.backend` in
`helm/values.yaml`), health checks on `/healthz`.

- **Backend volume:** a 10 Gi `ReadWriteOnce` PVC (`longhorn`) at `/data`, where the image keeps
  `/data/scans`, `/data/comparisons` and `/data/models` (the twin's model). Scans survive deploys.
  With a volume one node mounts, the backend uses the `Recreate` strategy: a deploy stops the old
  pod first, and jobs running then are marked `failed` (`internal_error`) and can be processed again.
- **Backend ingress annotations:** `proxy-body-size: 512m`, read and send timeouts of 3600 s,
  `client-body-timeout: "3600"`, `proxy-request-buffering: "off"`. **The ingress does not apply
  them:** request bodies over 8 MiB are refused with a 413 that carries no CORS header, bodies are
  buffered, the body timeout stays at 60 s (measured 8 Dec). The app therefore sends everything large
  in 8 MiB parts. Whether the cluster runs the F5 `nginx.org` controller (the `Server: nginx/1.31.10`
  header suggests it) or the chart drops the annotations is an open question for the cluster's
  admins; the timeouts above may not hold either. Full account:
  design decision 22.
- **Images:** each commit has its own tag, so `pullPolicy: IfNotPresent`.

## Working with the deployed server

- Copy deployed scans into a local scans folder: `backend/tools/pull_scans.py --token <ADMIN_TOKEN>`
  ([backend](../backend/README.md#pull-scans-from-the-deployed-server)).
- A scan can be downloaded as a zip from its page (or `GET /api/scans/{id}/bundle`) and imported into
  another server from My scans.
