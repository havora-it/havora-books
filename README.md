# havora-books – Buchhaltung (Haben), Testmodul

Modul `books` für Havora Workspace: Buchhaltung auf Basis von
[Haben](https://github.com/firsttris/haben) (AGPL-3.0). Haben bietet Rechnungen mit E-Rechnung
(ZUGFeRD, XRechnung), Belege, Bankabgleich (CSV, CAMT), doppelte Buchführung, EÜR, UStVA und
DATEV-Export.

> **Nur havora-testing.** Haben ist Beta (0.11), das Datenmodell ist nicht stabil und die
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
| Dienstnutzer | `hv-books`, Datasets `books` (Home), `books/belege` (recordsize 1M) und `books/archiv` (Prüfwerte, Dump der Datenbank) |
| Container | `havora-books-haben` (Image `registry.havora-it.de/havora-books/haben:0.11`), rootless, read-only, ohne Capabilities, Healthcheck mit `Notify=healthy`, `HealthOnFailure=kill`, `MemoryHigh=640M`/`MemoryMax=768M` |
| Datenbank | `books` im gemeinsamen PostgreSQL (havora-postgres) über 169.254.1.3, getrennte Rollen (ab 0.2.0): `books_runtime` für den Server (`DATABASE_URL`, kein Eigentum, keine Mitgliedschaft, nur CONNECT; Tabellenrechte vergibt Haben nach der Migration), `books` als Eigentümerin nur für Migrationen (`MIGRATION_DATABASE_URL`). Der Server kann die Sperr-Trigger damit nicht per `ALTER TABLE … DISABLE TRIGGER` abschalten |
| Anmeldung | nur SSO (`OIDC_ONLY=true`) über Authelia, Client `books`. Rolle aus genau einer AD-Gruppe: `books.access.owner_group` (Inhaber, Standard `havora-books-owners`) bzw. `books.access.tax_advisor_group` (Steuerberatung, lesend, Standard `havora-books-taxadvisors`) |
| Caddy | `books.<domain>` → `127.0.0.1:8235`. Haben (Nitro node-server) kann keinen Unix-Socket, daher TCP (Ausnahme nach ADR 0037) |
| Erreichbarkeit | `exposure` `books.web`, Klasse `optional`, Standard intern (ADR 0042, havora-core ≥ 0.109.0) |
| Status | `bin/status`: „Buchhaltung“ (Container aktiv, Anmeldeseite antwortet, SSO-Modus) und „Buchhaltung Prüfwert“ (s. u.) |
| Backup | Datasets `books/belege` (Belegdateien), `books/archiv` (täglicher Dump `datenbank/books.sql`) und die Datenbank `books` (Dataset `db/data` von havora-postgres) per ZFS-Snapshot und zsync. Aufbewahrung auf dem Ziel: `books.retention.replica_years` (Standard 10), einzurichten beim Betreiber des Backupservers. Das restic-Backup von Haben bleibt aus. `books_encryption_key` (HABEN_ENCRYPTION_KEY) gehört in die Schlüsselsicherung: ohne ihn sind ELSTER-Zertifikat, Mail- und Bankzugänge nach einer Wiederherstellung unlesbar |

Bewusst aus: ERiC/ELSTER (nur Simulation), KI-Auslesung, automatischer Kontoabruf (Enable Banking).
Nach außen lädt Haben im Betrieb nur Umrechnungskurse (bundesfinanzministerium.de) und den
Basiszinssatz (api.statistiken.bundesbank.de); `books.scheduler: false` schaltet diese Jobs ab.

## Prüfwert der Hash-Kette (ab 0.2.0)

Haben verkettet sein Änderungsprotokoll (`audit_log`, SHA-256) und versiegelt Festgeschriebenes. Wer die
Datenbank voll im Zugriff hat, kann die Kette neu berechnen; auffallen tut das nur gegen einen Prüfwert
(`Nr. <seq> · <hash>`), der außerhalb des Servers liegt. Haben selbst mailt ihn wöchentlich an die
Erinnerungsadresse; dieses Modul gibt ihn zusätzlich an konfigurierbare Ziele (Entscheidung Thorsten
2026-11-19, nichts fest auf einen Dienstleister verdrahtet):

| Ziel | Antwortdatei | Standard |
|---|---|---|
| Monitoring: Dienst „Havora Buchhaltung Prüfwert“ in `havora status --checkmk` mit Wert, `seq` und `age_hours`; wer die Local Checks einsammelt (z. B. Checkmk über cmk-push-agent), hat den Verlauf | `books.checkpoint.monitoring` | an |
| Replikationsziel: Zeile in `books/archiv/pruefwert.log`, bashclub-zsync überträgt sie mit; jeder Snapshot auf dem Ziel hält den Stand | `books.checkpoint.replication` | an |
| Mail an externe Adressen (wöchentlich bei Änderung, Abweichung sofort) | `books.checkpoint.mail_to`, `mail_interval_days` | aus (leer) |

`havora-books-checkpoint.timer` (stündlich) liest den Kopf (`audit_chain`) mit der Laufzeitrolle, prüft alle
bisher aufgezeichneten Werte gegen `audit_log.row_hash` und rechnet die Kette nach
(`haben_integrity_problems`). Eine Abweichung meldet der Dienst als CRIT, bis sie geklärt und mit
`havora books checkpoint ack` quittiert ist. Einen aufbewahrten Wert prüft
`havora books checkpoint verify "Nr. 123 · <hash>"` (wie „Prüfwert vergleichen“ in Haben).

Grenzen: Wer root auf dem Server hat, kann auch den lokalen Verlauf (`/var/lib/havora-books`) ändern;
dann hilft nur der Vergleich mit einem Wert von außen (Monitoring-Verlauf, Snapshot auf dem
Replikationsziel, Mail). Einen qualifizierten Zeitstempel (RFC 3161) gibt es noch nicht.

## Ausprobieren (Testserver mit havora-testing)

1. `apt install havora-books` (zieht havora-core ≥ 0.140.0 und havora-postgres ≥ 0.7.0 aus havora-testing).
2. `havora module enable books` (legt Nutzer, Datasets, Datenbank, OIDC-Client und Caddy-Block an).
3. Die AD-Gruppen aus `books.access` (Standard `havora-books-owners`, `havora-books-taxadvisors`) legt
   `havora-books-groups.timer` etwa eine Minute nach apply an (danach stündlich, ab 0.3.0); die Admins
   der Antwortdatei (`users` mit `admin: true`) kommen einmalig in die Inhaber-Gruppe. Weitere Inhaber
   bzw. die Steuerberatung per SAMADCON oder `samba-tool group addmembers <gruppe> <konto>` aufnehmen,
   genau eine Gruppe je Konto. Sofort statt nach einer Minute: `systemctl start havora-books-groups.service`.
   DNS-Pflege mit eingeschränktem deSEC-Token: Den neuen Namen `books.<domain>` darf der Pflege-Token
   nicht anlegen; `havora status` meldet das unter „DNS-Pflege“ (havora-core ≥ 0.164.0), dann einmal
   `havora dns set-token` mit dem Volltoken.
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

Eine Haftung ist ausgeschlossen, soweit dies gesetzlich zulässig ist; die zwingende gesetzliche Haftung, insbesondere nach dem Produkthaftungsgesetz, bleibt unberührt.

### Sicherheitsregeln

Der Betrieb setzt voraus, dass der Betreiber diese Regeln einhält:

- Betrieb nur mit eingerichteter und regelmäßig geprüfter Datensicherung.
- Automatische Updates und Snapshots nicht abschalten.
- Dienste nur bewusst nach außen freigeben.

Einzelheiten stehen im Handbuch für Administratoren unter „Sicherheitskonzept“ (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

### Sicherheitslücken melden

Vermutete Sicherheitslücken bitte vertraulich an security@havora-it.de melden, nicht als öffentliches Ticket. Ablauf und unterstützte Versionen stehen in [SECURITY.md](SECURITY.md).

### Intended use

Havora Workspace is intended for businesses, self-employed professionals and organisations, for professional use only, installed and operated by qualified staff or an IT service provider. It is not offered to consumers. The source code is published free of charge under AGPL-3.0-or-later without warranty as set out in that licence; self-installation from this repository is at your own responsibility. Liability is excluded to the extent permitted by law; mandatory statutory liability, in particular under product liability law, remains unaffected.

Security rules for operators: run the server only with a configured and regularly tested backup; do not disable automatic updates and snapshots; expose services to the internet only deliberately. Details: administrator handbook, “Security concept” (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

Please report suspected vulnerabilities privately to security@havora-it.de, not as a public issue; see [SECURITY.md](SECURITY.md).
