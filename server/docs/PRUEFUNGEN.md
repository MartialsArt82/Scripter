# Prüfungen für Phase 1.1

`python -m pytest -vv` führt die automatisierten Tests aus. Der Desktop-SCRPT-Rundlauf benötigt Node.js und seine Abhängigkeiten aus dem Repository. Die Tests verwenden ausschließlich synthetische Daten, temporäre SQLite-Verzeichnisse und eine SMTP-Attrappe.

- Die 14 aus Phase 1 übernommenen Testfälle decken Registrierungs- und Sitzungsabläufe, Rechte und Projektion, Konflikte, Kommentare, Materialvalidierung, SCRPT-Rundlauf und Backup ab. Ihre Aufrufe berücksichtigen die geänderte Registrierung, Servergeneration und bewusste Kapitelvergabe. Der Restore-Fall prüft jetzt auch die administrative Freigabe.
- Zehn neue Regressionstests prüfen alte vorregistrierte Passwörter, Ablauf und Widerruf reservierter Einladungen, Restore mit Kontosperren und entfernten Mitgliedern, verspätete Offline-Änderungen, Schema-1-Restore auf eine Kopie, private Storyboard-Notizen, ZIP- und Materialgrenzen, begrenzte Rate-Tabellen, Projekt- und Kapitelzustände, neue Kapitelrechte und Materialhistorie.
- Vier weitere Regressionstests aus der Nachprüfung sichern fehlende Backup-Quellen, Snapshots mit abweichender Server-ID, Storyboard-Änderungen mit gelöschten Kapitelverweisen und fehlerhafte SCRPT-Listen ab. Der bestehende Restore-Test prüft zusätzlich Kontosperren und Mitgliedsentfernungen für Konten, die erst nach dem Snapshot angelegt wurden.
- Der Desktop-Node-Test läuft im x86-64-Durchlauf. Für den Backend-Durchlauf unter ARM64-Cortex-A53-Emulation wird Python 3.13 auf einer Debian-13-ARM64-Umgebung verwendet.
- Für eine spätere Betriebsfreigabe sind auf dem physischen Pi ein Lasttest mit SLAPP und Node64, ein Restore aus der vorgesehenen Sicherungskette, die tatsächliche Proxy-Route mit gültigem TLS und die SMTP-Zustellung zu prüfen. Desktop- und Android-Synchronisation, Geräte-Caches und das automatische Konflikt-UI gehören zur späteren Integration.

## Phase 3

- Die Desktop-Matrix startet Electron 45.8.2 unter Linux x64, Windows x64, macOS Apple Silicon und macOS Intel. Die Tests bauen das ASAR, öffnen die lokale Schreibwerkstatt und prüfen den Wechsel zur Online-Anmeldung und zurück.
- Der Docker-Rundlauf startet eine eigene Compose-Installation mit synthetischen Konten und Projekten. Die Sicherung läuft bei aktiver API. Geprüft werden Restore-Quarantäne, die Ablehnung alter Sitzungen und Generationen, die administrative Freigabe und der vollständige Inhalt einschließlich Versionshistorie, Kommentaren, Storyboard und Anhängen. Der Test prüft auch den vor dem Restore gesicherten jüngeren Stand.
- `npm audit` und `pip-audit` prüfen JavaScript- und Python-Abhängigkeiten. Aktualisiert wurden Electron, DOMPurify, esbuild, ASAR samt transitiven Abhängigkeiten und Pytest. Für den geprüften Stand meldeten beide Audits keine bekannten Schwachstellen. Die Prüfung deckt die aufgelösten Anwendungspakete ab. Ein Scan des gesamten Container-Betriebssystems ist davon getrennt.
- Der Workflow `scripter-phase3.yml` führt diese Tests und den Android-Emulatortest auf dem Entwicklungsbranch aus. Die Prüfungen verwenden GitHub-Runner und temporäre Daten.
