# Scripter 1.7.2

Lokale Schreib-App für Romanprojekte unter Windows, macOS, Linux und Android. Installationspakete für Debian/Ubuntu (DEB), Fedora/Nobara (RPM) und Android (APK) sowie portable Desktop-Pakete stehen unter [Releases](https://github.com/MartialsArt82/Scripter/releases).

Die Oberflächensprache lässt sich in den Einstellungen auf Deutsch, Englisch, Französisch, Spanisch oder Portugiesisch umstellen. Rechtschreibprüfung und Wortschatz verwenden weiterhin ihre eigenen Sprachauswahlen.

**English below**

Scripter is a local writing app for Windows, macOS, Linux and Android. [Releases](https://github.com/MartialsArt82/Scripter/releases) provide the Debian/Ubuntu DEB, Fedora/Nobara RPM, Android APK and portable desktop downloads. The interface language is available in German, English, French, Spanish and Portuguese.

## Starten aus dem Quellcode

Voraussetzungen sind Node.js 22.12 oder neuer und npm. Electron lädt seine Laufzeit beim ersten Start bei Bedarf nach.

```sh
npm ci
npm start
```

Die Synonymdatenbank ist im Quellcodearchiv enthalten. Sie lässt sich mit `python3 tools/fetch-thesauri.py` aus den MyThes-Datenquellen neu erzeugen. Für Konvertierungen beim Start aus dem Quellcode muss Pandoc über PATH oder den absoluten Pfad in `ROMAN_PANDOC` verfügbar sein.

Unter Linux benötigt der Kapiteldruck aus dem Quellcode das GTK- und Poppler-Hilfsprogramm. Mit den Entwicklungspaketen für GTK 3 und Poppler GLib lässt es sich über `bash tools/build-linux-print.sh build/scripter-print` bauen. Die Linux-Pakete enthalten es bereits.

## Optionale Online-Projekte · Phase 2

Unter [Actions → Scripter Phase 3](https://github.com/MartialsArt82/Scripter/actions/workflows/scripter-phase3.yml?query=branch%3Acodex%2Fserver-sync-phase2) findest du das Fedora-/Nobara-RPM für x86_64. Öffne den neuesten Lauf mit erfolgreichem RPM-Build und lade unter **Artifacts** das ZIP **Scripter-Online-Fedora-Nobara-x86_64** herunter. Melde dich dafür bei GitHub an. Entpacke das ZIP und führe im entpackten Ordner `sha256sum -c SHA256SUMS.txt` und anschließend `sudo dnf install ./scripter-*-*.x86_64.rpm` aus. Das Paket aktualisiert eine vorhandene Scripter-Installation. GitHub bewahrt den Download 90 Tage auf.

Für Android lade unter **Artifacts** das ZIP **Scripter-Online-Android** aus einem Lauf mit signiertem APK herunter. Entpacke es und öffne die enthaltene APK auf dem Android-Gerät. Das Paket verwendet das Scripter-Zertifikat der bisherigen Releases. Bei einem regulären Update bleiben lokale Projekte erhalten.

Öffne **Online-Projekte** im Projektmenü oder melde dich unter **Kapitel hinzufügen** an. Beim Öffnen eines Online-Projekts zeigt die Schreibwerkstatt eine Weltkugel am Projekt, die Online-Kapitel in der Seitenleiste und den Synchronisationsstand oben rechts. Die Serveradresse ist auf `https://scripter.pwserver.ipv64.de` vorbelegt und lässt sich vor der Anmeldung ändern.

- **Konto:** Für die freie Registrierung gibst du E-Mail-Adresse, Anzeigenamen und zweimal dein Passwort ein. Gib zum Abschluss den achtstelligen Code aus der Registrierungsmail direkt in Scripter ein. Der Code ist einmalig und bis zu eine Stunde gültig. Für vergessene Passwörter führt der Reset-Link weiterhin zur Passwortvergabe im Browser. Projekteinladungen kannst du nach der Anmeldung in den Kontoeinstellungen annehmen. Bei bestehenden Installationen aktiviert der Serverbetreiber die freie Registrierung mit `SCRIPTER_PUBLIC_REGISTRATION=true` und eingerichtetem SMTP.
- **Projekte:** Lege ein Online-Projekt an oder lade eine bestehende SCRPT-Datei hoch. Der Upload erzeugt eine getrennte Online-Kopie. Eine heruntergeladene SCRPT-Datei lässt sich über **Projekt öffnen** wieder lokal bearbeiten.
- **Zusammenarbeit:** Eigentümer finden die Projektverwaltung und Kapitelrechte direkt unter der Kapitelliste. Kapitel mit Leserecht ohne Bearbeitungsrecht sind ausgegraut und lassen sich öffnen. Ein aktueller Server zeigt für gesperrte Kapitel nur neutrale, nicht anklickbare Platzhalter. Storyboard, Materialien und Versionshistorie folgen den Serverrechten.
- **Eigentumsnachfolge:** Unter **Projektverwaltung → Mitglieder** lässt sich ein Mitglied als weiterer Eigentümer ernennen. Es übernimmt bei Löschung des bisherigen Eigentümerkontos das Online-Projekt mit allen Rechten. Bis dahin gelten seine bisherigen Rechte. Ohne Ernennung wird das Projekt beim Löschen des Eigentümerkontos dauerhaft entfernt und ist für alle Mitglieder unzugänglich.
- **Einladungen per E-Mail:** Unter **Projektverwaltung → Einladungen** wählst du die Rolle und gibst die Zieladresse an. Mit eingerichtetem SMTP verschickt der Server den Link. **In Scripter öffnen** öffnet die Annahme der Einladung oder zuerst die Registrierung mit der gebundenen Adresse. Nach der ausdrücklichen Annahme öffnet Scripter das Projekt. Der Code lässt sich auch manuell in Scripter einfügen. Die Rolle **Weiterer Eigentümer** in einer Einladung erfordert eine Bestätigung und wird erst bei Annahme vorgemerkt.
- **Online-Konto löschen:** In den Kontoeinstellungen zeigt **Konto löschen** vor der Bestätigung, welche Projekte gelöscht oder übertragen werden. Das aktuelle Passwort ist erforderlich. Lokale SCRPT-Dateien bleiben erhalten. Die Anleitung für Serveradmins steht in [Installation](server/docs/INSTALLATION.md).
- **Offline:** Bereits geladene Kapitel bleiben auf dem Gerät verfügbar. Der Editor speichert Änderungen zuerst als lokalen Entwurf und synchronisiert zwischen Bearbeitungsschritten automatisch. **Synchronisieren** oder **Strg+S** beziehungsweise **⌘S** stößt den Abgleich sofort an. Unter **Entwürfe und Konflikte** kannst du lokale und aktuelle Serverfassungen vergleichen und eine Änderung bewusst neu vorbereiten.

Die lokale Schreibwerkstatt bietet weiterhin Diktat, Wörterbuch, ausführlichen Buchsatz und die bisherigen Exportformate. Online-Projekte lassen sich als SCRPT herunterladen. Online-Cache und Entwürfe liegen im privaten App-Profil des Geräts. Geänderte Rechte gelten bei neuen Serveranfragen. Bereits heruntergeladene Fassungen können Geräte offline behalten.

Die Backend-Tests stehen in [server/README.md](server/README.md). Die Client-Tests für Entwürfe, Revisionen, Einladungen und den Electron-Sitzungsspeicher laufen mit `node --test tools/test-online.cjs`.

## Portable Pakete erstellen

**Nach Updates suchen** prüft beim Start sowie auf Wunsch die jüngste offizielle Version unter [GitHub Releases](https://github.com/MartialsArt82/Scripter/releases). Die Schaltfläche **Jetzt aktualisieren** öffnet das passende Paket oder die Release-Seite. Linux-Nutzer wählen dort RPM, DEB oder das portable Paket für ihre Distribution. Der Versionsvergleich ignoriert Downloads aus Entwicklungsbranches. Der Raspberry Pi kann veröffentlichte Pakete zusätzlich auf dem USB-Speicher spiegeln. Die App verwendet GitHub als Quelle.

`tools/pack.cjs` sammelt die App-Dateien und die installierten JavaScript-Laufzeitabhängigkeiten in einem Electron-ASAR. Browser- und Pandoc-Archive stammen aus den offiziellen Veröffentlichungen. Das Python-Skript entpackt die Plattformarchive, ergänzt die App und signiert die macOS-Variante auf macOS ad hoc. Entpackte Arbeitsdateien bleiben im Build-Ordner.

```sh
npm run pack -- /absoluter/build-ordner
python3 tools/package.py linux-x64 /absoluter/build-ordner /absoluter/runtime-ordner /absoluter/ausgabeordner
```

Benötigt werden im Runtime-Ordner die Plattformarchive `<ziel>.zip` für Electron 45.8.2 und `<ziel>-pandoc.zip` beziehungsweise `linux-x64-pandoc.tar.gz` für Pandoc 3.14, außerdem `pandoc-COPYING.md`. Für macOS werden `codesign` und `ditto` auf einem Mac verwendet. Weitere Ziele sind `win32-x64`, `darwin-arm64` und `darwin-x64`.

## GitHub-Release

Der Workflow auf `codex/scripter-print-style` baut vier portable Pakete, das Fedora/Nobara-RPM, das Debian-Paket und die Android-App. Nach der APK-Signaturprüfung und dem Abgleich der SHA-256-Prüfsummen veröffentlicht er die Dateien unter **Assets**.

`bash tools/release-build.sh /absoluter/ausgabeordner` führt denselben Build unter Linux x64 mit `rpmbuild`, `rpm`, `desktop-file-validate`, `dpkg-deb`, JDK 17 und Android SDK 35 sowie den Entwicklungspaketen für GTK 3 und Poppler GLib aus. Der separate macOS-Job erzeugt die beiden Mac-ZIPs mit `tools/release-macos.sh`. Der Linux-Release-Build erwartet sie im Ausgabeordner.

## Android-Paket bauen

Benötigt werden Node.js, JDK 17, die SDK-Plattform `android-35` und die Build-Tools `35.0.0`. Setze `ANDROID_HOME` auf den SDK-Ordner.

```sh
ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm ci
bash tools/android-build.sh /pfad/zu/Scripter-unsigned.apk
```

Zum Signieren dient `tools/android-sign.sh` mit einem PKCS#12-Keystore (Alias `scripter`) und den Umgebungsvariablen `SCRIPTER_ANDROID_KEYSTORE` und `SCRIPTER_ANDROID_KEY_PASSWORD`. Der Release-Workflow akzeptiert die Actions-Secrets `SCRIPTER_ANDROID_KEYSTORE_B64` und `SCRIPTER_ANDROID_KEY_PASSWORD` oder eine bereits lokal signierte APK aus `codex/scripter-apk-<version>`. Vor Veröffentlichung prüft er das Zertifikat und vergleicht den APK-Inhalt mit dem frischen Quellcode-Build. Für Updates muss dasselbe Zertifikat verwendet werden.

Android verwendet den System-Dateidialog für Material, Projektdateien und Exporte. PDF läuft über den Android-Druckdialog. Buchsatz mit animierter Doppelseite, Transkripte aus Audio- und Videodateien und die erweiterten Exportformate sind Desktop-Funktionen.

## Projektdaten

Eine `.scrpt`-Datei ist ein ZIP-Container mit `roman.json` und den Anhängen unter `Material/`. Das Manuskript verwendet formatiertes HTML. Desktop-Projekte werden standardmäßig als `.scrpt` angelegt. Scripter speichert zuerst im lokalen Arbeitsordner und ersetzt das Paket nach erfolgreichem Schreiben. Wenn eine andere Anwendung oder der Cloud-Dienst das Paket geändert hat, kannst du deinen Arbeitsstand als separate Datei sichern.

Vorhandene Projekte lassen sich über `roman.json` oder eine ältere Scripter-ZIP-Sicherung öffnen. Mit **Als .scrpt speichern …** kannst du sie umwandeln. Android speichert das Arbeitsprojekt lokal in der App. Zum Übertragen exportierst du über denselben Menüpunkt eine neue `.scrpt`-Datei und importierst sie auf dem anderen Gerät.

Kommentare werden zusammen mit ihren farbigen Markierungen, Antworten und Erledigt-Status gespeichert. Buch- und Manuskriptexporte enthalten den Text ohne Kommentarmarkierungen.

Die Bedienung, Installation der Spracherkennung, optionalen Systemprogramme und Exportgrenzen stehen in `hilfe.html` und `STARTEN.txt`.

## Quellen und Lizenzen

Die Grafiken für die Unterstützungsschaltfläche stammen aus den [offiziellen Ko-fi-Markenressourcen](https://more.ko-fi.com/brand-assets).

Die Datenbank ist ein abgeleiteter SQLite-Suchindex aus LibreOffice MyThes. Die Datenquellen und Lizenzen liegen in `data/licenses`. Rechtschreibwörterbücher und Bibliotheken enthalten ihre eigenen Lizenztexte in ihren npm-Paketen. Schrift- und Icon-Lizenzen liegen in `fonts` und `icons`. Der mit den ausführbaren Paketen ausgelieferte Pandoc-Build ist GPL-lizenziert. Der vollständige zugehörige Quellcode ist im GitHub-Release verfügbar: https://github.com/jgm/pandoc/tree/3.14
