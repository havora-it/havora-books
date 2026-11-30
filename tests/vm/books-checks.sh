#!/bin/sh
# Prüfungen auf dem Testserver (VM-E2E havora-books, run-e2e.sh), als root.
# Aufruf: books-checks.sh <prüfung>
set -eu
sec=/var/lib/havora/secrets
# podman des Dienstnutzers im Dienste-Manager starten (systemd-run --user -M):
# Mit runuser bleibt der Prozess in der cgroup der root-Sitzung, podman fällt auf
# cgroupfs zurück und podman exec scheitert (crun: cgroup.procs Permission denied)
as_user() { u=$1; shift; systemd-run -q --user -M "$u@" --pipe --wait "$@"; }
# psql im Container von havora-postgres; $1 Rolle, $2 Passwortdatei, Rest SQL.
# SQL kommt über stdin: ohne ON_ERROR_STOP endet psql trotz Fehler mit 0
# shellcheck disable=SC2016 # Skript für sh -c im Container
pg() {
	role=$1 pwfile=$2
	shift 2
	{ cat "$pwfile"; echo; echo "$*"; } | as_user hv-db \
		podman exec -i havora-db-postgres sh -c 'IFS= read -r PGPASSWORD; export PGPASSWORD; exec psql -h 127.0.0.1 -U "$1" -d books -v ON_ERROR_STOP=1 -qAtX' sh "$role"
}
admin() { as_user hv-db podman exec havora-db-postgres psql -U postgres -d books -qAtX -c "$1"; }
healthy() {
	as_user hv-books podman inspect -f '{{.State.Health.Status}}' havora-books-haben | grep -qx healthy
}
wait_healthy() { for _ in $(seq 60); do healthy && return 0; sleep 10; done; return 1; }
case $1 in
alt)
	wait_healthy
	test "$(admin "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tableowner='books'")" -gt 50
	grep -q '^DATABASE_URL=postgres://books:' /srv/hv/books/haben.env
	echo "OK Tabellen gehören books, Container healthy"
	;;
rollen)
	test "$(admin "SELECT rolsuper::int+rolcreatedb::int+rolcreaterole::int+rolinherit::int FROM pg_roles WHERE rolname='books_runtime'")" = 0
	test "$(admin "SELECT count(*) FROM pg_tables WHERE tableowner='books_runtime'")" = 0
	test "$(admin "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname='books_runtime'")" = 0
	grep -q '^DATABASE_URL=postgres://books_runtime:' /srv/hv/books/haben.env
	grep -q '^MIGRATION_DATABASE_URL=postgres://books:' /srv/hv/books/haben.env
	test -s $sec/db_books_runtime
	echo "OK books_runtime ohne Sonderrechte, Eigentum und Mitgliedschaft"
	;;
laeuft)
	wait_healthy
	grep -q 'havora-books/haben:0.11' /etc/containers/systemd/users/"$(id -u hv-books)"/havora-books-haben.container
	havora status --checkmk | grep -q '^0 "Havora Buchhaltung" '
	echo "OK healthy mit 0.11"
	;;
sperren)
	for q in "ALTER TABLE invoices DISABLE TRIGGER USER" "CREATE TABLE x (i int)" "CREATE TEMP TABLE y (i int)"; do
		if out=$(pg books_runtime $sec/db_books_runtime "$q" 2>&1); then echo "erlaubt: $q ($out)"; exit 1; fi
		echo "OK abgewiesen: $q ($(echo "$out" | head -1))"
	done
	# Lesen geht (Haben hat die Rechte vergeben)
	pg books_runtime $sec/db_books_runtime "SELECT seq FROM audit_chain" | grep -Eq '^[0-9]+$'
	;;
pruefwert)
	systemctl is-enabled havora-books-checkpoint.timer | grep -qx enabled
	systemctl start havora-books-checkpoint.service
	grep -q 'Nr\. [0-9]* · [0-9a-f]\{64\}' /srv/hv/books/archiv/pruefwert.log
	test -s /srv/hv/books/archiv/datenbank/books.sql
	havora status --checkmk | grep '"Havora Buchhaltung Prüfwert"' | grep -q '^0 '
	echo "OK $(tail -1 /srv/hv/books/archiv/pruefwert.log)"
	;;
verify)
	havora-books checkpoint verify "$(tail -1 /srv/hv/books/archiv/pruefwert.log | cut -d' ' -f2-)"
	;;
datasets)
	zfs list rpool/hv/books/archiv >/dev/null
	test "$(zfs get -H -o value bashclub:zsync-longterm rpool/hv/books/belege)" = all
	echo "OK"
	;;
gruppen)
	# Ohne Handschritt (Testserver 2026-11-30): Timer legt beide Gruppen an,
	# die Admins der Antwortdatei kommen einmalig in die Inhaber-Gruppe
	systemctl is-enabled havora-books-groups.timer | grep -qx enabled
	systemctl start havora-books-groups.service
	for g in havora-books-owners havora-books-taxadvisors; do
		samba-tool group show "$g" | grep -q '^description: Havora Buchhaltung: '
	done
	admins=$(python3 -c 'import yaml; print(" ".join(u["username"] for u in yaml.safe_load(open("/var/lib/havora/havora.yaml"))["users"] if u.get("admin")))')
	test -n "$admins"
	for a in $admins; do
		samba-tool group listmembers havora-books-owners | grep -qix "$a"
	done
	test -z "$(samba-tool group listmembers havora-books-taxadvisors)"
	# Erneut: nichts doppelt, Mitglied bleibt
	systemctl start havora-books-groups.service
	journalctl -u havora-books-groups.service -n 5 -o cat | grep -q 'Gruppen vorhanden'
	echo "OK Gruppen angelegt, Inhaber: $admins"
	;;
status)
	havora status --checkmk | grep 'Buchhaltung' | sed 's/^/OK /'
	! havora status --checkmk | grep 'Buchhaltung' | grep -q '^2 '
	;;
*) echo "unbekannt: $1" >&2; exit 2 ;;
esac
