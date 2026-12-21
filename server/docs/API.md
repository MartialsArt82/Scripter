# API-Vertrag v1 · Phase 1.1

Basis `https://scripter.pwserver.ipv64.de/v1`. JSON verwendet UTF-8. IDs sind kleingeschriebene UUIDs und Zeiten UTC-Unixsekunden. Geschützte Aufrufe verwenden `Authorization: Bearer <opaque-token>`. Linktoken gehen ausschließlich im JSON-Body an die API. `GET /openapi.json` liefert die genauen Eingabetypen. `GET /healthz` prüft die Datenbankverbindung und liefert nur einen Status.

## Konto und Einladungen

| Methode und Pfad relativ zu /v1 | Felder und Ergebnis |
|---|---|
| POST /auth/register | `email, name, invitation?, verification?`. `202` und Bestätigungsmail mit Zahlencode bei `verification: "code"`, sonst mit Link für ältere Clients. Das Passwortfeld ist in diesem Schritt ungültig. |
| POST /auth/verify | `email, code, password, name?` oder `token, password, name?, email?`. Prüft den E-Mail-Nachweis und setzt das neue Passwort in einer Transaktion. Der Nachweis ist einmalig. |
| POST /auth/verify/request | `email` sendet für eine gültige Vormerkung einen Ersatzcode mit unverändertem Ablaufdatum. |
| POST /auth/login | `email, password`. Ergebnis `token, expires, id, name`. |
| GET /auth/me | Eigene `id, email, name`. |
| POST /auth/password | `current, password`. Widerruft alle Sitzungen. |
| POST /auth/reset/request, POST /auth/reset | `email` anfordern, `token, password` einlösen. Widerruft alle Sitzungen. |
| POST /auth/logout, POST /auth/logout/all | Aktuelle oder alle Sitzungen widerrufen. |
| GET /auth/account-deletion | Angemeldetes Konto sieht den eigenen Löschplan und dessen `confirmation`-Wert. |
| POST /auth/account-deletion | `current, confirmation`. Prüft Passwort und aktuellen Plan. Löscht das eigene Konto und widerruft alle Sitzungen atomar. |
| POST /projects/{p}/invites | Eigentümer setzt `role, email?, ttl_hours?, uses?, chapter_scope?, chapters?, initial_access?, send_email?, successor?`. Mit `send_email` und E-Mail wird der Versand angestoßen. Eine Einladung als weiterer Eigentümer erfordert eine gebundene Adresse und ist einmalig. |
| GET /projects/{p}/invites, DELETE /projects/{p}/invites/{id} | Eigentümer listet offene Einladungen oder widerruft eine. Der Link wird nur beim Erstellen ausgegeben. |
| POST /projects/{p}/invites/{id}/rotate | Eigentümer erzeugt einen kopierbaren Ersatzlink. Der frühere Link verliert seine Gültigkeit. |
| POST /invites/accept | `token`, nach Anmeldung und E-Mail-Verifizierung. Erst die atomare Annahme erzeugt die Mitgliedschaft. |
| POST /invites/inspect | `token` einer offenen Projekteinladung. Liefert den Titel und für gebundene Einladungen die Zieladresse sowie den Hinweis, ob Registrierung nötig ist. Der Aufruf verbraucht die Einladung nicht. |

Registrierte Personen können die ursprüngliche Einladung nach E-Mail-Verifizierung öffnen. Browser-Fallback `/account#invite=…` akzeptiert auch manuell eingegebene Codes. Ein Projektlink kann die Registrierung ermöglichen, sein Einlösen für das Projekt erfordert jedoch eine explizite Annahme. Der Browser widerruft seine temporäre Sitzung nach der Annahme.

Eine erfolgreiche Vormerkung belegt einen Einladungsplatz bis zu 60 Minuten. Nach E-Mail-Bestätigung hält ein Projektlink den Platz für die ausdrückliche Annahme bis zu 24 Stunden, jeweils höchstens bis zum Ablauf der Einladung. Registrierungseinladungen werden mit der Bestätigung verbraucht. Widerruf, Rotation und Ablauf geben Platz und Vormerkung frei.

