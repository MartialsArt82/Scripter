# Architektur und Migration

## Bestand und Integrationsgrenzen

| Bereich | Bestand in Scripter 1.7.2 | Umsetzung in Phase 2 |
|---|---|---|
| Gemeinsame Oberfläche | `index.html`, `app.js`, `appearance*`, `style.css`, `mobile.css`. Der Renderer bearbeitet ein aktives lokales Projekt und speichert über `window.desk`. | `online-ui.js` ergänzt eine eigene Schreibansicht. `online-sync.js` hält lokale Online-Entwürfe und Serverfassungen getrennt in IndexedDB. |
| Desktop | Electron 45 und Node 22.12+, `main.cjs` und `preload.cjs`, kontextisolierter Renderer und explizite IPC-Operationen. `project-archive.cjs` ersetzt SCRPT atomar nach einer Prüfung auf externe Änderungen. | `online-desktop.cjs` führt HTTPS-Anfragen und Dateiübertragungen im Main-Prozess aus. Electron `safeStorage` verwendet den Systemschlüsselbund. Unter Linux beim Backend `basic_text` bleibt die Sitzung im Speicher. |
| Android | SDK 35, min. API 26, WebView mit ausschließlich app-eigener HTTPS-Origin und Java-Bridge. `ProjectFiles.java` speichert interne Projektordner und überträgt ZIPs über den Android-Systemdialog. | `OnlineClient.java` führt HTTPS-Anfragen über die Plattform aus. AES-GCM mit Android Keystore schützt Sitzungen. Downloads werden erst vollständig zwischengespeichert und dann in den System-Dateidialog übergeben. |
| Inhalte | `core.cjs` und `project-validation.js` definieren Manifest v1. Kapitel, Kommentare, Storyboard und Materialien haben IDs. Kommentare verankern HTML über `data-comment-id`. | Die Online-Oberfläche übernimmt stabile Server-IDs, bereinigt angezeigtes und eingefügtes HTML mit DOMPurify und synchronisiert Kommentare unabhängig vom Manuskript. Der Austausch mit der lokalen Schreibwerkstatt erfolgt über SCRPT. |
| Bestehende Funktionen | `comments.js`, `storyboard.js`, `speech*` und `transcribe.py`, Wörterbücher, PDF.js-Satzvorschau, Pandoc, Android EPUB und plattformspezifischer Druck. | Der lokale Editor verwendet seine bestehenden Speicher- und Exportpfade. Die neue Oberfläche hat Texte für alle fünf App-Sprachen und nutzt die Geräteeinstellungen für Darstellungsgröße und Kontrast. |
| Pakete | `tools/pack.cjs`, `tools/package.py`, GTK-/Poppler-Druckhelfer für Linux, RPM/DEB, signierte Android-APK, macOS Intel/Apple Silicon und Windows x64. | Das Desktop-ASAR und das Android-Paket enthalten die gemeinsame Online-Oberfläche. Der Server bleibt ein separates Paket. |

Die Online-Verbindung beginnt beim Öffnen von **Online-Projekte**. Einladungen und Bestätigungslinks lassen sich im Konto-Bereich manuell einfügen. Die HTTPS-Kontoseite bietet den weiteren Weg über den Browser.

## Datenmodell

- `accounts`, `sessions`, `account_tokens`, `rate`. Sitzungen und Einmalcodes liegen als SHA-256-Digest vor. Das Passwort selbst wird mit Argon2id und zufälligem Salt gehasht.
- `projects`, `members`, `chapter_rights`, `invites` und `removed_members`. Die Eigentümer-ID gehört zur Projektzeile. Kapitel- und Mitgliedsbeziehungen verwenden zusammengesetzte Fremdschlüssel mit Projekt-ID.
- `chapters`, `revisions`, `mutations` und `conflicts`. Ein Kapitel hat eine stabile ID, eine Manuskript- und eine Kommentarrevision. Eine Wiederherstellung erzeugt eine neue Revision. Gelöschte Kapitel bleiben als Tombstones in der Datenbank.
- `comments`. Kommentare und Antworten sind separate Zeilen mit eigener ID, Autor-ID, Anzeigename, UTC-Zeit und Revision. Löschen ersetzt den Inhalt durch einen Tombstone, sodass Antworten erhalten bleiben.
- `notes`, `note_links`, `materials`, `material_chapters` und `presence`. Materialbytes liegen begrenzt als SQLite-BLOB in derselben Sicherung wie das Manifest. Es gibt keine öffentliche Dateifreigabe und keinen Dateisystempfad aus Benutzereingaben.
- `server_identity` hält die stabile Server-ID, Generations-ID und den Zeitpunkt des letzten Restores. `registration_pending` hält befristete E-Mail-Nachweise und Reservierungen. `invite_chapters` bindet ausgewählte Einladungsrechte.
- Projekte haben einen Zustand (`active`, `archived`, `deleted`), eine Einstellungsrevision und nach Restore eine Freigabesperre. `material_history` speichert ersetzte Materialfassungen. Löschvormerkungen und Materialhistorie zählen zum Kontingent.
- `imports` speichert den Digest eines Importauftrags pro Konto und dessen Server-ID. Das Originalarchiv bleibt bei der importierenden Person.

