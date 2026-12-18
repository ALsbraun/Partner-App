# Partner-App hinter Airlock Microgateway auf einem K3s-VPS

## Architektur

```text
Internet / Smartphone
        | HTTPS :443 (HTTP :80 nur ACME und HTTPS-Redirect)
        v
K3s ServiceLB / Airlock Microgateway (Gateway API, Premium filter)
        | HTTP :8000, innerhalb des Clusters
        v
Partner-App ClusterIP Service -> eine Flask-/Gunicorn-Replik -> SQLite/RWO-PVC
```

Der Operator läuft in `airlock-microgateway-system`, Gateway, TLS-Zertifikat,
HTTPRoutes und App in `partner-app`. Es gibt keinen direkt von aussen
erreichbaren App-Service und keinen Sidecar, Ingress, Redis oder IAM. Die App
behält ihre eigenen Gast-Tokens, Sessions und Admin-Basic-Auth. Die
NetworkPolicy beschränkt den App-Port auf den Microgateway und sperrt ausgehende
Verbindungen der App (die App benötigt keinen Internetzugriff).

### VPS-Grösse

| VPS | CPU/RAM | Empfehlung |
| --- | --- | --- |
| S+ | 1 vCPU / 2 GB | Nicht empfohlen, schon unter K3s-CPU-Mindestanforderung |
| M+ | 2 vCPU / 4 GB | Entwicklungs-/Vorabtest ohne Monitoring-Stack |
| **L+** | **4 vCPU / 8 GB** | **Empfehlung für das Event mit ca. 110 Gästen** |
| XL+ | 8 vCPU / 16 GB | Für zusätzliche Observability-Workloads oder mehr Reserven |

Einzelknoten, eine Engine, eine App-Replik, keine Hochverfügbarkeit. Die
App begrenzt sich auf 1 CPU/256 MiB RAM. Der übrige Speicher und die CPU sind
für K3s, Betriebssystem, Operator, Engine, cert-manager, TLS-Verarbeitung,
Container-Updates und Reserven gedacht. Kein separates Prometheus/Grafana/Loki
in diesem Setup. Das ist eine Planungsempfehlung, keine garantierte
Durchsatzmessung; vor dem Event unter realistischen Bedingungen testen.

