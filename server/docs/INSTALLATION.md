# Installation auf Raspberry Pi 3 Model B

Diese Anleitung ist für die Freigabe der Betriebsphase gedacht. Installationsziel ist Debian 13 ARM64 mit Docker Compose v2. Benötigt werden eine eigene Datenpartition oder ein persistentes lokales Verzeichnis und ein separates Sicherungsziel. SQLite benötigt ein Dateisystem mit zuverlässigen Dateisperren. Datenbank und WAL gehören auf lokalen Speicher.

## Vorbereitung nach Freigabe

1. Prüfe `uname -m` auf `aarch64`, die Compose-Version und ob der Loopback-Port 8081 frei ist. Der bestehende Dienst auf Port 8080 kann parallel laufen. Verwende nur ein eigenes Verzeichnis für Scripter.
2. Wechsle im freigegebenen Quellstand zu `server/`. Erstelle Konfiguration und Verzeichnisse. Die Compose-Anwendung heißt `scripter-sync`. Container, SQLite-Datei und Backups liegen getrennt von SLAPP.

   ```sh
   cp .env.example .env
   chmod 600 .env
   sudo install -d -o 10001 -g 10001 -m 0700 state backups
   install -d -m 0700 secrets
   sudo install -o 10001 -g 10001 -m 0400 /dev/null secrets/smtp-password
   ```

   Die Besitzerangaben gelten für Docker auf dem Pi ohne UID-Remapping. Bei Rootless Docker den Host-Besitzer entsprechend der UID-Abbildung einstellen. Lege das SMTP-Passwort über den vorgesehenen Secret-Speicher in der Datei ab. Dateieinstellungen wie `SCRIPTER_DATA_DIR` und `SCRIPTER_BACKUP_DIR` können in `.env` auf andere Verzeichnisse zeigen. Für den SMTP-Test genügen isolierte Testkonten des gewählten Mailanbieters.
3. Setze SMTP-Host, Absender und ggf. Benutzer. Port 587 nutzt STARTTLS, Port 465 implizites TLS mit `SCRIPTER_SMTP_IMPLICIT_TLS=true`. Der Server prüft das SMTP-Zertifikat. Öffentliche Registrierung ist standardmäßig deaktiviert. Zum Start sind mindestens rund 1 GiB freier Platz für Image, Datenbank und WAL sinnvoll. Lege Sicherungen auf separatem Speicher ab.
4. Prüfe die Compose-Konfiguration und starte den Dienst.

   ```sh
   docker compose config --quiet
   docker compose build api
   docker compose up -d api
   docker compose ps
   curl -fsS http://127.0.0.1:8081/healthz
   ```

   Der Worker hat standardmäßig 384 MiB RAM, 1 CPU und höchstens zwei gleichzeitige API-Anfragen mit Scripter-Inhalten. CPU-Quota ist Docker-Zeitbudget, keine Reservierung. Das Ziel ist Betrieb mit wenigen gleichzeitigen Nutzern. Beobachte beim freigegebenen Test `docker stats --no-stream`, Host-RAM, CPU-Temperatur und Datenträgerplatz, besonders beim ZIP-Import und SMTP.

## Node64 und PROXY64

