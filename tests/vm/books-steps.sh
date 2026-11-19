# Fragment für run-e2e.sh (an run-minimal.sh angehängt: sut, check,
# idempotent, failed, vmid, keep). Kein eigenes Skript.
# shellcheck shell=sh disable=SC2154,SC2034
bc() { sut "sh /root/e2e/books-checks.sh $*"; }
install="DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -qq -y"
echo "== Buchhaltung: havora-books 0.1.1 aus havora-testing"
check "Quelle havora-testing" sut "APT_PROXY=http://10.91.0.20:3142 sh /root/e2e/quelle.sh && apt-get update -qq"
check "havora-postgres und havora-books 0.1.1" sut "$install havora-postgres havora-books=0.1.1"
sut "dpkg-query -W 'havora-*'" | sed 's/^/       Stand: /'
check "AD-Gruppen havora-books-owners/-taxadvisors" sut "samba-tool group add havora-books-owners && samba-tool group add havora-books-taxadvisors"
check "havora module enable books (0.1.1)" sut "havora module enable books </dev/null"
check "Buchhaltung läuft (0.1.1), Rolle books Eigentümerin" bc alt
echo "== Umstieg auf das gebaute Paket"
check "apt install havora-books (neu)" sut "$install /root/e2e/books/*.deb"
check "havora apply" sut "havora apply"
check "Idempotenz" idempotent
check "Rollen: books_runtime ohne Eigentum, haben.env mit beiden Adressen" bc rollen
check "Container healthy, Image-Linie 0.11, Status Buchhaltung OK" bc laeuft
check "Laufzeitrolle: DISABLE TRIGGER, CREATE, TEMP abgewiesen" bc sperren
check "Prüfwert: Timer aktiv, Lauf, Datei im Archiv, Dump, Status OK" bc pruefwert
check "verify des aufgezeichneten Werts" bc verify
check "Dataset books/archiv, Kennzeichen bashclub:zsync-longterm" bc datasets
check "havora status ohne CRIT für Buchhaltung" bc status
if [ "$keep" != --keep ]; then
	qm stop "$vmid" >/dev/null 2>&1
	qm destroy "$vmid" --purge >/dev/null
	echo "== VM $vmid gelöscht"
fi
echo "== Ergebnis: $failed Fehler"
[ "$failed" -eq 0 ]
