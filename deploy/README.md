# Container und Deployment

## GHCR

Das Image wird auf nativen GitHub-Runnern fuer linux/amd64 und linux/arm64 gebaut,
als nicht privilegierter Container gestartet und mit Trivy gescannt. Erst wenn der
CI-Gate erfolgreich ist, werden genau diese getesteten Images als Multi-Arch-Manifest veroeffentlicht.

| Tag | Bedeutung |
| --- | --- |
| `latest` / `main` | letzter erfolgreicher Build von main |
| `sha-<vollstaendiger-commit-sha>` | Build eines konkreten Commits |
| `v1.0.0` / `1.0.0` | Build eines Git-Tags v1.0.0 |

Image: `ghcr.io/alsbraun/partner-app`.

Bei privaten GHCR-Packages muss Podman/Docker per Token angemeldet sein; fuer K8s
ein imagePullSecret einrichten. Die Sichtbarkeit des Packages kann unabhaengig
vom Repository sein. Fuer produktive Releases empfiehlt sich ein Image-Digest
statt latest (Tags koennen neu publiziert werden).

## Podman (rootless)

```bash
cp .env.example .env
# BASE_URL und ADMIN_PASSWORD in .env setzen, HTTPS/Proxy fuer Produktion aktivieren.
podman volume create partner-app-data
podman pull ghcr.io/alsbraun/partner-app:latest
podman run -d --name partner-app \
  --env-file .env \
  -p 127.0.0.1:8000:8000 \
  -v partner-app-data:/data:U \
  --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges \
  ghcr.io/alsbraun/partner-app:latest
curl -fsS http://127.0.0.1:8000/healthz
```

Fuer produktiven Betrieb TLS ueber den Reverse Proxy (siehe Haupt-README).
Bei lokalem Test ohne Proxy COOKIE_SECURE=false und TRUST_PROXY=false setzen.
Ein Update: Container stoppen und entfernen, neues Image pullen und mit
demselben Volume neu starten. Volume nicht loeschen.

## Windows / WSLC

Das gleiche GHCR-Image kann direkt mit Microsofts WSL Containers CLI (`wslc.exe`)
aus PowerShell gestartet werden. Die [Windows-Anleitung mit WSLC](../README.md#windows-mit-wslc)
enthaelt Installation, persistentes Volume, unprivilegierten Containerstart,
lokalen Zugriff im Windows-Browser, Smartphone-Tests im WLAN (Portbindung
`-p 0.0.0.0:8000:8000` und passende `BASE_URL`) sowie Updates. Eine
Ubuntu-Distribution, Podman oder Docker Desktop ist dafuer nicht erforderlich.

## Kubernetes / K3s

Für einen öffentlichen K3s-VPS gibt es eine vollständige [Airlock-Microgateway-Variante](microgateway/README.md)
mit Gateway API, ServiceLB, Premium-WAF, cert-manager/Let's Encrypt, sicheren Proxy-Headern,
datenschutzfreundlichen Access-Logs und NetworkPolicy. Empfohlen: 4 vCPU, 8 GB RAM.

Der Beispiel-Deployment nutzt genau **eine Replik**, die Recreate-Strategie,
eine RWO-PVC fuer SQLite und /data, Health-Probes sowie Restricted-Pod-Security.
Vor Deployment die URL in k8s/configmap.yaml setzen; bei Bedarf StorageClass
am PVC und Image-Digest im Deployment anpassen.

```bash
kubectl create namespace partner-app
read -rsp 'Admin password: ' ADMIN_PASSWORD; echo
printf '%s' "$ADMIN_PASSWORD" | kubectl -n partner-app create secret generic partner-app-admin \
  --from-file=ADMIN_PASSWORD=/dev/stdin
unset ADMIN_PASSWORD
kubectl -n partner-app apply -k deploy/k8s
kubectl -n partner-app rollout status deployment/partner-app
kubectl -n partner-app port-forward svc/partner-app 8000:8000
```

Der generische Basisordner enthält bewusst kein HTTPRoute-/Ingress-Manifest.
Die [Microgateway-Variante](microgateway/README.md) ergänzt Gateway und TLS.
TLS und die Proxy-Header konfigurieren; Access-Logs mit persoenlichen Token
vermeiden. Die Service-URL ist intern HTTP auf Port 8000.
SQLite und der In-Memory-Rate-Limiter erlauben keine zweite Replik.

## CI, Security und Dependency Updates

- CI: Python-Version automatisch aus dem Dockerfile, Ruff (Syntax und undefinierte Namen), Node-Syntaxcheck,
  pytest, pip check, actionlint, pip-audit (auch transitive Abhaengigkeiten).
- GitHub Dependency Review: neue Schwachstellen ab Moderate blockieren PRs.
- CodeQL: Python und JavaScript/TypeScript, Ergebnisse unter Security.
- Kubernetes: Kustomize-Rendering und serverseitige Manifestvalidierung in Kind gegen die
  versionierten Gateway API-, cert-manager- und Microgateway-CRDs.
- Trivy: vollstaendige CVE-Reports und CycloneDX SBOM je Architektur als
  Actions-Artefakt. Fixbare High-/Critical-Container-CVEs blockieren den
  Build; nicht fixbare CVEs bleiben im vollstaendigen Report sichtbar.
- CI laeuft bei Push/PR und taeglich. Ein separater taeglicher Scan prueft das
  tatsaechlich publizierte latest-Image je Architektur.
- Renovate: Python-Pakete, Python-Basisimage (alle stabilen Versionsupdates inkl. Digests) und actionlint.
  Dependabot: Security-Updates fuer pip und regulaere GitHub-Actions-Updates.
- Ein separater, privilegierter Workflow merged ausschliesslich erfolgreiche
  Dependabot-/Renovate-PRs aus dem eigenen Repo per Squash. Er fuehrt keinen
  PR-Code aus, prueft Commit/Base/Gate und startet nach dem Merge explizit
  einen CI-Run auf main, damit das GHCR-Image auch bei GITHUB_TOKEN-Merges
  aktualisiert wird. Major-Updates werden nicht gesondert ausgeschlossen.

Empfohlene GitHub-Einstellungen:

1. Dependency graph, Dependabot alerts und Dependabot security updates aktivieren.
2. Squash-Merging erlauben. GitHub Actions nicht deaktivieren.
3. Regeln fuer main: Pull Request erforderlich, Required Status Check **CI gate**,
   Require branches to be up to date; keine ungeprueften Ausnahmen.
   Der Status Check erscheint erst nach einem erfolgreichen CI-Run.
4. Optional eine Code-Scanning-Regel mit Schweregrad anlegen, um CodeQL-Alerts
   auch als Merge-Blocker zu behandeln. Ein erfolgreicher CodeQL-Job allein
   bedeutet nicht, dass keine Alerts existieren.
5. Sichtbarkeit/Berechtigungen des GHCR-Packages pruefen.

Es werden keine PATs oder externen Registry-Secrets fuer die Pipeline benoetigt.