Siehe [K3s-Ressourcenanforderungen](https://docs.k3s.io/installation/requirements)
und [Microgateway-Performance](https://docs.airlock.com/microgateway/5.2/requirements-and-limitations/resource-requirements/).

## 1. VPS und DNS vorbereiten

- Öffentliche IP (IPv4, optional auch korrekt eingerichtetes IPv6), eigene Domain wie
  `event.example.com` und direkt auf den VPS zeigender A-Record (AAAA nur, wenn IPv6 wirklich funktioniert).
- Provider-/Host-Firewall: TCP 80/443 öffentlich für HTTPS und ACME,
  SSH nur für die Administration; Kubernetes API-Port 6443 nicht öffentlich
  freigeben. Keine öffentlichen NodePorts, Kubelet- oder Overlay-Netzwerk-Ports.
- Die Konfiguration geht für die IP-Ermittlung vom direkten VPS-Zugriff aus,
  ohne vorgelagertes CDN oder anderweitigen Proxy. Für einen solchen Proxy muss
  die Vertrauenskette der Client-IP explizit konfiguriert werden.
- Helm und einen zum Cluster passenden `kubectl` auf dem VPS installieren.

Für einen **neuen dedizierten VPS** K3s ab 1.37 ohne Traefik installieren, ServiceLB,
CoreDNS, Local Path Provisioner und die NetworkPolicy-Implementierung beibehalten.
Die nativen Gateway-API-CRDs werden durch die unabhängige K3s-System-Chart
`gateway-api-crd` verwaltet und dürfen nicht deaktiviert werden.
Beispiel mit dem offiziellen Installer (vor der Ausführung prüfen):

```bash
curl -fsSLo k3s-install.sh https://get.k3s.io
sudo sh k3s-install.sh server --disable=traefik --secrets-encryption
sudo install -d -m 700 -o "$(id -u)" -g "$(id -g)" "$HOME/.kube"
sudo install -m 600 -o "$(id -u)" -g "$(id -g)" /etc/rancher/k3s/k3s.yaml "$HOME/.kube/config"
kubectl get nodes
kubectl get storageclass
```

Eine von Microgateway und cert-manager unterstützte K3s/Kubernetes-Version wählen.
Microgateway 5.2 unterstützt offiziell Kubernetes 1.34-1.37 und Gateway API bis 1.6
(Standard Channel). Falls die native K3s-Version bereits neuere Gateway-API-CRDs
mitbringt, werden diese weder überschrieben noch heruntergestuft; die Kompatibilität
vor produktiver Nutzung prüfen. Die Controller-Versionen werden in `versions.env`
via Renovate gepflegt; die Gateway-API-Version darin gilt für den separaten
kind-CI-Testcluster und als Fallback für Cluster ohne Gateway-API-CRDs oder
native K3s-System-Chart. Bereits vorhandene CRDs werden nie überschrieben.
Siehe [K3s Gateway API](https://docs.k3s.io/networking/networking-services#gateway-api).

## 2. Microgateway und cert-manager installieren

Eine gültige **Premium-Lizenz mit Filter-Modul** bereitstellen. Community Edition
ist ein Reverse Proxy, aber kein vollständiger WAF. Der Operator ist so
konfiguriert, dass eine fehlende gültige Lizenz nicht zum Community-Fallback führt.
Keine Lizenzdatei ins Repository legen.

```bash
git clone https://github.com/ALsbraun/Partner-App.git
cd Partner-App
bash deploy/microgateway/install-controllers.sh /absoluter/pfad/microgateway-license.txt
kubectl get gatewayclass airlock-microgateway
kubectl -n airlock-microgateway-system get pods
kubectl -n cert-manager get pods
```

Der Installer prüft die von K3s bereitgestellten Gateway-API-CRDs. Nur wenn kein
Gateway-API-Bundle und keine native K3s-System-Chart existieren, legt er die
Gateway-API-CRDs einmalig an. Anschließend installiert er die Microgateway-CRDs,
den Operator und cert-manager mit aktiviertem Gateway-API-Solver.
Bei geplanten
Upgrades von existierenden Installationen vorher die Release Notes und CRD-
Migrationen prüfen; das Skript überschreibt Konflikte mit fremden CRD-Managern
nicht per `--force-conflicts`.

Die Evaluation-Lizenz ist laut Airlock auf 5 Requests/s begrenzt. Bei 110 Gästen
erzeugt allein das 10-Sekunden-Polling im Mittel ca. 11 Requests/s. Für das Event
eine ausreichende Premium-Lizenz verwenden, nicht nur die Evaluation.
Siehe [Airlock Editions](https://docs.airlock.com/microgateway/5.2/airlock-microgateway/editions/).

## 3. Domain setzen und TLS-Zertifikat beziehen

Die folgenden Variablen durch die **reale** Domain und Kontaktadresse ersetzen.
`render.sh` setzt sie einheitlich für Gateway, Routen, Zertifikat, die sicheren
Proxy-Header und `BASE_URL` der App ein. Die YAML-Dateien enthalten ausschliesslich
Beispieldaten, keine reale Domain oder Secrets.

```bash
export EVENT_HOST=event.meinedomain.de
export ACME_EMAIL=admin@meinedomain.de

# Nur beim ersten Aufbau: HTTP-Gateway mit ACME-Solver bereitstellen.
bash deploy/microgateway/render.sh bootstrap | kubectl apply -f -
kubectl -n partner-app get gateway,svc,certificate,issuer
kubectl -n partner-app wait --for=condition=Ready certificate/partner-event-tls --timeout=10m
```

Sobald der HTTP-Listener erreichbar ist, erstellt cert-manager über HTTP-01
das Zertifikat automatisch. Bei Problemen DNS, öffentliche Port 80-Erreichbarkeit,
ServiceLB und Challenge-Status prüfen:

```bash
kubectl -n partner-app get orders,challenges,httproutes
kubectl -n partner-app describe certificate partner-event-tls
kubectl -n partner-app describe gateway partner-event-gateway
kubectl -n kube-system get pods -l svccontroller.k3s.cattle.io/svcname=partner-event-gateway
```

Bei wiederholten Tests ggf. zunächst die ACME-Staging-URL
`https://acme-staging-v02.api.letsencrypt.org/directory` im Issuer verwenden
(Browser vertraut dem Staging-Zertifikat nicht), anschliessend bewusst auf
Produktion umstellen. Den Bootstrap nicht nach der HTTPS-Inbetriebnahme erneut
anwenden: Er definiert nur den HTTP-Listener. Für Updates immer `full` verwenden.

## 4. Partner-App und HTTPS-Routing aktivieren

```bash
read -rsp 'Admin password: ' ADMIN_PASSWORD; echo
test -n "$ADMIN_PASSWORD"
printf '%s' "$ADMIN_PASSWORD" | kubectl -n partner-app create secret generic partner-app-admin \
  --from-file=ADMIN_PASSWORD=/dev/stdin
unset ADMIN_PASSWORD

# Prüfen und anschliessend anwenden:
bash deploy/microgateway/render.sh full | kubectl apply --dry-run=server -f -
bash deploy/microgateway/render.sh full | kubectl apply -f -
kubectl -n partner-app rollout status deployment/partner-app
kubectl -n partner-app wait --for=condition=Programmed gateway/partner-event-gateway --timeout=5m
kubectl -n partner-app get gateway,httproute,contentsecuritypolicy,svc,pods,pvc
```

Die Zertifikatserneuerung erfolgt automatisch. HTTP leitet auf HTTPS um, die
ACME-Solver-Route mit exaktem Challenge-Pfad hat gegenüber dem generellen
PathPrefix-Redirect Vorrang. Es wird kein unverschlüsselter Anwendungs-Backendpfad
auf Port 80 eingerichtet. App-Cookies sind Secure, die vom Proxy gesetzten
Header werden von Flask verarbeitet.

## 5. Schutz prüfen, bevor echte Gästedaten importiert werden

```bash
curl -fsS "https://${EVENT_HOST}/healthz"  # erwartet: ok
curl -sSI "http://${EVENT_HOST}/healthz"    # erwartet: HTTPS-Redirect
curl -sSI "https://${EVENT_HOST}/admin"    # ohne Credentials erwartet: 401
kubectl -n partner-app describe httproute partner-event-app
kubectl -n partner-app describe contentsecuritypolicy partner-event-waf
kubectl -n partner-app get pods -l gateway.networking.k8s.io/gateway-name=partner-event-gateway
```

- App-Route: `Accepted=True`, `ResolvedRefs=True`; Gateway: `Programmed=True`.
  Zusätzlich die Policy- und Lizenz-Statusbedingungen prüfen und die Engine-Logs
  auf Konfigurationsfehler kontrollieren. Die App ist erst freizugeben, wenn die
  Filter-Lizenz aktiv und die WAF-Policy wirksam ist.
- Den Admin-Login, CSV-Import, Einladung per QR-Code, Gästelogin, Content-Editor,
  Auswahl, Chat, Fragen und Feedback mit Testdaten auf Android/iOS testen. Der
  App-eigene CSRF-Header `X-Requested-With` und ihre CSP bleiben erhalten.
- WAF-DenyRules laufen auf `Standard`/`Block`, Request-Body-Limit **512 KiB**
  analog zur App; die übrigen Limits und Parser bleiben auf sicheren Defaults.
  Legitime Requests im Test auf False Positives prüfen; nur gezielte Ausnahmen
  erstellen, nicht die Filterung des ganzen Admin- oder Gastpfads deaktivieren.
  Kein zusätzliches starres Per-IP-Rate-Limit, da viele Gäste hinter derselben
  Hotel-WLAN-IP sitzen können; die Anwendung begrenzt bereits Fehlversuche.
- Client-IP-Ermittlung über die direkte Verbindung und `externalTrafficPolicy: Local`;
  HeaderRewrites überschreibt `X-Forwarded-For`, `X-Forwarded-Proto` und
  `X-Forwarded-Host`. Mit einem temporären Test-Backend die tatsächlichen
  Proxy-Header inkl. eines gefälschten Client-Headers überprüfen, insbesondere
  wenn ein Provider-Loadbalancer vorgeschaltet ist.
- Die App darf nur vom Gateway erreichbar sein. Den NetworkPolicy-Mechanismus
  des Clusters nicht deaktivieren. Von einem anderen Pod probeweise die
  App-ClusterIP auf Port 8000 ansprechen (muss blockiert werden).

### Datenschutz: Einladungs-Tokens in URLs

Die Telemetry-Ressource definiert ein minimiertes Access-Log-Format, ohne
Pfad, Query, Referer, Location, Cookie/Authorization oder detaillierte blockierte
Payloads. `logging.level: info`, kein Debug-/Trace-Logging. Teste ausdrücklich
auch eine abgewiesene Anfrage auf `/a/<test-token>` und `/admin/qr/<test-token>.svg`
und kontrolliere die Engine- und App-Logs auf den fiktiven Token. Andere Logquellen
(Provider, zusätzliche Proxies, Debugging, Log-Exporter) ebenfalls prüfen.
IP-Adressen werden weiterhin für Security/Fehlersuche protokolliert: Zugriff und
Retention entsprechend Datenschutzvorgaben begrenzen. Ausführliche WAF-Logs
können sensible Werte enthalten und dürfen nicht unbedacht aktiviert werden.

## 6. Betrieb, Updates und Backup

```bash
kubectl -n partner-app top pods
kubectl -n partner-app logs -l gateway.networking.k8s.io/gateway-name=partner-event-gateway --tail=100
kubectl -n partner-app get certificate

# Nach erfolgreichem GitHub-CI-Build und Veröffentlichung ein App-Update einspielen:
git pull
bash deploy/microgateway/render.sh full | kubectl apply -f -
kubectl -n partner-app rollout restart deployment/partner-app
kubectl -n partner-app rollout status deployment/partner-app
```

Für ein planbares Release vor dem Event das Image in `deploy/k8s/deployment.yaml`
auf einen getesteten GHCR-SHA-Tag oder Digest setzen. `latest` wird nicht im
laufenden Container erneut geladen; der Rollout startet eine neue Replik mit
dem aktuellen Image. SQLite benötigt `replicas: 1` und `Recreate`.

Vor Updates und am Event-Tag `/data` konsistent und verschlüsselt sichern (SQLite
`VACUUM INTO` bzw. kontrolliertes Backup mit gestoppter App). Auch `content.json`,
`secret_key` und die Admin-/TLS-Secrets schützen. Das Local-Path-Volume liegt auf
dem VPS: ein Node-/Disk-Ausfall ist ohne externes Backup nicht abgedeckt. Kein
`kubectl delete namespace partner-app` beim normalen Update, sonst können
PVC und Zertifikate verloren gehen.

CI rendert Bootstrap und Full-Overlay in einem kurzlebigen Kind-Cluster und prüft
die Manifeste serverseitig gegen die CRDs der ausgewählten Versionen. Das ersetzt
keinen Live-Test mit einer lizenzierten Engine, öffentlichem DNS und ACME.

Referenzen: [Microgateway-Installation](https://docs.airlock.com/microgateway/5.2/installation-and-upgrade/kubernetes/),
[Gateway Deployment](https://docs.airlock.com/microgateway/5.2/configuration-guides/setup/gateway-deployment/),
[GatewayParameters](https://docs.airlock.com/microgateway/5.2/technical-reference/crd-reference/microgateway/gateway-parameters/v1alpha1/),
[HeaderRewrites](https://docs.airlock.com/microgateway/5.2/technical-reference/crd-reference/microgateway/header-rewrites/v1alpha1/),
[Telemetry](https://docs.airlock.com/microgateway/5.2/technical-reference/crd-reference/microgateway/telemetry/v1alpha1/),
[cert-manager HTTP01](https://cert-manager.io/docs/configuration/acme/http01/),
[K3s ServiceLB](https://docs.k3s.io/networking/networking-services).
