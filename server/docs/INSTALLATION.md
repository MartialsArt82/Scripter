# Installation auf Raspberry Pi 3 Model B

Diese Anleitung ist für eine spätere Betriebsfreigabe vorgesehen. Das Ziel ist Debian 13 ARM64 mit Docker Compose v2. SQLite benötigt ein lokales persistentes Dateisystem mit zuverlässigen Dateisperren. Datenbank, WAL und temporäre Uploads gehören ins Scripter-Datenverzeichnis. Sicherungen gehören auf separaten Speicher.

## Vorbereitung nach Freigabe

1. Prüfe `uname -m` auf `aarch64`, die Compose-Version, den freien RAM und den Datenträgerplatz. Scripter hat eigene Container, Daten und Backups. Sein interner Port ist 8081. Der bestehende Dienst auf Port 8080 kann parallel laufen.
2. Wechsle im freigegebenen Quellstand zu `server/`. Erstelle Konfiguration und Verzeichnisse für das Compose-Projekt `scripter-sync`.

   ```sh
   cp .env.example .env
   chmod 600 .env
   sudo install -d -o 10001 -g 10001 -m 0700 state backups
   install -d -m 0700 secrets
   sudo install -o 10001 -g 10001 -m 0400 /dev/null secrets/smtp-password
   ```

   Diese UID-/GID-Angaben gelten für Docker ohne UID-Remapping. Bei Rootless Docker den Host-Besitzer entsprechend der UID-Abbildung einstellen. Lege das SMTP-Passwort über den vorgesehenen Secret-Speicher in der Datei ab. `SCRIPTER_DATA_DIR` und `SCRIPTER_BACKUP_DIR` können in `.env` auf eigene Verzeichnisse zeigen. Verwende disjunkte Verzeichnisse und verlinke Backups nicht ins Datenverzeichnis.
3. Setze SMTP-Host, Absender und ggf. Benutzer. Port 587 nutzt STARTTLS, Port 465 implizites TLS mit `SCRIPTER_SMTP_IMPLICIT_TLS=true`. Der Server prüft das SMTP-Zertifikat. Öffentliche Registrierung ist standardmäßig deaktiviert. Plane Platz für das Image, die Datenbank mit standardmäßig 512 MiB Obergrenze, WAL, temporäre Uploads oder Exporte und parallel mindestens zwei Snapshot-Dateien am Sicherungsziel. Beim Standardlimit können zwei laufende SCRPT-Anfragen zusammen bis zu rund 146 MiB temporären Datenträgerplatz belegen.
4. Lege ein separates internes Docker-Netz an und verbinde ausschließlich den zuständigen Node64-Konnektor mit diesem Netz. Nutze den tatsächlichen Containernamen.

   ```sh
   docker network create --internal scripter-node64
   docker network connect scripter-node64 NODE64_CONTAINERNAME
   docker network inspect scripter-node64 --format '{{.Internal}}'
   ```

   Das Netz ist in Compose extern referenziert. Wenn Node64 später als Container neu angelegt wird, stelle die Verbindung über seine eigene freigegebene Konfiguration dauerhaft sicher. Die API hat ein getrenntes Ausgangsnetz für SMTP. Weder 8081 noch die Datenbank werden auf dem Host veröffentlicht.
5. Prüfe den lokalen Build und starte nach Freigabe den Dienst.

   ```sh
   docker compose --profile maintenance config --quiet
   docker compose build --pull --no-cache api
   docker compose up -d api
   docker compose ps
   docker compose exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8081/healthz', timeout=3).read().decode())"
   ```

   Die API ist standardmäßig auf 256 MiB RAM, 0,75 CPU, einen Worker und zwei gleichzeitig bearbeitete Inhaltsanfragen begrenzt. Der kurzlebige Wartungsdienst erhält 128 MiB und 0,5 CPU. Das sind Obergrenzen, keine Reservierungen. Plane Backups für Zeiten mit wenig Auslastung und prüfe auf dem Pi den Gesamtspeicher zusammen mit SLAPP und Node64. Miss beim ersten freigegebenen Lasttest mit `docker stats --no-stream`, Host-RAM, CPU-Temperatur und Datenträgerplatz. Bei einem Neubau auf dem Pi ggf. den lokalen Build auf eine freigegebene ARM64-Buildmaschine verlagern.

