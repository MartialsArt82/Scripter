# Architektur und Migration

## Bestand und Integrationsgrenzen

| Bereich | Bestand in Scripter 1.7.2 | Anschluss für Phase 2 |
|---|---|---|
| Gemeinsame Oberfläche | `index.html`, `app.js`, `appearance*`, `style.css`, `mobile.css`. Der Renderer bearbeitet ein aktives lokales Projekt und speichert über `window.desk`. | Neben dem lokalen Projektadapter einen Onlineadapter einführen. Projektliste und Zusammenarbeit in derselben Oberfläche anzeigen. |
| Desktop | Electron 40 und Node 22+, `main.cjs` und `preload.cjs`, kontextisolierter Renderer und explizite IPC-Operationen. `project-archive.cjs` schreibt den Arbeitsstand dauerhaft und ersetzt SCRPT atomar nach einer Prüfung auf externe Änderungen. Lokale Cloud-Ordner sind dateibasierte Kopien. | HTTPS, Outbox und Sitzung im Main-Prozess kapseln. Electron `safeStorage` mit verfügbarem Systemschlüsselbund verwenden. Unter Linux beim Backend `basic_text` nur eine flüchtige Sitzung erlauben. Die bestehenden Dateipfade separat erhalten. |
| Android | SDK 35, min. API 26, WebView mit ausschließlich app-eigener HTTPS-Origin und Java-Bridge. `ProjectFiles.java` speichert interne Projektordner und überträgt ZIPs über den Android-Systemdialog. `mobile-desk.js` passt die gemeinsame Oberfläche an. | Netzclient und Tokenverschlüsselung mit Android Keystore in Java implementieren. Nur erlaubte Operationen in der Bridge anbieten. Für Einladungen verifizierte App Links, manuelles Einfügen und Browser-Fallback berücksichtigen. |
| Inhalte | `core.cjs` und `project-validation.js` definieren Manifest v1. Kapitel, Kommentare, Storyboard und Materialien haben IDs. Kommentare verankern HTML über `data-comment-id`. Lokale Antworten sind Zeichenketten. | Gemeinsames Datenmodell über stabile IDs abbilden. HTML im Renderer wie bisher mit DOMPurify bereinigen. Serverkommentare unabhängig vom Manuskript laden. |
| Bestehende Funktionen | `comments.js`, `storyboard.js`, `speech*` und `transcribe.py`, fünf Sprachen in `i18n*`, Wörterbücher und Synonyme in `data/`, Schriften und Icons, PDF.js-Satzvorschau, Pandoc, Android EPUB und plattformspezifischer Druck. | Online-Adapter in die vorhandenen Editor- und Exportpfade einhängen. Persönliche Geräteeinstellungen und Sprachregeln lokal halten. DE, EN, FR, ES, PT und die mobile Darstellung beim UI-Umbau testen. |
| Pakete | `tools/pack.cjs`, `tools/package.py`, GTK-/Poppler-Druckhelfer für Linux, RPM/DEB, signierte Android-APK, macOS Intel/Apple Silicon und Windows x64. Der Release-Workflow hat einen expliziten Branchfilter. | Server bleibt ein eigenes Artefakt. Desktop-ASAR und Android-Assetliste bleiben auf den bisherigen Modulen. Client-Build-Matrix nach der Integration verifizieren. |

In Phase 1 bleiben die bestehenden Client-Einstiegspunkte und Projektdateien unberührt. Es gibt keine automatische Verbindung bestehender Installationen mit einem Server.

## Datenmodell