Mit `SCRIPTER_PUBLIC_REGISTRATION=true` beginnt die Registrierung ohne Einladung. Die Schreibwerkstatt startet die Registrierung mit `email, name, verification: "code"`. Die Mail enthält einen achtstelligen Einmalcode, dessen Argon2id-Hash der Server höchstens eine Stunde speichert. Zum Abschluss sendet der Client `email, code, name?, password` an `/auth/verify`. Ältere Clients können weiterhin eine linkbasierte Registrierung mit `token` abschließen.

`chapter_scope` ist standardmäßig `none`. `all` gewährt die mit `initial_access` gewählte Stufe oder den Rollen-Höchstwert, auch für spätere Kapitel. `selected` erfordert ein Objekt `chapters` mit Kapitel-ID und Stufe. Die Einlösung übernimmt nur darin enthaltene aktive Kapitel. Alle übrigen und künftigen Kapitel starten bei `none`. Die Rollenobergrenze gilt für jede Einzelstufe. Die Einladungsliste enthält `default_level` und die begrenzten Freigaben als numerische Stufen (0–3).

## Serveridentität und Restore

`GET /server` gibt ohne Anmeldung `id, generation, restored_at` aus. `id` identifiziert die Serverinstallation dauerhaft. Nach einem Restore wechselt `generation`. `restored_at` ist bis zum ersten Restore `null`.

Alle projektbezogenen Schreibaufrufe und `POST /invites/accept` benötigen `X-Scripter-Generation` mit der Generation, auf der die Änderung basiert. Fehlend ist `428 generation_required`, abweichend ist `409 generation_changed`. Beide liefern `{"detail":{"code":"…","id":"…","generation":"…","restored_at":…}}`. Die Generationsprüfung und die Änderung liegen in derselben Transaktion. Kontooperationen sowie die leseorientierte `POST /sync` brauchen den Header nicht.

Nach einer neuen Generation gespeicherte Serverrevisionen und den Servercache neu abgleichen. Je Server-ID, Konto, Projekt **und Generation** indizieren. Lokale Entwürfe und die alte Outbox separat behalten. Niemals einer alten Operation automatisch den neuen Header oder eine neue Basisrevision geben. Nach Neuanmeldung und Berechtigungsprüfung beide Fassungen vergleichen und nur eine ausdrücklich neu bestätigte Änderung mit aktueller Revision und neuer Operations-ID senden. Die API selbst verändert keine lokalen Clientdaten.

## Projekte, Kapitel und Berechtigungen