- Reserviere in Node64 den Hostnamen `scripter.pwserver.ipv64.de` und verknüpfe ihn mit dem bestehenden HTTPS-Einstieg von PROXY64. Konfiguriere eine **eigene** Host-Route für Scripter. Der Upstream auf dem Pi ist `http://127.0.0.1:8081`. Der vorhandene Upstream für SLAPP bleibt auf Port 8080.
- Das Loopback-Binding setzt voraus, dass der Proxy oder sein lokaler Konnektor denselben Host-Netzwerkraum erreicht. Wenn PROXY64 in einem weiteren Container oder auf einem anderen Host läuft, muss der konkrete private Netzpfad vor Installation geklärt werden. Ein Proxy-Container erreicht mit seinem eigenen `127.0.0.1` den API-Container nicht. Ein privates separates Proxy-Netz oder ein bestehender autorisierter lokaler Konnektor sind mögliche Anbindungen. Auf der öffentlichen Hostadresse bleibt 8081 geschlossen.
- Leite `Authorization`, Methoden und Request-Body durch. Vermeide Body- und Auth-Header-Logging. Logge nur erforderliche Metadaten, möglichst ohne Querystrings. Cache die API nicht. Setze die Uploadgröße passend zu `SCRIPTER_BODY_LIMIT` und begrenze Verbindungszahl und -rate zusätzlich im Proxy. Der Standalone-Server vertraut keinem Client-`X-Forwarded-For`. Seine Peer-Rate ist hinter dem Proxy daher ein gemeinsames Budget.
- Leite HTTP zu gültigem HTTPS um. Prüfe DNS, TLS-Zertifikat und `curl -fsS https://scripter.pwserver.ipv64.de/healthz` erst am freigegebenen Ziel. Weder SQLite noch das Admin-CLI brauchen einen Netzwerkport. Frontend und Bridge müssen später den systemweiten TLS-Vertrauenstore verwenden.

## Konten per CLI

```sh
docker compose exec api python -m scripter_server.cli create-user autor@example.com "Beispielkonto" --verified
docker compose exec api python -m scripter_server.cli invite-registration --email test@example.com
docker compose exec api python -m scripter_server.cli list-users
docker compose exec api python -m scripter_server.cli revoke-sessions autor@example.com
```

Verwende `--verified` nur nach separater administrativer Prüfung. Das CLI bietet außerdem `verify-user`, `disable-user`, `enable-user`, `reset-password`, `revoke-registration` und `prune`. Passwörter werden interaktiv gelesen. Ein ausgegebener Einladungslink ist ein Geheimnis. Gib ihn über einen dafür vorgesehenen privaten Kanal weiter. Der Server loggt seinen Inhalt nicht.

## Backup, Restore und Aufbewahrung

- `sh scripts/backup.sh` erzeugt einen konsistenten SQLite-Snapshot mit Sicherung der Materialdateien innerhalb der Datenbank. Die Dateirechte sind 0600. Danach entfernt `prune` abgelaufene Sitzungen, Rate-Limit-Einträge und alte Idempotenzdaten.
- Plane nach Freigabe regelmäßige Sicherungen. Für einen kleinen Pi eignen sich als Anfangswert 14 tägliche und vier wöchentliche Sicherungen auf einem verschlüsselten separaten Ziel. Bewahre mindestens eine Kopie außerhalb des Pi auf. Snapshots enthalten personenbezogene und vertrauliche Projektdaten. Bestimme das tatsächliche Zeitfenster und prüfe Wiederherstellungen mit Testdaten. Die Skripte richten keinen Timer ein.
- Restore überschreibt die Scripter-Datenbank. Erstelle vorab ein aktuelles Backup und stelle sicher, dass nur der Scripter-Compose-Dienst betroffen ist. Nach der ausdrücklichen Bestätigung kann ein geprüftes Archiv im Backup-Verzeichnis geladen werden:

  ```sh
  sh scripts/restore.sh --replace scripter-YYYYMMDDTHHMMSSZ.sqlite3
  ```

  Das Skript stoppt zuvor die API. Der Restore prüft Schema und SQLite-Integrität und ersetzt die Datenbank im selben Dateisystem atomar. Wiederhergestellte Sitzungen, Verifizierungs- und Reset-Links sowie Einladungen werden ungültig, um widerrufene Zugangsdaten nicht wieder zu aktivieren. Wenn der Restore fehlschlägt, bleibt die API für die Diagnose gestoppt.

Die App-Builds verwenden die bestehende Release-Pipeline. Das Serverpaket wird lokal auf dem Pi oder einer freigegebenen ARM64-Buildmaschine gebaut. In diesem Branch gibt es keinen Deployment-Workflow.