- `accounts`, `sessions`, `account_tokens`, `rate`. Sitzungen und Einmalcodes liegen als SHA-256-Digest vor. Das Passwort selbst wird mit Argon2id und zufälligem Salt gehasht.
- `projects`, `members`, `chapter_rights`, `invites` und `removed_members`. Die Eigentümer-ID gehört zur Projektzeile. Kapitel- und Mitgliedsbeziehungen verwenden zusammengesetzte Fremdschlüssel mit Projekt-ID.
- `chapters`, `revisions`, `mutations` und `conflicts`. Ein Kapitel hat eine stabile ID, eine Manuskript- und eine Kommentarrevision. Eine Wiederherstellung erzeugt eine neue Revision. Gelöschte Kapitel bleiben als Tombstones in der Datenbank.
- `comments`. Kommentare und Antworten sind separate Zeilen mit eigener ID, Autor-ID, Anzeigename, UTC-Zeit und Revision. Löschen ersetzt den Inhalt durch einen Tombstone, sodass Antworten erhalten bleiben.
- `notes`, `note_links`, `materials`, `material_chapters` und `presence`. Materialbytes liegen begrenzt als SQLite-BLOB in derselben Sicherung wie das Manifest. Es gibt keine öffentliche Dateifreigabe und keinen Dateisystempfad aus Benutzereingaben.
- `imports` speichert den Digest eines Importauftrags pro Konto und dessen Server-ID. Das Originalarchiv bleibt bei der importierenden Person.

SQLite verwendet WAL, Fremdschlüssel, `synchronous=FULL` und einen begrenzten Lock-Wartewert. Die API schreibt mit `BEGIN IMMEDIATE`. Rollenprüfung und Änderung liegen im selben Schreibvorgang. Lesevorgänge verwenden einen SQLite-Snapshot.

## Rechte

| Rolle | Standardrecht pro Kapitel | Projektverwaltung |
|---|---|---|
| Eigentümer | Bearbeiten | Einladungen, Mitgliedschaft, Rechte, Kapitel anlegen, Reihenfolge, Löschung, Storyboard und Materialzuordnung |
| Autor | Bearbeiten | Kapitelinhalt ändern, Kommentar schreiben, Historie einsehen und wiederherstellen |
| Lektor | Kommentieren | Lesen und eigene Kommentare bearbeiten oder löschen |
| Leser | Lesen | Lesen und sichtbare Inhalte exportieren |

Kapitelstufen sind `none`, `read`, `comment`, `edit`. Die Rolle begrenzt die höchste Stufe. Eine Einladung kann mit `initial_access: none` an Mitgliedschaft ohne Kapitelzugriff gebunden werden. Eigentümer gewähren danach gezielt Rechte. Fehlende Zugriffsrechte auf ein Kapitel oder eine fremde Ressource liefern `404`. Ein bekanntes Kapitel mit zu niedriger Stufe liefert `403`. Eigentümer können Kommentare moderieren. Vergangene Fassungen und private Konfliktfassungen erfordern aktuelles Bearbeitungsrecht. Konfliktfassungen sind dem Konto vorbehalten, das sie eingereicht hat.

Storyboard-Notizen und Material werden einem Mitglied angezeigt, wenn alle zugeordneten Kapitel für dieses Mitglied lesbar sind. Ein Eintrag ohne Zuordnung bleibt beim Eigentümer. Verbindungen erscheinen nur, wenn beide Notizen sichtbar sind. Legacy-Material ist nach dem Import zunächst unzugeordnet. Freitext, den ein berechtigter Mensch absichtlich aus einer anderen Quelle kopiert, lässt sich durch Zuordnungen nicht automatisch erkennen. Vor Veröffentlichung einer Notiz oder eines Anhangs prüft der Eigentümer deshalb die inhaltliche Zuordnung.

## Synchronisation und Offline-Verhalten

Der Client hält einen lokalen Arbeitsentwurf und eine persistente Outbox je Server, Konto und Projekt. Für Änderungen speichert er Kapitel-ID, Basisrevision, stabile Operations-UUID und die Änderungsdaten. Er speichert die Outbox vor dem Netzwerkaufruf. Bei Verbindungsverlust wiederholt er dieselbe UUID. Ein erfolgreicher Retry liefert innerhalb der Aufbewahrung dasselbe Ergebnis. Die API prüft die aktuellen Rechte auch bei wiederholten Anfragen.