| Methode und Pfad | Verhalten |
|---|---|
| GET /projects, POST /projects | Sichtbare Projektliste mit Rolle und Zustand. `?include_deleted=true` zeigt Eigentümern auch ihre Löschvormerkungen. Erstellen mit `title, author?`. |
| GET, PATCH /projects/{p} | Details mit `revision` und `lifecycle`. Eigentümer ändern mit `base_revision` und optional `title, author, category, accent, book`. `book` akzeptiert einzelne Buchsatzfelder. |
| PUT /projects/{p}/archive | Eigentümer setzt `base_revision, archived`. Archivierte Projekte bleiben lesbar. Änderungen am Manuskript und neue Freigaben sind gesperrt. |
| DELETE /projects/{p}, POST /projects/{p}/restore | Eigentümer sendet `base_revision, confirm_title`. Löschung setzt vorheriges Archivieren voraus. Wiederherstellung setzt das Projekt ins Archiv. Beide speichern die Inhalte weiterhin. |
| GET /projects/{p}/deleted-chapters | Eigentümer sieht IDs, Titel und Revisionen gelöschter Kapitel. |
| POST /projects/{p}/chapters/{c}/restore | Eigentümer sendet `base_revision, operation`. Stellt Kapitel und erhaltene Kommentar- und Verlaufsdaten unter derselben ID mit neuer Manuskriptrevision wieder her. |
| GET /projects/{p}/members, GET /projects/{p}/rights | Eigentümer sieht Mitglieder und explizite Kapitelrechte. |
| PUT /projects/{p}/successor | Eigentümer setzt ein bereits aktives Mitglied mit `account, confirmed: true` als Nachfolger ein. `account: null` nimmt die Ernennung zurück. |
| PATCH /projects/{p}/members/{a}, DELETE /projects/{p}/members/{a} | Rolle ändern oder Mitglied entfernen. |
| PUT /projects/{p}/members/{a}/default-right | Eigentümer setzt `level` für alle Kapitel ohne Einzelrecht. `null` wählt den Rollen-Höchstwert. Bestehende Einzelrechte haben Vorrang. |
| PUT /projects/{p}/chapters/{c}/rights/{a} | `level` setzt ein Recht oder `null` für Standard. |
| POST /projects/{p}/chapters | Eigentümer legt ein Kapitel mit `title, html?, goal?, intent?, id?` an. |
| PUT /projects/{p}/chapter-order | Eigentümer sendet `base_revision, chapters` mit der vollständigen Reihenfolge der aktiven Kapitel. |
| GET, PUT, DELETE /projects/{p}/chapters/{c} | Lesezugriff, bedingte Änderung oder Eigentümer-Löschung mit `base_revision` als Queryparameter. |
| POST /projects/{p}/sync | `generation?, known: {<chapter-id>: [revision, comments_revision]}`. Liefert `server, reset, lifecycle` und den sichtbaren Index inklusive `changed, remove`. Für Eigentümer zusätzlich `order_revision`. Bei veralteter Generation sind alle sichtbaren Kapitel als geändert markiert und `reset` ist gesetzt. |
| GET /projects/{p}/search?q=… | Suche in Titel und Manuskript der lesbaren Kapitel, maximal 50 Treffer. |

Die Schreibwerkstatt verwendet `POST /projects/{p}/sync?show_locked=true`. Der Index enthält dann zusätzlich `author`, `accent` und `locked_positions`. Letzteres enthält nur nullbasierte Positionen aktiver Kapitel ohne Leserecht. `chapters[].position` bezieht sich bei dieser Option auf dieselbe vollständige Reihenfolge. Platzhalter enthalten keine Kapitel-IDs, Titel, Revisionen oder Manuskripte. Die Option ändert keine Berechtigung und lässt die Standardantwort älterer Clients unverändert.
| GET /projects/{p}/chapters/{c}/history?revision=… | Historienindex oder eine konkrete Fassung, mit Bearbeitungsrecht. |
| POST /projects/{p}/chapters/{c}/history/{revision}/restore | `base_revision, operation`. Kopiert die Fassung als neue Revision. |
| GET /projects/{p}/chapters/{c}/conflicts?after=… | Eigene Konfliktfassungen, nach ID sortiert, bis zu 20 pro Aufruf. |
| DELETE /projects/{p}/chapters/{c}/conflicts/{id} | Eigene Konfliktfassung nach ausdrücklichem Verwerfen entfernen. |
| GET, POST /projects/{p}/chapters/{c}/presence | Aktive Bearbeiter einsehen oder bei Bearbeitung eigenes Signal für 60 s setzen. |

Beispiel für einen bedingten Kapitel-PUT:

```json
{
  "base_revision": 5,
  "operation": "66fe9cb2-6d51-49d5-a41e-88200847518a",
  "title": "Kapitel 3",
  "html": "<p>Synthetischer Text.</p>",
  "goal": 1500,
  "intent": "Beispiel"
}
```

Der Server liefert `200 {"revision":6}` oder `409 {"code":"revision_conflict","revision":6,"conflict":"…"}`. Dieselbe Operations-ID und Nutzlast liefern dasselbe gespeicherte Ergebnis für mindestens 30 Tage bei täglicher Datenpflege. Eine abweichende Nutzlast mit derselben ID liefert `409 operation_reused`. Die Rollenprüfung erfolgt vor der Wiederholung.

## Kommentare, Storyboard und Materialien