## Node64 und PROXY64

- Reserviere `scripter.pwserver.ipv64.de` und nutze eine eigene HTTPS-Hostroute über PROXY64 zum Node64-Konnektor. Der private Upstream für den angeschlossenen Konnektor lautet `http://scripter-api:8081`. Ein Loopback- oder öffentlicher Host-Port ist nicht erforderlich.
- Reiche `Authorization`, `X-Scripter-Generation`, `Idempotency-Key`, `X-Material-Name`, Methoden und Body durch. Deaktiviere Cache, Body- und Auth-Header-Logging für die API. Wenn der Proxy pfadbezogene Uploadgrenzen unterstützt, setze für SCRPT-Import mindestens das konfigurierte ZIP-Transportlimit (standardmäßig 73 MiB) und für Materialdateien die Einzeldateigröße (12 MiB). Wähle eine passende Zeitgrenze für den 90-Sekunden-Upload.
- Ergänze am vertrauenswürdigen Proxy eigene Grenzen pro Verbindung beziehungsweise Client, soweit der Proxy die Client-IP verlässlich kennt. Die API ignoriert Forwarded-Header und teilt das Peer-Budget für den tatsächlichen Node64-Konnektor. Erhöhe bei legitimen geteilten Zugriffen bei Bedarf `SCRIPTER_RATE_PEER_MULTIPLIER`. Kontobudget, globale Rate und Zeilenlimit bleiben dabei wirksam.
- Leite HTTP zu gültigem HTTPS um. Prüfe DNS, TLS-Zertifikat und `curl -fsS https://scripter.pwserver.ipv64.de/healthz` erst am freigegebenen Ziel. Für das Admin-CLI wird kein Dienstport benötigt.

## Konten per CLI

```sh
docker compose run --rm --no-deps maintenance python -m scripter_server.cli invite-registration --email test@example.com
docker compose run --rm --no-deps maintenance python -m scripter_server.cli list-users
docker compose run --rm --no-deps maintenance python -m scripter_server.cli revoke-sessions autor@example.com
```

`create-user … --verified` und `verify-user` setzen administrative Prüfung der E-Mail-Inhaberschaft und interaktive Passwortvergabe voraus. Das CLI bietet auch `disable-user`, `enable-user`, `reset-password`, `revoke-registration` und `prune`. Ein ausgegebener Einladungslink ist ein Geheimnis. Gib ihn nur über einen privaten Kanal weiter.

## Backup, Restore und Aufbewahrung

- `sh scripts/backup.sh` erzeugt einen konsistenten SQLite-Snapshot mit Materialdateien. Die Quelldatenbank wird schreibgeschützt geöffnet und muss bereits vorhanden sein. Die Dateirechte des Snapshots sind 0600. Das Skript führt danach `prune` aus. Nur der netzlose Wartungscontainer mountet das Sicherungsverzeichnis. Der laufende API-Container kann weder Sicherungen lesen noch überschreiben.
- Für den Betrieb kommen beispielsweise 14 tägliche und vier wöchentliche Sicherungen auf separatem verschlüsseltem Speicher infrage. Halte mindestens eine Kopie außerhalb des Pi vor. Snapshots enthalten personenbezogene und vertrauliche Projektdaten. Bestimme das tatsächliche Zeitfenster und prüfe Restore regelmäßig mit Testdaten. Die Skripte richten keinen Timer ein.
- Lege vor dem Restore eine aktuelle, separat aufbewahrte Sicherung an. Nach ausdrücklicher Bestätigung kannst du eine geprüfte Scripter-Datei laden.

  ```sh
  sh scripts/restore.sh --replace scripter-YYYYMMDDTHHMMSSZ.sqlite3
  ```

  Das Skript stoppt ausschließlich die Scripter-API. Der Wartungsprozess prüft Schema, SQLite-Integrität und bei vorhandener Server-ID deren Übereinstimmung. Anschließend schreibt er den bisherigen Stand in eine separate `before-restore-…`-Datei und ersetzt die Live-Datenbank atomar. Dabei wechseln die Synchronisationsgeneration und der Zugriffsstatus. Die API startet nach Erfolg mit wiederhergestellten Konten und Projekten in Quarantäne. Bei Fehlschlag bleibt die API für die Diagnose gestoppt.

