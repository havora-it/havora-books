#!/bin/sh
# VM-E2E havora-books: Umstieg 0.1.1 (aus havora-testing; 0.1.0 wird nie healthy) -> gebautes Paket
# (getrennte Rollen, Prüfwert, Archiv). Als root auf dem Proxmox-Host.
#
# Grundlage ist das Minimal-Szenario aus freehold-vm (proxmox/run-minimal.sh
# bis „healthy“: bashclub OS, identity, proxy, crowdsec …); danach folgen die
# Schritte aus books-steps.sh, zum Schluss wird die VM gelöscht.
#
# Aufruf: run-e2e.sh <freehold-vm> <eingabe> <havora-books.deb> [--keep]
#   <freehold-vm>: Stand von freehold-vm (Checkout oder git archive)
#   <eingabe>: aus freehold-vm proxmox/minimal/eingabe.sh
#   VMID, IP, MAC, PORT wie bei run-minimal.sh
# Ergebnis: OK/FEHLER-Zeilen auf stdout, Exit 0 ohne Fehler.
set -eu
vm=$(cd "$1" && pwd)
input=$(cd "$2" && pwd)
deb=$3
keep=${4:-}
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$input/books"
rm -f "$input"/books/*.deb
cp "$deb" "$input/books/"
cp "$vm/proxmox/full/quelle.sh" "$input/"
cp "$here/books-checks.sh" "$input/"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# Minimal-Szenario bis zur Prüfung „healthy“, dann die Schritte von havora-books
sed -n '1,/^check "Samba, Authelia, SAMADCON, Caddy healthy/p' "$vm/proxmox/run-minimal.sh" >"$work/run.sh"
grep -q 'SAMADCON, Caddy healthy' "$work/run.sh" || { echo "run-minimal.sh: Ankerzeile fehlt" >&2; exit 1; }
cat "$here/books-steps.sh" >>"$work/run.sh"
cp "$vm"/proxmox/bashclub-os-sut.sh "$work/" 2>/dev/null || true
sh "$work/run.sh" "$input" "$keep"
