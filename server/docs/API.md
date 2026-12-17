# API-Vertrag v1

Basis `https://scripter.pwserver.ipv64.de/v1`. JSON verwendet UTF-8. IDs sind kleingeschriebene UUIDs und Zeiten UTC-Unixsekunden. Geschützte Aufrufe verwenden `Authorization: Bearer <opaque-token>`. Linktoken gehen ausschließlich im JSON-Body an die API. `GET /openapi.json` liefert die genauen Eingabetypen. `GET /healthz` prüft die Datenbankverbindung und liefert nur einen Status.

## Konto und Einladungen

| Methode und Pfad relativ zu /v1 | Felder und Ergebnis |
|---|---|
| POST /auth/register | `email, name, password, invitation?`. Standardmäßig Einladung erforderlich. `202` und SMTP-Verifizierungslink. |
| POST /auth/verify, POST /auth/verify/request | `token` bestätigen oder mit `email` erneut senden. |
| POST /auth/login | `email, password`. Ergebnis `token, expires, id, name`. |
| GET /auth/me | Eigene `id, email, name`. |
| POST /auth/password | `current, password`. Widerruft alle Sitzungen. |
| POST /auth/reset/request, POST /auth/reset | `email` anfordern, `token, password` einlösen. Widerruft alle Sitzungen. |
| POST /auth/logout, POST /auth/logout/all | Aktuelle oder alle Sitzungen widerrufen. |
| POST /projects/{p}/invites | Eigentümer setzt `role, email?, ttl_hours?, uses?, initial_access?`. Ergebnis `id, expires, link`. Standard 72 h und einmalig. |
| GET /projects/{p}/invites, DELETE /projects/{p}/invites/{id} | Eigentümer listet offene Einladungen oder widerruft eine. Der Link wird nur beim Erstellen ausgegeben. |
| POST /projects/{p}/invites/{id}/rotate | Eigentümer erzeugt einen kopierbaren Ersatzlink. Der frühere Link verliert seine Gültigkeit. |
| POST /invites/accept | `token`, nach Anmeldung und E-Mail-Verifizierung. Erst die atomare Annahme erzeugt die Mitgliedschaft. |

Registrierte Personen können die ursprüngliche Einladung nach E-Mail-Verifizierung öffnen. Browser-Fallback `/account#invite=…` akzeptiert auch manuell eingegebene Codes. Ein Projektlink kann die Registrierung ermöglichen, sein Einlösen für das Projekt erfordert jedoch eine explizite Annahme. Der Browser widerruft seine temporäre Sitzung nach der Annahme.

## Projekte, Kapitel und Berechtigungen

| Methode und Pfad | Verhalten |
|---|---|
| GET /projects, POST /projects | Sichtbare Projektliste mit Rolle. Erstellen mit `title, author?`. |
| GET /projects/{p}/members, GET /projects/{p}/rights | Eigentümer sieht Mitglieder und explizite Kapitelrechte. |
| PATCH /projects/{p}/members/{a}, DELETE /projects/{p}/members/{a} | Rolle ändern oder Mitglied entfernen. |
| PUT /projects/{p}/chapters/{c}/rights/{a} | `level` setzt ein Recht oder `null` für Standard. |
| POST /projects/{p}/chapters | Eigentümer legt ein Kapitel mit `title, html?, goal?, intent?, id?` an. |
| PUT /projects/{p}/chapter-order | Eigentümer sendet `base_revision, chapters` mit der vollständigen Reihenfolge der aktiven Kapitel. |
| GET, PUT, DELETE /projects/{p}/chapters/{c} | Lesezugriff, bedingte Änderung oder Eigentümer-Löschung mit `base_revision` als Queryparameter. |
| POST /projects/{p}/sync | `known: {<chapter-id>: [revision, comments_revision]}`. Liefert den sichtbaren Index inklusive `changed, remove` und für Eigentümer `order_revision`. |
| GET /projects/{p}/search?q=… | Suche in Titel und Manuskript der lesbaren Kapitel, maximal 50 Treffer. |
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
| GET, PUT /projects/{p}/board | Sichtbare Notizen und Verbindungen. Eigentümer schreibt einen vollständigen Stand mit `base_revision, notes, links`. |
| GET /projects/{p}/materials | Liste der für das Konto sichtbaren Materialmetadaten. |
| GET /projects/{p}/materials/{id} | Binärdatei mit Download-Header. |
| PUT /projects/{p}/materials/{id} | Eigentümer sendet Binärdaten und `X-Material-Name`. Stabile ID und identische Nutzlast machen den Retry sicher. |
| PUT /projects/{p}/materials/{id}/scope | Eigentümer sendet `chapters`. Leere Liste hält Material beim Eigentümer. |
| POST /projects/import | SCRPT als Rohdaten und UUID in `Idempotency-Key`. Ergebnis `id`; erneute Übertragung desselben Pakets mit gleichem Schlüssel ist idempotent. |
| GET /projects/{p}/export.scrpt | SCRPT-ZIP mit lesbaren Kapiteln, deren Kommentaren, passenden Storyboard-Notizen und freigegebenen Dateien. |

`400` meldet ungültige Verweise oder Einladungen, `401` ungültige Sitzungen, `403` zu geringe Berechtigungen und `404` nicht sichtbare Ressourcen. `409` steht für Konflikte, `413` für Größenlimits, `415` für unzulässiges Material, `422` für ungültige Eingaben, `429` für Raten- oder Mengenlimits, `503` für vorübergehende Auslastung und `507` für das Speicherkontingent. Für `503` und Netzwerkabbrüche exponentiell mit Jitter erneut versuchen. Fehlerantworten enthalten keine Originaleingaben. Bei verlorener Antwort auf Einladungsannahme lässt sich die Mitgliedschaft mit GET /projects bestätigen.