## Administrative Freigabe nach Restore

1. Prüfe `list-users` und `list-recovery-projects`. Gleiche Eigentümer, Sperren, Löschentscheidungen und zwischenzeitlich entfernte Mitglieder mit der Vorher-Sicherung und deinen Aufzeichnungen ab.
2. Bestätige die Inhaberschaft jedes benötigten Kontos separat. Entsperre ein wiederhergestelltes Konto über `recover-user` mit einem neuen interaktiv vergebenen Passwort. Ein weiterhin gesperrtes Konto kann diesen Schritt nicht abschließen. Ein administratives `enable-user` allein hebt die Restore-Quarantäne nicht auf.
3. Bestätige Eigentümer, Projekt-ID und Titel des geprüften Projekts. Es wird zuerst im schreibgeschützten Archiv freigegeben. Der Eigentümer prüft den Stand und hebt die Archivierung auf, wenn wieder online bearbeitet werden soll. Mitglieder werden neu und mit überprüften Kapitelrechten eingeladen.

   ```sh
   docker compose run --rm --no-deps maintenance python -m scripter_server.cli list-recovery-projects
   docker compose run --rm --no-deps maintenance python -m scripter_server.cli recover-user autor@example.com --confirm-email-ownership
   docker compose run --rm --no-deps maintenance python -m scripter_server.cli release-project PROJEKT_UUID --owner-email autor@example.com --confirm-title 'Geprüfter Titel'
   ```

Die Vorher-Sicherung hält auch neuere Konfliktfassungen. Vergleiche bei Bedarf beide Datenbankstände in einer isolierten Umgebung. Erhalte lokale Projektentwürfe getrennt. Wiederhole niemals vorgemerkte Offline-Änderungen unter einer anderen Servergeneration ungeprüft.

## Konto administrativ löschen

Im Serververzeichnis zuerst den Löschplan anzeigen. Ein Eigentümerprojekt mit `successor` wird an dieses Mitglied übertragen. Bei `successor: null` wird es dauerhaft aus der aktiven Datenbank gelöscht. Eine gespeicherte Ernennung zu einem derzeit gesperrten Konto blockiert die Löschung. Geänderte Löschpläne brauchen eine neue Vorschau.

```sh
sudo docker compose run --rm --no-deps -T maintenance \
  python -m scripter_server.cli preview-delete-user 'nutzer@example.com'

sudo docker compose run --rm --no-deps -T maintenance \
  python -m scripter_server.cli delete-user 'nutzer@example.com' \
  --confirm 'WERT_AUS_DEM_FELD_CONFIRMATION'
```

Die Löschung widerruft die Sitzungen und entfernt personenbezogene Kontodaten. Kommentare des Kontos in erhaltenen Projekten werden geleert. Gemeinsam bearbeitete Manuskripte, Kapitelverläufe und Material erhalten ihre Integrität. Freitext, der von Mitwirkenden kopiert wurde, und bereits verteilte Exporte können personenbezogene Angaben behalten. Alte Sicherungsdateien unterliegen der eigenen Aufbewahrung. Bei der Wiederherstellung eines älteren Snapshots aus einer vorhandenen Live-Datenbank spielt Scripter protokollierte Löschungen und Eigentumsübertragungen erneut ein. Bei einer Wiederherstellung ohne diesen neueren Stand bleiben alle Konten und Projekte bis zur administrativen Freigabe in Quarantäne.

Vor der Aktualisierung auf Schema 4 eine geprüfte Scripter-Sicherung erstellen. Ein älterer Server kann die bereits migrierte Datenbank nicht öffnen. Für eine Rückkehr zu einer älteren Serverversion wäre die Vorher-Sicherung erforderlich.
