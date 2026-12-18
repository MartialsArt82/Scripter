# Scripter Sync · Phase 1.1

FastAPI-Dienst für optionale Scripter-Onlineprojekte. Dieses Paket enthält die API, Datenbankmigrationen, das Serverpaket und synthetische Tests.

- [Architektur, Datenmodell, Rechte und Migration](docs/ARCHITEKTUR.md)
- [API-Vertrag für Phase 2](docs/API.md)
- [Installation auf Debian 13 mit Node64 und PROXY64](docs/INSTALLATION.md)
- [Sicherheitsmodell und Betriebsgrenzen](docs/SICHERHEIT.md)
- [Prüfprotokoll und Entscheidungen](docs/PRUEFUNGEN.md)

## Lokal prüfen

Im Verzeichnis `server/` die Python-Abhängigkeiten installieren. Der SCRPT-Rundlauf benötigt zusätzlich Node.js und die Client-Abhängigkeiten aus dem übergeordneten Projektverzeichnis.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

Der Dienst liefert das JSON-Schema unter `/openapi.json`. Für einen lokalen Funktionstest eine eigene temporäre Datenbank verwenden.

```sh
SCRIPTER_DATA=./state .venv/bin/uvicorn scripter_server.app:create_app --factory \
  --host 127.0.0.1 --port 18081 --no-access-log --no-proxy-headers
```

Die Tests verwenden `example.com`, Testpasswörter, ein temporäres SQLite-Verzeichnis und einen SMTP-Ersatz. Der Browser-Fallback unter `/account` unterstützt Einladungen, Bestätigung und Passwort-Reset. Für TLS, SMTP und Standalone-Betrieb gilt die Installationsanleitung.