`POST /sync` vergleicht Versionspaare mit dem gefilterten Kapitelindex. Der Client lädt nur geänderte Manuskripte oder Kommentare. Der Server meldet weggefallene IDs nur, wenn der Client sie in seiner bekannten Liste angibt. Ein `409 revision_conflict` enthält die ID der zusätzlich gespeicherten Konfliktfassung. Der Client zeigt beide Fassungen an und sendet eine neue Änderung auf Basis der inzwischen aktuellen Revision. Präsenz läuft nach 60 Sekunden ab und sperrt keine Schreibvorgänge.

Bei `401`, `403` oder einem Entzug im Index bricht der Client das Hochladen der betroffenen Entwürfe ab. Er kennzeichnet sie als getrennte, lokale Entwürfe und lädt keine aktuellen Inhalte des entzogenen Kapitels. Bereits heruntergeladene Kopien können technisch nicht zuverlässig aus fremden Geräten zurückgerufen werden. Der Server prüft jede weitere Anfrage erneut.

## Migration und Rückweg

1. Originaldatei lokal sichern, mit der vorhandenen App lesen und aus älteren Manifesten bei Bedarf eine SCRPT-Kopie erzeugen.
2. SCRPT-Datei unverändert an die Import-API übertragen. ZIP-Pfade, Größen, ZIP-Typen, Dateisignaturen, IDs und fremde Verweise werden geprüft. Die Datei wird nie auf dem Server entpackt. Import und Vergabe der Projekt-ID bilden eine Transaktion.
3. Das Onlineprojekt erhält eine neue Projekt-ID. Kapitel- und Kommentar-IDs, Figuren in Texten, Formatierung, Ziele, Notizen, Verbindungen und Materialbytes bleiben im unterstützten Format erhalten. Der Server bereinigt aktives HTML. Antworten aus v1 erhalten neue stabile Einzel-IDs. Da v1 keine Autoren oder Zeitstempel enthält, wird das importierende Konto mit Importzeit als Herkunft eingetragen.
4. Der Eigentümer ordnet unklassifiziertes Material, prüft Sichtbarkeit und lädt Mitglieder ein. Andere Konten erhalten gefilterte Exporte. Der Export enthält weiterhin `roman.json` und `Material/` und ist in Scripter 1.7.2 lesbar. Die v1-Datei enthält Kommentarantworten als Text und kann Serverrollen, Sitzungen, separate Antwort-IDs, Konfliktfassungen und Serverhistorie nicht darstellen. Sie bleiben serverseitig verfügbar. Alte lokale Buchsatz- und Gerätewerte bleiben für den Eigentümerexport erhalten. Projektmitglieder erhalten nur die Buchsatzwerte.
5. Lokale Projekte können parallel geöffnet werden. Für ein unabhängiges lokales Projekt lädt der Client die SCRPT-Kopie herunter.

Die Onlineprüfung ist für den Pi begrenzt. Sie akzeptiert Version 1 mit bis zu 32 MiB Transport, 4 MiB Manifest, 12 MiB je Anhang und 64 MiB pro Projekt einschließlich gespeicherter Fassungen. Die Datei bleibt bei Ablehnung lokal unverändert. Unbekannte Dateitypen oder Beschädigungen werden mit einem Fehler abgelehnt, damit der Import keine Daten stillschweigend entfernt.

## Vor der Integration festzulegen

- Soll ein Eigentümer bei neuen Einladungen standardmäßig `initial_access: none` erhalten oder Kapitelfreigaben nach Rollenstandard sehen? Die API unterstützt beide Varianten.
- Welche bisher lokal verwendeten Materialtypen und Projektgrößen müssen online auf dem Pi unterstützt werden?
- Dauer der Historie und Backups, organisatorische Regeln für Offline-Kopien und Freigabe privater Kommentare. Die API verwendet 30 Manuskriptfassungen je Kapitel und hält Konfliktfassungen bis zum expliziten Verwerfen oder bis zur Quota.
- Geräteübergreifende Identität für Synchronisation, Konfliktanzeige und Outbox-Aufbewahrung, Android-App-Links und der tatsächliche Node64-/PROXY64-Netzpfad.