| Methode und Pfad | Verhalten |
|---|---|
| GET /projects/{p}/chapters/{c}/comments | Kommentarrevision und Zeilen einschließlich Autor, Anzeigename, UTC-Erstellzeit, Eltern-ID, Revision und Löschstatus. |
| POST /projects/{p}/chapters/{c}/comments | `id, body, quote?, color?, resolved?, parent?`. Der Server ergänzt den Autor. Eltern sind Top-Level-Kommentare desselben Kapitels. |
| PUT, DELETE /projects/{p}/chapters/{c}/comments/{id} | Eigene Kommentare oder Moderation mit passender `base_revision`. Für DELETE steht die Revision in der Query. |
| GET, PUT /projects/{p}/board | Sichtbare Notizen und Verbindungen. Eigentümer schreibt einen vollständigen Stand mit `base_revision, notes, links`. Bereits gespeicherte Verweise auf gelöschte Kapitel bleiben bei Änderungen einer Notiz erhalten. Entfernt ein Aufruf einen solchen Verweis, antwortet der Server mit `409 board_deleted_reference`. Um die Zuordnung zu ändern, das Kapitel erst wiederherstellen. |
| GET /projects/{p}/materials | Liste der für das Konto sichtbaren Materialmetadaten. |
| GET /projects/{p}/materials/{id} | Binärdatei mit Download-Header. |
| PUT /projects/{p}/materials/{id} | Eigentümer sendet Binärdaten und `X-Material-Name`. Neue Datei ohne `base_revision`. Ersatz mit `?base_revision=N`. Inhalt und Metadaten der alten Revision bleiben geschützt erhalten. Die Kapitelzuordnung bleibt bestehen. |
| DELETE /projects/{p}/materials/{id}?base_revision=N | Bedingte Löschung durch Eigentümer. Aus Listen und Exporten ausgeblendet. |
| GET /projects/{p}/materials/{id}/revisions, GET /projects/{p}/materials/{id}/revisions/{n} | Nur Eigentümer. Metadaten einschließlich `content_revision` und Binärdaten der erhaltenen Fassungen, auch für gelöschtes Material. |
| PUT /projects/{p}/materials/{id}/scope | Eigentümer sendet `chapters`. Leere Liste hält Material beim Eigentümer. |
| POST /projects/import | SCRPT als Rohdaten und UUID in `Idempotency-Key`. Ergebnis `id`; erneute Übertragung desselben Pakets mit gleichem Schlüssel ist idempotent. |
| GET /projects/{p}/export.scrpt | SCRPT-ZIP mit lesbaren Kapiteln, deren Kommentaren, passenden Storyboard-Notizen und freigegebenen Dateien. |

Der Server verarbeitet Archive über temporäre Dateien und lädt je Vorgang höchstens einen Anhang auf einmal in den Arbeitsspeicher. Manifest, Einzeldatei, ZIP-Verzeichnis und Summe der entpackten Inhalte sind begrenzt. Der Import prüft den Typ der Listen, die Gültigkeit von Zahlenwerten und das gemeinsame Limit von 1.000 Kommentaren und Antworten pro Kapitel. Ein erfolgreicher Export liegt auch innerhalb der Importgrenzen. Hat eine Notiz einen gelöschten Kapitelverweis, bleibt ihr Inhalt samt Verbindungen im Eigentümerexport. Alle Kapitelbindungen dieser Notiz werden für den Export entfernt und die Notiz bleibt nach dem Import privat. Sind keine Kapitel sichtbar, liefert der Server `409 no_visible_chapters`.

`400` meldet ungültige Verweise oder Einladungen, `401` ungültige Sitzungen, `403` zu geringe Berechtigungen und `404` nicht sichtbare Ressourcen. `409` steht für Konflikte oder Archivstatus, `428` für einen fehlenden Generationsnachweis, `413` für Größenlimits, `415` für unzulässiges Material, `422` für ungültige Eingaben, `429` für Raten- oder Mengenlimits, `503` für vorübergehende Auslastung und `507` für das Speicherkontingent. Für `503` und Netzwerkabbrüche exponentiell mit Jitter erneut versuchen. Fehlerantworten enthalten keine Originaleingaben. Bei verlorener Antwort auf Einladungsannahme lässt sich die Mitgliedschaft mit GET /projects bestätigen.
