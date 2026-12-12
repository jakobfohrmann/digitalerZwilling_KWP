# Betrieb: Staging und Produktion

Aufbau nach dem Vorbild von `scc/allris-gpt` (dort `ops/README.md`).

| | Staging | Produktion |
|---|---|---|
| Karte | https://eneka-staging.jakobfohr.de (Login) | https://eneka.jakobfohr.de (öffentlich) |
| Pipeline-Dashboard | https://eneka-dashboard-staging.jakobfohr.de (Login) | https://eneka-dashboard.jakobfohr.de (Login) |
| Server-Ordner | `/srv/jaki/stacks/eneka-staging/` | `/srv/jaki/stacks/eneka/` |
| Ports | 5571 Karte, 5566 Dashboard | 5561 Karte, 5574 Dashboard, 5562 Adminer |
| kommt durch | jeden Merge auf `master`, oder Knopf `staging:review` im MR | `ops/release.sh` (Tag `vX.Y.Z`) |

Login über Authentik (login.tarulo.de): `authentik Admins` und Gruppe `eneka-users`.

## Ablauf

1. Issue anlegen, Branch dazu, MR öffnen (`Closes #<nr>`).
2. Optional im MR: Job **staging:review** starten. Baut den Branch und spielt
   ihn auf Staging, bis zum nächsten Merge oder Knopfdruck.
3. Merge auf `master`: CI baut `:<commit>` und spielt es auf Staging.
4. Auf Staging prüfen.
5. `ops/release.sh` (oder `ops/release.sh 1.4.0`) taggt `master`. Die
   Tag-Pipeline gibt dem schon gebauten Image den Versionsnamen und spielt
   genau dieses Image auf Produktion. Es wird nichts neu gebaut.

Danach wie gewohnt `master` auch zu GitHub (`origin`) pushen.

## Dateien

| Datei | Zweck |
|---|---|
| `../.gitlab-ci.yml` | validate, build (Kaniko), deploy |
| `release.sh` | Release-Tag setzen, mit Rückfrage |
| `kwp-deploy` | Server-Skript (`~/bin/kwp-deploy`), rollt eine Umgebung auf ein Tag vor |
| `compose.staging.yaml` / `compose.prod.yaml` | Referenzkopien der Stacks auf dem Server |
| `caddy/eneka.inc` | Referenzkopie der Caddy-Routen |

Was sich zwischen den Umgebungen unterscheidet, steht in den Compose-Dateien
und der `.env` im Server-Ordner (Passwörter nur dort, nie im Git).
Welcher Stand gerade läuft: `VERSION` im Server-Ordner.

## Zugänge für die CI

Je Umgebung ein SSH-Key, dessen Public Key in `~jaki/.ssh/authorized_keys` nur
`kwp-deploy <umgebung>` ausführen darf (forced command). Als GitLab-CI-Variablen
(Typ *File*):

| Variable | Protected | Warum |
|---|---|---|
| `TARULO_STAGING_DEPLOY_SSH_KEY` | nein | auch MR-Branches dürfen auf Staging |
| `TARULO_DEPLOY_SSH_KEY` | ja | nur geschützte Tags `v*` dürfen auf Produktion |

Tags `v*` sind geschützt (nur Maintainer). Gebaut wird mit dem Job-Token der
Pipeline in die Projekt-Registry `registry.tarulo.de/jaki/digitalerzwilling_kwp`.

## Zurückrollen

Produktion: Ein älteres Release erneut ausrollen, im GitLab unter
*Deploy → Environments → production* bei der alten Version auf „Re-deploy“.
Oder auf dem Server: `KWP_IMAGE_TAG=v1.2.3` in der `.env`, dann
`docker --context rootless compose up -d`.
