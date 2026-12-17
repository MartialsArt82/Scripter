# Prüfprotokoll · Phase 1

Alle Prüfungen liefen mit synthetischen Konten und Projekten. SMTP wurde in den API-Tests durch einen Testempfänger ersetzt. Für Chromium und die Containerprüfung kam eine lokale, separat angelegte Datenbank zum Einsatz.

| Prüfung | Ergebnis |
|---|---|
| Python 3.12 auf Linux x86_64 | **14 Tests bestanden.** Registrierung und Verifizierung, Anmeldung und Limits, Passwortwechsel und -reset, Sitzungswiderruf, rollen- und kapitelgebundene Einladungen, Entzug, isolierte Ressourcenansichten, konkurrierende und wiederholte Mutationen, Kommentare, Präsenz, ZIP/HTML/Größenprüfung, Import, Export sowie Backup und Restore. |
| Desktop-SCRPT v1 | Der bestehende Node-Archivcode hat ein Projekt geschrieben. Die API hat es importiert und exportiert. Der bestehende Archivcode hat den Export wieder eingelesen. Kapitel, Formatierung, Kommentarantworten und Anhang blieben lesbar. Die Eingabedatei blieb bytegleich. |
| ARM64 mit Python 3.13 und SQLite 3.46.1 | **13 Server-Tests bestanden.** Ausgeführt mit QEMU im Cortex-A53-Modell aus dem anhand seiner OCI-Digests geprüften ARM64-Debian-13-Unterbau. Python, SQLite, Argon2 und die HTML-Bibliothek liefen als ARM64-Binärdateien. Der zusätzliche Desktop-Archivtest lief auf x86_64. |
| Docker x86_64 und Compose | Produktions-Dockerfile mit temporär eingebundenem Cloud-CA-Bundle gebaut. Containerstart als UID 10001, schreibgeschütztes Root-Dateisystem, Health und Browser-Kontoseite geprüft. Compose-Konfiguration weist ausschließlich Loopback-Port 8081 und eigene Mounts aus. |
| Chromium | Einladungslink und manuelle Eingabe im Browser ausprobiert. Gültige Anmeldung führte zur Mitgliedschaft. Das Fragment wurde aus der Adresse entfernt und die Sitzung anschließend serverseitig widerrufen. Kein Token in Local Storage, Session Storage oder Cookies. |
| Client-Bestand | Änderungen liegen unter `server/`. Quellcode, lokale Projektpfade und Release-Konfiguration für Windows, Linux, macOS und Android entsprechen dem Ausgangsstand. |

Die Starlette-Testbibliothek meldet einen Deprecation-Hinweis für den verwendeten HTTPX-Testclient. Der Hinweis betrifft den Testadapter.

## Ressourcen

| Wert | Einordnung |
|---|---|
| 384 MiB Container-RAM, 1 CPU-Zeitkontingent, 64 PIDs | Konfigurierte Compose-Startwerte für den Pi |
| Ca. 56 MiB RSS, x86_64 | Leerlaufprozess nach Abruf von Health und Kontoseite. Kein Lastwert für den Pi. |
| Ca. 136 MiB Imagegröße, x86_64 | Gemessene lokale Imagegröße |
| 32 MiB Transport, 12 MiB je Materialdatei, 64 MiB pro Projekt einschließlich Fassungen | Standardgrenzen. Kleinere JSON-Anfragen sind auf maximal 6 MiB begrenzt, das importierte Manifest auf 4 MiB. |
| 512 MiB SQLite-Datenbankgröße | Konfigurierter Ausgangswert. WAL und Backups brauchen zusätzlichen Speicher. |

## Zur Freigabe offen

- Auswahl der Dateitypen und Projektgrößen für den Pi. Die Phase-1-API akzeptiert eine begrenzte Menge von Text-, Bild-, Medien- und Dokumentformaten. Ein abgelehnter Import lässt das lokale Original unangetastet.
- Rechte-Standard für neue Einladungen und spätere Darstellung der Zusammenarbeit. Eigentümer können Kapitelzugriff schon in der Einladung standardmäßig auf `none` setzen.
- Offline-Cache und Entwürfe auf Desktop und Android, sichere native Tokenspeicher, Konfliktanzeige und plattformübergreifende E2E-Tests sind Gegenstand der folgenden Phasen.
- Der Test auf einem physischen Pi, das tatsächliche Speicherverhalten neben SLAPP, das SMTP-Konto und die Netzverbindung von Node64/PROXY64 zum Loopback-Port sind bei Freigabe der Betriebsphase zu prüfen. Der ARM64-Nachweis hier ist emuliert.