SQLite verwendet WAL, Fremdschlüssel, `synchronous=FULL` und einen begrenzten Lock-Wartewert. Die API schreibt mit `BEGIN IMMEDIATE`. Rollenprüfung und Änderung liegen im selben Schreibvorgang. Lesevorgänge verwenden einen SQLite-Snapshot.

## Rechte

| Rolle | Höchststufe pro Kapitel | Projektverwaltung |
|---|---|---|
| Eigentümer | Bearbeiten | Einladungen, Mitgliedschaft, Rechte, Kapitel anlegen, Reihenfolge, Löschung, Storyboard und Materialzuordnung |
| Autor | Bearbeiten | Kapitelinhalt ändern, Kommentar schreiben, Historie einsehen und wiederherstellen |
| Lektor | Kommentieren | Lesen und eigene Kommentare bearbeiten oder löschen |
| Leser | Lesen | Lesen und sichtbare Inhalte exportieren |

Kapitelstufen sind `none`, `read`, `comment`, `edit`. Die Rolle begrenzt die höchste Stufe. Neue Einladungen starten ohne Kapitelzugriff. Eigentümer können ausdrücklich alle Kapitel einschließlich künftiger Kapitel oder ausgewählte aktive Kapitel freigeben. Änderungen des Mitgliedsstandards wirken auf Kapitel ohne Einzelrecht. Vorhandene Mitgliedschaften und Einzelrechte bleiben bei der regulären Schemamigration erhalten. Fehlende Zugriffsrechte auf ein Kapitel oder eine fremde Ressource liefern `404`. Ein bekanntes Kapitel mit zu niedriger Stufe liefert `403`. Eigentümer können Kommentare moderieren. Vergangene Fassungen und private Konfliktfassungen erfordern aktuelles Bearbeitungsrecht. Konfliktfassungen sind dem Konto vorbehalten, das sie eingereicht hat.

Storyboard-Notizen und Material werden einem Mitglied angezeigt, wenn alle zugeordneten Kapitel für dieses Mitglied lesbar sind. Ein Eintrag ohne Zuordnung bleibt beim Eigentümer. Verbindungen erscheinen nur, wenn beide Notizen sichtbar sind. Legacy-Material ist nach dem Import zunächst unzugeordnet. Freitext, den ein berechtigter Mensch absichtlich aus einer anderen Quelle kopiert, lässt sich durch Zuordnungen nicht automatisch erkennen. Vor Veröffentlichung einer Notiz oder eines Anhangs prüft der Eigentümer deshalb die inhaltliche Zuordnung.

## Synchronisation und Offline-Verhalten

Der Client hält einen lokalen Arbeitsentwurf und eine persistente Outbox je Server, Konto und Projekt. Für Änderungen speichert er Servergeneration, Kapitel-ID, Basisrevision, stabile Operations-UUID und die Änderungsdaten. Er speichert die Outbox vor dem Netzwerkaufruf. Bei Verbindungsverlust wiederholt er dieselbe UUID. Ein erfolgreicher Retry liefert innerhalb der Aufbewahrung dasselbe Ergebnis. Die API prüft die aktuellen Rechte auch bei wiederholten Anfragen.

Die Oberfläche speichert Schreibänderungen unmittelbar in IndexedDB. Sie gleicht das geöffnete Online-Projekt periodisch ab, sobald der Fokus außerhalb der Schreibfelder liegt. Ein expliziter Abgleich ist über die Schaltfläche oder das Speicherkürzel verfügbar. Kapitel mit einem Konflikt bleiben bis zum Vergleich und zur ausdrücklichen Übernahme als Entwurf erhalten. Nach einem Projektentzug wird der Offline-Index verworfen. Entwürfe bleiben im Wiederherstellungsbereich desselben Kontos zugänglich.

Bei einem Restore wechselt die Generation. Der Client behandelt alte Entwürfe und Konfliktkopien als lokalen Stand und hält die alte Outbox an. Der Server prüft die Generation auch bei Wiederholungen und verweigert ungeprüft erneut eingereichte alte Änderungen. Der bisherige Datenbankstand einschließlich neuerer serverseitiger Konflikte bleibt in einer privaten Vorher-Sicherung erhalten.

`POST /sync` vergleicht Versionspaare mit dem gefilterten Kapitelindex. Der Client lädt nur geänderte Manuskripte oder Kommentare. Der Server meldet weggefallene IDs nur, wenn der Client sie in seiner bekannten Liste angibt. Ein `409 revision_conflict` enthält die ID der zusätzlich gespeicherten Konfliktfassung. Der Client zeigt beide Fassungen an und sendet eine neue Änderung auf Basis der inzwischen aktuellen Revision. Präsenz läuft nach 60 Sekunden ab und sperrt keine Schreibvorgänge.

