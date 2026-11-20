# havora-books – Buchhaltung (Haben), Testmodul

Modul `books` für Havora Workspace: Buchhaltung auf Basis von
[Haben](https://github.com/firsttris/haben) (AGPL-3.0). Haben bietet Rechnungen mit E-Rechnung
(ZUGFeRD, XRechnung), Belege, Bankabgleich (CSV, CAMT), doppelte Buchführung, EÜR, UStVA und
DATEV-Export.

> **Nur havora-testing.** Haben ist Beta (0.6), das Datenmodell ist nicht stabil und die
> Steuerlogik ist nicht unabhängig geprüft. Das Modul wird vorerst nicht released
> (Thorsten, 2026-11-10). Keine echten Buchhaltungsdaten, nichts an ELSTER senden.

## Sperre gegen stable

- `debian/control` setzt `XB-Havora-Channel: testing`. Im Binärpaket steht damit das Feld
  `Havora-Channel: testing` (`dpkg-deb -f havora-books_*.deb Havora-Channel`; `tests/ci.sh`
  prüft das).
- `freehold-ci` `publish/check.sh` bricht ab, wenn ein Paket mit diesem Feld in ein anderes
  Repository als `havora-testing` soll. Eine künftige Freigabe nach stable muss solche Pakete
  ebenso auslassen.
- Das Modul ist `tier: optional` und steht in keinem Metapaket (`havora-base`).

## Aufbau

| Teil | Inhalt |
|---|---|
| Dienstnutzer | `hv-books`, Datasets `books` (Home) und `books/belege` (recordsize 1M) |
| Container | `havora-books-haben` (Image `registry.havora-it.de/havora-books/haben:0.6`), rootless, read-only, ohne Capabilities, Healthcheck mit `Notify=healthy`, `HealthOnFailure=kill`, `MemoryHigh=640M`/`MemoryMax=768M` |
| Datenbank | `books` im gemeinsamen PostgreSQL (havora-postgres) über 169.254.1.3; Rolle ohne Superuser, Eigentümerin der Datenbank. Lokal geprüft mit PostgreSQL 18.6: alle 190 Migrationen und die E2E-Tests von Haben laufen so |
| Anmeldung | nur SSO (`OIDC_ONLY=true`) über Authelia, Client `books`. Rolle aus genau einer AD-Gruppe: `books.access.owner_group` (Inhaber, Standard `havora-books-owners`) bzw. `books.access.tax_advisor_group` (Steuerberatung, lesend, Standard `havora-books-taxadvisors`) |
| Caddy | `books.<domain>` → `127.0.0.1:8235`. Haben (Nitro node-server) kann keinen Unix-Socket, daher TCP (Ausnahme nach ADR 0037) |
| Erreichbarkeit | `exposure` `books.web`, Klasse `optional`, Standard intern (ADR 0042, havora-core ≥ 0.109.0) |
| Status | `bin/status`: Container aktiv, Anmeldeseite antwortet, SSO-Modus |
| Backup | Dataset `books/belege` (Belegdateien) und die Datenbank `books` (Dataset `db/data` von havora-postgres) per ZFS-Snapshot und zsync. Das restic-Backup von Haben bleibt aus. `books_encryption_key` (HABEN_ENCRYPTION_KEY) gehört in die Schlüsselsicherung: ohne ihn sind ELSTER-Zertifikat, Mail- und Bankzugänge nach einer Wiederherstellung unlesbar |

Bewusst aus: ERiC/ELSTER (nur Simulation), KI-Auslesung, automatischer Kontoabruf (Enable Banking).
Nach außen lädt Haben im Betrieb nur Umrechnungskurse (bundesfinanzministerium.de) und den
Basiszinssatz (api.statistiken.bundesbank.de); `books.scheduler: false` schaltet diese Jobs ab.

## Ausprobieren (Testserver mit havora-testing)

1. AD-Gruppen anlegen und sich zuordnen (genau eine Gruppe je Konto):
   `samba-tool group add havora-books-owners` und `samba-tool group addmembers havora-books-owners <konto>`
   (bzw. über SAMADCON).
2. `apt install havora-books` (zieht havora-core ≥ 0.109.0 aus havora-testing).
3. `havora module enable books` (legt Nutzer, Datasets, Datenbank, OIDC-Client und Caddy-Block an).
4. `havora status` zeigt „Havora Buchhaltung“. Aufruf `https://books.<domain>` über WireGuard bzw.
   im LAN; „Mit Havora-Anmeldung einrichten“. Die erste Anmeldung eines Inhabers richtet Haben ein.
5. Öffentlich (optional): `havora exposure set books.web public`.

## Entwicklung

```sh
sh tests/run-in-container.sh      # Lint, Tests, Paketbau, Installationstest in debian:trixie
```

Lizenz: AGPL-3.0-or-later (eigener Code); Haben selbst: AGPL-3.0-only.

## Zielgruppe und bestimmungsgemäße Verwendung

Havora Workspace ist eine Software für Unternehmen, Selbstständige und Organisationen (Unternehmer im Sinne von § 14 BGB). Sie ist dafür bestimmt, von fachkundigem Personal oder einem IT-Dienstleister auf einem eigenen Server installiert und betrieben zu werden, und ausschließlich für berufliche Zwecke gedacht. Ein Angebot an Verbraucher besteht nicht.

Der Quellcode in diesem Repository wird unentgeltlich unter der AGPL-3.0-or-later veröffentlicht, ohne Gewährleistung im Rahmen dieser Lizenz. Wer die Software aus diesem Repository selbst installiert und betreibt, tut das in eigener Verantwortung; Support, Updates und Betrieb sind nur Gegenstand eines gesonderten Vertrags mit Spille IT Solutions oder einem anderen Dienstleister.

Gesetzliche Ansprüche, die nicht ausgeschlossen werden können, bleiben unberührt.

### Intended use

Havora Workspace is intended for businesses, self-employed professionals and organisations, for professional use only, installed and operated by qualified staff or an IT service provider. It is not offered to consumers. The source code is published free of charge under AGPL-3.0-or-later without warranty as set out in that licence; self-installation from this repository is at your own responsibility. Mandatory statutory rights remain unaffected.
