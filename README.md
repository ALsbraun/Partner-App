# Airlock Partner Event 2027: Event-App

**Fertiges Container-Image:** `ghcr.io/alsbraun/partner-app:latest` (Linux/AMD64 und Linux/ARM64). **Deployment:** [K3s-VPS mit Airlock Microgateway](deploy/microgateway/README.md), [Kubernetes/K3s](deploy/README.md#kubernetes--k3s), [Podman](deploy/README.md#podman-rootless), [Windows mit WSLC](#windows-mit-wslc), [GitHub Actions und Security-Checks](deploy/README.md#ci-security-und-dependency-updates).

Gäste-App für das Partner Event am 26. und 27. Januar 2027 (Stoos Lodge). Die App ist auf Englisch, diese Anleitung auf Deutsch.

Funktionen für die Gäste: Agenda mit eigener Auswahl (Topic Tables, Breakouts), Now/Next, Chat mit dem Eventteam, Fragen an Sprecher mit Votes, Mitteilungen des Eventteams, Speisekarte, Wetter, Hotelplan, Karten-Links, Teilnehmerverzeichnis (nur mit Einwilligung), Feedback.
Funktionen für das Eventteam (`/admin`): Gästeliste importieren, persönliche Links und QR-Codes, Chat beantworten, Fragen moderieren, Mitteilungen senden, Auswahl der Gäste einsehen, Inhalte ändern, Feedback lesen, Daten löschen.

## 1. Überblick für den Techniker

- **Ein Container**, Python (Version gemäss Dockerfile, automatisch aktualisiert), Flask, gunicorn, SQLite. Keine weitere Datenbank, kein Cache, keine Message-Queue.
- **Alle Daten** liegen im Volume `/data` (SQLite-Datei `event.db`, Inhalte `content.json`, Cookie-Geheimnis `secret_key`).
- **Kein Ausgang ins Internet nötig.** Die App lädt nichts von Dritten (keine Fonts, kein CDN, keine Tracker). Das Frontend ist eine einzelne HTML-Datei.
- **TLS macht der Reverse Proxy.** Der Container spricht HTTP auf Port 8000. In K3s ist der Service intern erreichbar, für einen VPS empfiehlt sich der Airlock Microgateway; bei lokalen Tests ist der Host-Port standardmässig nur an `127.0.0.1` gebunden.
- **Ein Prozess, acht Threads** (`--workers 1 --threads 8`). Das ist Absicht: SQLite und das Rate-Limit im Arbeitsspeicher setzen einen Prozess voraus. Das reicht für 100 bis 110 Gäste (siehe Lasttest unten).
- Die Gäste fragen alle 10 Sekunden nach Neuigkeiten (Polling). Es gibt keine WebSockets.

## 2. Schnellstart

Für einen öffentlich erreichbaren VPS die [K3s-Installation mit Airlock Microgateway, Gateway API, WAF und automatischem TLS](deploy/microgateway/README.md) verwenden. Für andere Kubernetes-Cluster gibt es die [generischen Kubernetes-Manifeste und Anleitung](deploy/README.md#kubernetes--k3s). Der folgende Docker-Compose-Start baut das Image lokal aus dem Quellcode. Für die Nutzung des fertigen GHCR-Images unter Linux oder Windows siehe [Podman](deploy/README.md#podman-rootless) bzw. [WSLC](#windows-mit-wslc).

Voraussetzungen: Docker mit Compose, eine Domain (z. B. `event.example.com`), ein Reverse Proxy mit gültigem TLS-Zertifikat.

```bash
cp .env.example .env
# .env bearbeiten: BASE_URL und ADMIN_PASSWORD setzen (siehe Abschnitt 3)
docker compose up -d --build
docker compose ps          # Status sollte "healthy" werden
curl -s http://127.0.0.1:8000/healthz     # Antwort: ok
```

Danach den Reverse Proxy auf `http://127.0.0.1:8000` zeigen lassen (Beispiel unten), `https://<BASE_URL>/admin` öffnen und mit `ADMIN_USER` / `ADMIN_PASSWORD` anmelden.

### Windows mit WSLC

**WSLC (`wslc.exe`, WSL Containers)** ist die native Container-CLI von Microsoft für Windows. Die Befehle werden direkt in PowerShell ausgeführt; eine Ubuntu-Distribution, Podman, Docker Desktop oder eine lokale Python-Installation sind nicht erforderlich. Voraussetzung ist WSL 2.9.3 oder neuer ([Microsoft-Dokumentation](https://learn.microsoft.com/windows/wsl/wsl-container)).

1. Falls WSL fehlt, in einer administrativen PowerShell `wsl --install --no-distribution` ausführen und bei Aufforderung Windows neu starten. Anschliessend aktualisieren und die CLI prüfen:

   ```powershell
   wsl --update
   wslc --version
   ```

2. Im gewünschten Arbeitsordner eine `.env`-Datei erstellen (im Repository kann stattdessen `.env.example` kopiert werden):

   ```powershell
   notepad .env
   ```

   ```dotenv
   BASE_URL=http://localhost:8000
   ADMIN_USER=admin
   ADMIN_PASSWORD=HIER-EIN-LANGES-ZUFAELLIGES-PASSWORT-EINTRAGEN
   COOKIE_SECURE=false
   TRUST_PROXY=false
   ```

   Das Passwort ersetzen und die Datei als `.env` (nicht `.env.txt`) speichern. Diese HTTP-Einstellungen sind nur für den lokalen Test gedacht; keine echten Gastdaten ohne geeigneten TLS-geschützten Betrieb verwenden.

3. Das öffentliche GHCR-Image laden und einmalig ein persistentes Volume anlegen. Den Besitzer des Volumes auf den unprivilegierten Benutzer des Images (UID/GID 10001) setzen:

   ```powershell
   $image = 'ghcr.io/alsbraun/partner-app:latest'
   wslc pull $image
   wslc volume create partner-app-data
   wslc run --rm --user 0:0 -v partner-app-data:/data --entrypoint /bin/chown $image 10001:10001 /data
   ```

   Das Volume nur beim ersten Start anlegen und initialisieren. Meldet WSLC `ERROR_ALREADY_EXISTS`, existiert das Volume bereits. Es kann weiterverwendet werden; nicht löschen.

4. Die App mit WSLC im Hintergrund starten (Standardbenutzer des Images bleibt unprivilegiert):

   ```powershell
   wslc run -d --name partner-app `
     --env-file .env `
     -p 127.0.0.1:8000:8000 `
     -v partner-app-data:/data `
     --tmpfs /tmp --cap-drop ALL `
     ghcr.io/alsbraun/partner-app:latest

   wslc container list
   curl.exe -fsS http://127.0.0.1:8000/healthz
   ```

   Sobald der Healthcheck `ok` meldet, im Windows-Browser [http://localhost:8000/admin](http://localhost:8000/admin) öffnen und mit den Zugangsdaten aus `.env` anmelden. Der Port ist nur auf localhost veröffentlicht.

5. **Optional: Test mit dem Smartphone im WLAN.** WSLC bindet `-p 8000:8000` standardmässig an `127.0.0.1`. Für den Zugriff von einem anderen Gerät den Port explizit mit `-p 0.0.0.0:8000:8000` auf allen IPv4-Schnittstellen veröffentlichen ([WSLC-Einstellungen](https://learn.microsoft.com/windows/wsl/wsl-container-settings)). Alternativ kann eine tatsächlich auf dem Windows-Host vorhandene WLAN-/LAN-IP angegeben werden.

   Zuerst die aktuelle IPv4-Adresse der WLAN- oder Ethernet-Schnittstelle ermitteln (nicht eine virtuelle WSL-, VMware- oder Loopback-Adresse):

   ```powershell
   Get-NetIPAddress -AddressFamily IPv4
   ```

   In `.env` die `BASE_URL` auf die erreichbare Windows-IP setzen, beispielsweise:

   ```dotenv
   BASE_URL=http://192.168.1.50:8000
   ```

   `192.168.1.50` durch die aktuelle IP des eigenen Windows-Rechners ersetzen. Der Container muss nach einer Änderung der Umgebungsvariablen oder Portbindung neu erstellt werden. Falls er bereits läuft, zuerst stoppen und entfernen (das Datenvolume bleibt erhalten):

   ```powershell
   wslc stop partner-app
   wslc container remove partner-app
   wslc run -d --name partner-app `
     --env-file .env `
     -p 0.0.0.0:8000:8000 `
     -v partner-app-data:/data `
     --tmpfs /tmp --cap-drop ALL `
     ghcr.io/alsbraun/partner-app:latest

   Get-NetTCPConnection -LocalPort 8000 -State Listen
   ```

   In der Ausgabe muss `0.0.0.0:8000` (bzw. die explizit gebundene Host-IP) lauschen. Auf dem Smartphone im selben WLAN `http://192.168.1.50:8000/healthz` öffnen; die Antwort muss `ok` lauten. Falls nötig, TCP-Port 8000 in der Windows-Firewall nur für das vertrauenswürdige lokale Netzwerk freigeben. Bei Fehler `0x80072741` (`Die angeforderte Adresse ist in diesem Kontext ungültig`) prüfen, ob die angegebene IP wirklich auf dem Windows-Host vorhanden ist, oder `0.0.0.0` verwenden.

   Im Admin-Bereich unter **Guests and links** Einladungslinks bzw. QR-Codes nach Änderung der `BASE_URL` neu exportieren. Den persönlichen Einladungslink auf dem Smartphone öffnen, um die App als Gast zu testen. Die App ist für mobile Browser optimiert, aber keine installierbare PWA. Der HTTP-Zugriff über das WLAN ist nur für Tests mit Testdaten vorgesehen. Für die Veranstaltung HTTPS verwenden.

6. Betrieb und Updates:

   ```powershell
   wslc logs partner-app
   wslc stop partner-app
   wslc start partner-app
   ```

   Für ein Update zunächst `wslc pull ghcr.io/alsbraun/partner-app:latest`, anschliessend `wslc stop partner-app` und `wslc container remove partner-app` ausführen. Den Container mit dem passenden `wslc run`-Befehl aus Schritt 4 (nur lokal) oder 5 (WLAN) neu starten. Das benannte Volume `partner-app-data` bleibt erhalten; nicht löschen und nicht neu initialisieren. Vor produktiven Updates ein Backup erstellen.

Die WSLC-Anleitung verwendet die von `wslc run --help` angebotenen Optionen. Der Linux-Container unter Windows ist für lokale Tests vorgesehen; für die Veranstaltung Kubernetes oder einen geeigneten TLS-geschützten Server einsetzen.

### Beispiel nginx

```nginx
server {
    listen 443 ssl http2;
    server_name event.example.com;
    # ssl_certificate / ssl_certificate_key nach Standard der IT

    access_log off;          # wichtig, siehe Abschnitt 7: Der Zugangs-Token steht im Pfad /a/<token>
    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;   # nicht anhängen, überschreiben
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 30s;
    }
}
```

Der Proxy muss `X-Forwarded-For` und `X-Forwarded-Proto` setzen. Ohne diese Header sieht die App alle Gäste unter einer Adresse (relevant für die Begrenzung von Fehlversuchen) und setzt das Cookie nicht als `Secure`.

## 3. Konfiguration (`.env`)

| Variable | Pflicht | Bedeutung |
|---|---|---|
| `BASE_URL` | ja | Öffentliche Adresse ohne Slash am Ende. Daraus werden die persönlichen Links und QR-Codes gebaut. Nach einer Änderung die Links neu exportieren. |
| `ADMIN_PASSWORD` | ja | Passwort für `/admin` (HTTP Basic Auth). Lang und zufällig wählen. Ist es leer, ist der Admin-Bereich abgeschaltet. |
| `ADMIN_USER` | nein | Benutzername, Standard `admin`. |
| `TOKEN_EXPIRES` | nein | Letzter Tag (`YYYY-MM-DD`), an dem persönliche Links funktionieren. Standard `2027-02-28`. |
| `PURGE_AFTER` | nein | Datum (`YYYY-MM-DD`), nach dem alle personenbezogenen Daten automatisch gelöscht werden. Leer = nur manuell. Vorher Feedback und Gästeliste exportieren. |
| `COOKIE_SECURE` | nein | Standard `true`. Nur für lokale Tests ohne HTTPS auf `false` setzen. |
| `TRUST_PROXY` | nein | Standard `true`. Nur auf `false`, wenn kein Reverse Proxy davorsteht. |
| `SECRET_KEY` | nein | Leer = wird einmalig erzeugt und in `/data/secret_key` gespeichert. Bei Wechsel müssen sich alle Gäste neu über ihren Link anmelden. |

## 4. Zugang der Gäste (wichtig für das Verständnis)

- Es gibt **kein Konto und kein Passwort**. Jeder Gast hat einen persönlichen Link `https://<BASE_URL>/a/<token>` (128-Bit-Zufallswert). Der Link ist auch als QR-Code verfügbar (für das Namensschild).
- Beim ersten Aufruf setzt der Server ein signiertes Cookie (14 Tage, `HttpOnly`, `SameSite=Lax`, `Secure`) und leitet auf `/` um. Danach genügt die Adresse der App.
- Wer den Link weitergibt, gibt den Zugang weiter. Im Admin lässt sich pro Gast ein neuer Link erzeugen (der alte wird sofort ungültig).
- Ohne gültigen Link zeigt `/` nur eine Hinweisseite.

## 5. Ablauf der Vorbereitung (Checkliste für das Eventteam)

1. **Gästeliste importieren** (Admin, "Guests and links", CSV). Spalten: `name;company;role;email;internal;listed`. Beispiel: `data/guests-example.csv`. Gäste mit gleicher E-Mail werden aktualisiert statt doppelt angelegt. Keine Ernährungs- oder Allergiedaten importieren, die gehören nicht in die App.
2. **Links verschicken.** "Download all links as CSV" liefert die Liste mit Links für einen Serienbrief oder eine Serien-E-Mail. Die App verschickt selbst keine E-Mails.
3. **QR-Badges drucken.** "Printable QR badges" öffnet eine druckbare Seite (Name, Firma, QR-Code).
4. **Inhalte prüfen und ergänzen** (Admin, "Content"): Menüs für Apéro, Dinner und Frühstück, Treffpunkt, Sprecher, Hinweistexte. Struktur siehe Abschnitt 6.
5. **Mit mindestens drei Geräten testen** (iPhone, Android, Desktop): Link öffnen, Auswahl treffen, Frage stellen, Chat, Admin-Antwort.
6. **Wetter eintragen**, sobald eine Prognose vorliegt (ca. 3 bis 5 Tage vorher, siehe Abschnitt 6).
7. **Netz vor Ort prüfen.** Die App braucht Mobilfunk oder WLAN. Es gibt keinen Offline-Modus. Ob der Empfang am Stoos und auf dem Fronalpstock ausreicht, ist nicht geprüft.

## 6. Inhalte ändern

Alle Inhalte stehen in `/data/content.json` und lassen sich im Admin unter "Content" bearbeiten. Gäste sehen Änderungen nach spätestens 10 Sekunden. Vor jedem Speichern wird die alte Version als `content.json.bak` gesichert. Ungültige Eingaben (kein JSON, fehlende Pflichtfelder) werden abgelehnt.

- `agenda`: Programmpunkte. Felder: `id`, `day` (1 oder 2), `s` und `e` (Beginn und Ende in **Minuten nach Mitternacht**, 11:00 = 660), `t` (Titel), `type` (`plain`, `meal`, `break`, `talk`, `group`), optional `d` (Beschreibung), `sp` (Sprecher), `room`, `tl` (Anzeigetext der Zeit, z. B. "from 22:15").
  - `type: "group"` sind Auswahlblöcke (Topic Tables, Breakouts) mit `group` (Name), `multi` (wie viele Optionen ein Gast wählen darf) und `opts` (Liste mit `id`, `t`, optional `sp`, `r`, `n`). Die IDs `topic`, `bo1`, `bo2` und die Options-IDs nicht ändern, wenn schon Gäste gewählt haben.
- `talks`: Liste `[id, Titel]` der Sessions, zu denen Gäste Fragen stellen können. Die `id` muss einer Agenda-ID entsprechen.
- `menu`, `info`: Speisekarte und Praxisinfos.
- `weather`: Prognose. Beispiel: `{"day":1,"rows":[{"p":"Stoos","w":"Midday","t":"-2 °C","c":"Partly cloudy","wind":"10 km/h"}]}`. Ohne Einträge zeigt die App "Forecast follows".

Der Hotelplan, die Raum-Hervorhebungen und die Karten-Links sind Teil der HTML-Datei und nicht über den Admin änderbar. Dafür liegt der Quelltext in `frontend-src/`. Neu bauen: `python3 tools/build_frontend.py frontend-src/template.html frontend-src app/static/index.html`, danach `docker compose up -d --build`. Alternativ `app/static/index.html` direkt bearbeiten (einzelne HTML-Datei, Skript inline).

## 7. Sicherheit und Datenschutz

**Was gespeichert wird:** Name, Firma, Rolle, E-Mail der Gäste (aus dem Import), Zeitpunkt der letzten Nutzung, gewählte Sessions, Fragen und Votes, Chat-Nachrichten, Feedback, Mitteilungen. Keine Ernährungs- und Allergiedaten, keine Standortdaten, keine Tracker, keine Cookies außer dem Session-Cookie.

**Wer was sieht:**
- Gäste sehen ihren eigenen Chat, alle sichtbaren Fragen und das Teilnehmerverzeichnis (nur Personen mit Einwilligung, jeder Gast kann sich unter More ein- und austragen).
- Anonyme Fragen sind für andere Gäste anonym. **Das Eventteam sieht den Autor** (zur Moderation von Missbrauch). Das sollte in der Datenschutzerklärung stehen.
- Das Eventteam sieht alle Chats, Auswahl und Feedback mit Namen.

**Maßnahmen im Code:**
- Zufällige Zugangs-Token (128 Bit), Ablaufdatum, Fehlversuche je IP begrenzt. Gültige Logins werden nicht begrenzt, weil im Hotel-WLAN alle Gäste dieselbe öffentliche IP haben.
- Admin: HTTP Basic Auth mit Zeitvergleich in konstanter Zeit, Fehlversuche begrenzt, bei leerem Passwort abgeschaltet.
- Schreibende Anfragen verlangen den Header `X-Requested-With: fetch` (Schutz vor CSRF), Cookie mit `SameSite=Lax`.
- Content-Security-Policy je Seite: Skripte nur mit passendem Hash, keine fremden Quellen, `frame-ancestors 'none'`. Weitere Header: `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`.
- Alle Datenbankzugriffe parametrisiert; Ausgaben im Frontend werden maskiert; CSV-Export gegen Formel-Injection geschützt.
- Container läuft als unprivilegierter Benutzer, Dateisystem schreibgeschützt (nur `/data` und `/tmp` beschreibbar), keine Linux-Capabilities.

**Was Sie beachten müssen:**
- **Access-Logs:** Der Zugangs-Token steht im Pfad `/a/<token>`. Der Container schreibt kein Access-Log. Im Reverse Proxy das Access-Log für diese Domain abschalten oder den Pfad nicht protokollieren, sonst liegen Zugangsdaten in den Logs.
- **TLS** ist Pflicht. Ohne HTTPS laufen Links, Cookies und das Admin-Passwort unverschlüsselt.
- **Backups** enthalten personenbezogene Daten: verschlüsseln und nach dem Event mitlöschen.
- Die App wurde **nicht von einer externen Stelle auf Sicherheit geprüft** und hat keinen Penetrationstest durchlaufen. Prüfung und Freigabe nach den internen Vorgaben (IT-Sicherheit, Datenschutz) sind Sache von Airlock und Ergon.
- Die Datenschutzerklärung der App, die Rechtsgrundlage und das Verzeichnis der Bearbeitungstätigkeiten sind nicht Teil dieses Pakets.

## 8. Betrieb

```bash
docker compose logs -f event-app            # Logs (Fehler; kein Access-Log)
docker compose restart event-app            # Neustart
docker compose up -d --build                # Update nach Änderung am Code
docker compose exec event-app python -c "import sqlite3; c=sqlite3.connect('/data/event.db'); c.execute(\"VACUUM INTO '/data/backup.db'\")"   # konsistente Sicherung der Datenbank (die Zieldatei darf noch nicht existieren)
```

- **Backup:** Das Volume `event-data` sichern (oder den `VACUUM INTO`-Befehl oben nutzen und `/data/backup.db` herausholen). Während des Events genügt eine Sicherung vor Beginn und eine nach Tag 1.
- **Ressourcen:** Gemessen wurden rund 50 MB RAM für den Worker nach dem Lasttest (lokal mit Python 3.13, nicht im Container). Eine CPU genügt für den Lasttest. Messungen im Container liegen nicht vor.
- **Lasttest:** `python3 tools/loadtest.py https://<host> admin <passwort> 110` legt 110 Testgäste an und lässt sie 3 Sekunden lang wiederholt abfragen. Auf der Entwicklungsmaschine (gunicorn lokal, nicht im Container): 660 Anfragen, 0 Fehler, Median 11 ms, 95 % unter 225 ms. Die Testgäste danach im Admin löschen. Nicht gegen die Produktivinstanz mit echten Gästen laufen lassen.
- **Healthcheck:** `GET /healthz` gibt `ok` zurück.

## 9. Nach dem Event

1. Feedback (Admin, "Feedback", "Download as CSV") und Gästeliste ("Download all links as CSV") exportieren, falls gebraucht.
2. Im Admin unter "Data deletion" alle personenbezogenen Daten löschen (Eingabe `DELETE`). Alternativ `PURGE_AFTER` setzen.
3. Backups löschen, Container stoppen (`docker compose down -v` löscht auch das Volume), Domain abschalten.

## 10. Grenzen

- **Kein Push.** Neuigkeiten erscheinen beim Öffnen der App und alle 10 Sekunden, solange sie im Vordergrund ist.
- **Kein Offline-Modus** und keine Installation als App (PWA). Das wäre mit einem Service Worker ergänzbar.
- **Kein E-Mail-Versand.** Links werden als CSV exportiert und per Serienmail verschickt.
- **Keine Anbindung** an Typo3, Partnerzone, Teams oder ein SSO.
- **Eine Instanz, ein Prozess.** Nicht horizontal skalierbar. Für 100 bis 110 Gäste ausreichend, für mehrere hundert gleichzeitige Nutzer nicht getestet.
- **Wetter** wird manuell eingetragen (der kostenlose Dienst Open-Meteo ist laut seiner Dokumentation für nicht-kommerzielle Nutzung gedacht).
- **Nicht getestet:** der Betrieb hinter dem produktiven Reverse Proxy mit TLS, das Deployment im Ziel-Kubernetes-Cluster und Mobilfunk am Veranstaltungsort. GitHub Actions baut und testet den Container auf AMD64 und ARM64 vor der Veröffentlichung. Ein Probelauf auf Windows mit WSLC oder im tatsächlichen Ziel-Cluster vor dem Event bleibt erforderlich.

## 11. Tests

```bash
pip install -r requirements.txt pytest
python3 -m pytest -q tests        # 19 Tests: Zugang, Auswahl, Chat, Fragen, Import, Löschung, Header
```

## 12. Aufbau

```
app/server.py        API, Admin-API, Seitenauslieferung
app/db.py            Schema (wird beim Start angelegt)
app/static/          index.html (Gäste-App), admin.html, noaccess.html
data/                Standardinhalt (content.default.json), Beispiel-CSV
frontend-src/        Quelltext der Gäste-App (Template, Bilder)
tools/               build_frontend.py, loadtest.py
tests/               automatische Tests
Dockerfile, docker-compose.yml, .env.example, requirements.txt
```