Bei `401`, `403` oder einem Entzug im Index bricht der Client das Hochladen der betroffenen Entwürfe ab. Er kennzeichnet sie als getrennte, lokale Entwürfe und lädt keine aktuellen Inhalte des entzogenen Kapitels. Bereits heruntergeladene Kopien können technisch nicht zuverlässig aus fremden Geräten zurückgerufen werden. Der Server prüft jede weitere Anfrage erneut.

## Schemamigration und Rückweg

Die API migriert beim Start transaktional von Schema 1 auf 2. Vor dem ersten Start eine geprüfte Phase-1-Sicherung und eine separate Testkopie anlegen. Es bleiben Kapitel, Kommentare, Formate, bestehende Konten und aktive Zugriffsrechte erhalten. Alte unverifizierte Passwort-Hashes bleiben inaktiv und werden bei erfolgreichem E-Mail-Nachweis durch das neu gesetzte Passwort ersetzt. Alte Bestätigungscodes werden gelöscht. Vormerkungen müssen neu begonnen werden. Offene ältere Projekteinladungen ohne explizite Rechte beginnen bei `none`. Prüfe vorab noch ausstehende Einladungen und die geänderten Request-Felder.

Für einen Rückweg den neuen Stand zuerst separat sichern. Die ältere API kann Schema 2 nicht öffnen. Ihren Start nur mit einer isolierten kompatiblen Kopie prüfen. Die automatisierte sichere Wiederherstellung gilt für Phase 1.1 und akzeptiert beide Schema-Versionen. Ein Rollback auf die alte API würde die Schutzmaßnahmen umgehen und eignet sich nur für isolierte Tests. Verfügbare neue Projektstände lassen sich zusätzlich als SCRPT sichern.

## Austausch mit bestehenden Projekten

1. Originaldatei lokal sichern, mit der vorhandenen App lesen und aus älteren Manifesten bei Bedarf eine SCRPT-Kopie erzeugen.
2. SCRPT-Datei unverändert an die Import-API übertragen. ZIP-Pfade, Größen, ZIP-Typen, Dateisignaturen, IDs und fremde Verweise werden geprüft. Die Datei wird nie auf dem Server entpackt. Import und Vergabe der Projekt-ID bilden eine Transaktion.
3. Das Onlineprojekt erhält eine neue Projekt-ID. Kapitel- und Kommentar-IDs, Figuren in Texten, Formatierung, Ziele, Notizen, Verbindungen und Materialbytes bleiben im unterstützten Format erhalten. Der Server bereinigt aktives HTML. Antworten aus v1 erhalten neue stabile Einzel-IDs. Da v1 keine Autoren oder Zeitstempel enthält, wird das importierende Konto mit Importzeit als Herkunft eingetragen.
4. Der Eigentümer ordnet unklassifiziertes Material, prüft Sichtbarkeit und lädt Mitglieder ein. Andere Konten erhalten gefilterte Exporte. Notizen mit gelöschten Kapitelverweisen behalten Inhalt und Verbindungen im Eigentümerexport und werden nach Import privat behandelt. Der Export enthält weiterhin `roman.json` und `Material/` und ist in Scripter 1.7.2 lesbar. Die v1-Datei enthält Kommentarantworten als Text und kann Serverrollen, Sitzungen, separate Antwort-IDs, Konfliktfassungen und Serverhistorie nicht darstellen. Sie bleiben serverseitig verfügbar. Alte lokale Buchsatz- und Gerätewerte bleiben für den Eigentümerexport erhalten. Projektmitglieder erhalten nur die Buchsatzwerte.
5. Lokale Projekte können parallel geöffnet werden. Für ein unabhängiges lokales Projekt lädt der Client die SCRPT-Kopie herunter.

Die Onlineprüfung ist für den Pi begrenzt. Sie akzeptiert Version 1 mit standardmäßig bis zu 73 MiB ZIP-Transport, 8 MiB Manifest, 12 MiB je Anhang und 64 MiB pro Projekt einschließlich gespeicherter Fassungen. Die Datei bleibt bei Ablehnung lokal unverändert. Unbekannte Dateitypen oder Beschädigungen werden mit einem Fehler abgelehnt, damit der Import keine Daten stillschweigend entfernt.

## Vor der Integration festzulegen

- Welche bisher lokal verwendeten Materialtypen und Projektgrößen müssen online auf dem Pi unterstützt werden?
- Dauer der Historie und Backups, organisatorische Regeln für Offline-Kopien und Freigabe privater Kommentare. Die API verwendet 30 Manuskriptfassungen je Kapitel und hält Konfliktfassungen bis zum expliziten Verwerfen oder bis zur Quota.
- Geräteübergreifende Identität für Synchronisation, Konfliktanzeige und Outbox-Aufbewahrung, Android-App-Links und der tatsächliche Node64-/PROXY64-Netzpfad.
