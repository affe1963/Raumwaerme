# S4Y Installationsassistent 0.2.1

Für einen bereits über diesen Branch installierten Assistenten: vollständiges HA-Backup inklusive App-Daten erstellen, App-Store neu einlesen, Update auf 0.2.1 prüfen und neu bauen. Nicht deinstallieren. Neue Berechtigung homeassistant_api; App nur während der Wartung starten.

# S4Y Installationsassistent 0.2.1 · Labor 02

Lokale HA-App für Raumwärme und S4Y Favoriten. Noch keine Freigabe für Haralds Pi. Das ZIP enthält den Assistenten und Tests. Es ist kein Programmpaket für den alten Assistenten.

## Erster Wechsel im Testsystem

1. Vollständige Sicherung einschließlich App-Daten anlegen. Den bisherigen lokalen App-Ordner sichern. Bei offener Wiederherstellung diese zuerst mit dem alten Assistenten klären.
2. Den Inhalt von installer/ in den bisherigen lokalen App-Ordner übernehmen, sodass config.yaml unmittelbar darin liegt. Keine zweite App mit demselben Slug anlegen. Die interne Kennung raumwaerme_installer bleibt für vorhandene App-Daten erhalten. App-Store neu einlesen, Update auf 0.2.1 prüfen und neu bauen. Nicht deinstallieren. Neue Berechtigung homeassistant_api ermöglicht weitreichenden Zugriff. Nur in vertrauenswürdiger Umgebung und nur während der Wartung starten.
3. Als Administrator über Ingress öffnen. Jeweils ein vertrauenswürdiges Original-ZIP auswählen. Paket prüfen, SHA-256 mit separat erhaltenem Wert vergleichen, Änderungen und Moduladresse überprüfen. Erst dann Installieren / aktualisieren bestätigen. Der SHA-Vergleich erfolgt durch den Anwender. Kein Signaturtest. Hochgeladener Code kann nach einer Installation mit hohen Rechten laufen.
4. Bei Änderungen der Integration die HA-Konfiguration prüfen und bei Bedarf separat neu starten. Auch ein erstmals angelegtes www benötigt ggf. einen Neustart. Anschließend Dashboard vollständig neu laden. Bereits laufendes JavaScript bleibt bis zum Neuladen im Browser aktiv.
5. Die beiden Rücksetztasten betreffen jeweils die letzte Änderung des gewählten Pakets. Bei einer Erstinstallation entfallen dabei neu angelegte Dateien und vom Assistenten erzeugte Registrierungen. Ein altes 0.1.2-Journal enthält nur Dateien. Bei offener Wiederherstellung keinen Neustart von Core auslösen. Erst Verbindung und Konflikte prüfen. Bei verlorener Antwort auf das Anlegen ohne gesicherte ID den Eintrag manuell abgleichen. Keine fremden Einträge automatisch löschen. Sicherungen verbleiben im App-Datenordner und brauchen Speicherplatz.

## Umfang

Automatisch verwaltete Dashboard-Module im HA-Speichermodus sind /local/s4y-favoriten.js und /local/raumwaerme.js. Die App liest bei Prüfung und Bestätigung die Ressourcenliste. Sie legt fehlende Einträge an, aktualisiert vorhandene per ID und liest zur Kontrolle erneut. Identische Pakete können die Registrierung reparieren. H04 verwendet die eigene Versionsadresse der Integration. Sonst erhält das Modul die ersten 16 Hexzeichen seines SHA-256 als v-Parameter. Neuere Hotfixes mit gleicher Manifestversion anhand der Prüfsumme auswählen, da sich ihre Reihenfolge aus dev23 allein nicht ergibt.

Die Favoriten benötigen bei dieser Einbindung zuerst ein geöffnetes Dashboard. Für den direkten Einstieg in Einstellungen verwendet die bisherige manuelle Variante frontend.extra_module_url. Nicht parallel nutzen. Wörtliche Pfadverweise in configuration.yaml blockieren die Installation vorsorglich. Ausgelagerte YAML-Dateien, Aliasse und fremde Lader selbst prüfen. YAML-Verwaltung wird nicht automatisiert. Keine direkte Änderung an .storage oder YAML-Konfiguration. Der Assistent lädt keine Updates aus dem Internet. Er schaltet keine Geräte und startet HA nicht neu.

## Prüfumfang und Grenzen

Linux, Python und websockets 16.0. Aus dem entpackten Hauptordner ausführen.

    python -m unittest discover -s tests -v
    node tests/ui.cjs
    PYTHONPATH=. python tests/real_zip.py /pfad/Raumwaerme_Dev023_Heizzeiten_H04.zip /pfad/S4Y_Favoriten_0.1.0.zip

Die beiden externen Originalpakete werden im Skript über volle SHA-256 geprüft. Nur temporäre Testverzeichnisse, simulierte Ressourcen, lokaler HTTP- und WebSocket-Testserver. Node prüft die UI-Logik mit simuliertem DOM. Offener optionaler Test mit Playwright und Chromium über PYTHONPATH=. python tests/ui.py. Hier fehlte die Chromium-Binärdatei. Docker-Build, Supervisor-Berechtigungen, tatsächliche HA-Ressourcenbefehle, Migration von 0.1.2, Browser-Cache, Tablet und Fehler bei gleichzeitigem externem Bearbeiten bleiben im Zielsystem zu prüfen. HA und Dateisystem bieten keine gemeinsame atomare Transaktion. Während der Installation keine parallelen Änderungen vornehmen.

## Grundlagen

- Projektquelle Raumwärme-Installer 0.1.2, S4Y Favoriten 0.1.0 und Raumwärme H04. Die Original-ZIPs bleiben getrennt.
- https://developers.home-assistant.io/docs/apps/communication/ (Supervisor-WebSocket und Token)
- https://developers.home-assistant.io/docs/api/websocket/ (Authentifizierung und Antworten)
- https://www.home-assistant.io/dashboards/dashboards/ (Dashboard-Ressourcen)
- https://www.home-assistant.io/integrations/frontend/ (extra_module_url)
- https://github.com/homeassistant-ai/ha-mcp/blob/master/src/ha_mcp/tools/tools_resources.py (Vergleich der Ressourcenbefehle, Fremdprojekt)

## Korrektur vom 31.12.2026

Ausgangsarchiv 0.2.0 Labor01 SHA256 b4eedbcf4e432d3381032b7c57fc09ee9f16cf104d54edbd311c13121e7c6313. Doti-Bericht S4Y_Installationsassistent_0.2.0_Labor01-doti-Pruefung.zip SHA256 1e77a3cbb6cb2627bffd7871d1371f5834d4bc75e6c0c8d77f1c47c399c6389b. Leere Listen im YAML-Modus waren nicht unterscheidbar. Vor jedem Registerlesen einschließlich erneuter Vorschau bei Bestätigung und Ressourcen-Rollback wird lovelace/info abgefragt. Ausschließlich resource_mode gleich storage zulässig. Keine YAML-Mutation. Fehlt das Feld auch im regulären Modus, bleibt die Aktion vorsorglich blockiert. Dies muss mit echtem Core noch geprüft werden. Keine atomare Sperre gegenüber parallelen externen Moduswechseln. 29 lokale Tests einschließlich simulierter Ausfälle und Moduswechsel, UI-Skript und beide Original-ZIPs mit Testregister. Die unabhängigen HA-Befunde zu 0.2.0 sind keine Freigabe für 0.2.1.
