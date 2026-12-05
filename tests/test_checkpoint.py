"""sbin/havora-books checkpoint: Prüfwert lesen, prüfen, an die Ziele geben (psql ersetzt durch fake_psql)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "sbin/havora-books"
H1, H2, H3 = "11" * 32, "22" * 32, "33" * 32


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "haben.env").write_text(
        "DATABASE_URL=postgres://books_runtime:rt%2Fpw@169.254.1.3:5432/books\n"
        "MIGRATION_DATABASE_URL=postgres://books:owner@169.254.1.3:5432/books\n")
    cfg = {"server": "books.muster.de", "archive_dir": str(home / "archiv"),
           "checkpoint": {"monitoring": True, "replication": True, "mail_to": [], "mail_interval_days": 7},
           "retention": {"replica_years": 10}, "smtp": None}
    (tmp_path / "books.json").write_text(json.dumps(cfg))
    db = {"head": [1, H1, "2026-11-19T10:00:00Z"], "rows": {"1": H1}, "broken": None}
    (tmp_path / "db.json").write_text(json.dumps(db))
    return tmp_path


def cli(world, *args, db=None, cfg=None):
    if db is not None:
        (world / "db.json").write_text(json.dumps(db))
    if cfg is not None:
        (world / "books.json").write_text(json.dumps(cfg))
    env = dict(os.environ, HAVORA_HOME=str(world / "home"), HAVORA_BOOKS_CONFIG=str(world / "books.json"),
               HAVORA_BOOKS_STATE=str(world / "state"), HAVORA_BOOKS_PSQL=str(ROOT / "tests/fake_psql"),
               FAKE_DB=str(world / "db.json"))
    return subprocess.run([str(CLI), *args], env=env, capture_output=True, text=True, timeout=60)


def state(world):
    return json.loads((world / "state/checkpoint.json").read_text())


def test_run_records_and_dumps(world):
    done = cli(world, "checkpoint", "run")
    assert done.returncode == 0, done.stderr
    s = state(world)
    assert s["head"]["seq"] == 1 and s["findings"] == [] and s["errors"] == {}
    assert f"Nr. 1 · {H1}" in (world / "state/checkpoint.log").read_text()
    assert f"Nr. 1 · {H1}" in (world / "home/archiv/pruefwert.log").read_text()
    assert (world / "home/archiv/datenbank/books.sql").read_text().startswith("-- PostgreSQL")
    calls = (world / "db.json.calls").read_text().splitlines()
    # Lesen mit der Laufzeitrolle (Passwort URL-dekodiert), Dump als Eigentümerin
    assert "books_runtime rt/pw" in calls and "books owner" in calls
    # Zweiter Lauf ohne Änderung: keine neue Zeile, kein neuer Dump
    cli(world, "checkpoint", "run")
    assert len((world / "home/archiv/pruefwert.log").read_text().splitlines()) == 1
    assert sum(c == "books owner" for c in (world / "db.json.calls").read_text().splitlines()) == 1
    # Neuer Kopf: neue Zeile
    cli(world, "checkpoint", "run", db={"head": [2, H2, None], "rows": {"1": H1, "2": H2}, "broken": None})
    assert len((world / "home/archiv/pruefwert.log").read_text().splitlines()) == 2


def test_rewritten_chain_detected_and_ack(world):
    cli(world, "checkpoint", "run")
    # Kette neu berechnet: Nr. 1 hat einen anderen Hash
    cli(world, "checkpoint", "run", db={"head": [2, H2, None], "rows": {"1": H3, "2": H2}, "broken": None})
    (finding,) = state(world)["findings"]
    assert finding["seq"] == 1 and finding["expected"] == H1 and finding["actual"] == H3
    assert cli(world, "checkpoint", "ack").returncode == 0
    cli(world, "checkpoint", "run")
    assert state(world)["findings"] == []
    # Gelöschte Einträge (älteres Backup): Nr. 2 fehlt
    cli(world, "checkpoint", "run", db={"head": [1, H3, None], "rows": {"1": H3}, "broken": None})
    assert [f["seq"] for f in state(world)["findings"]] == [2]


def test_broken_chain(world):
    cli(world, "checkpoint", "run", db={"head": [1, H1, None], "rows": {"1": H1}, "broken": [1, "Hash passt nicht"]})
    (finding,) = state(world)["findings"]
    assert "Kette passt ab Nr. 1 nicht mehr" in finding["text"]


def test_replication_off_and_mail_without_route(world):
    cfg = {"server": "books.muster.de", "archive_dir": str(world / "home/archiv"),
           "checkpoint": {"monitoring": True, "replication": False, "mail_to": ["a@b.de"], "mail_interval_days": 7},
           "retention": {"replica_years": 10}, "smtp": None}
    done = cli(world, "checkpoint", "run", cfg=cfg)
    assert done.returncode == 0
    assert not (world / "home/archiv/pruefwert.log").exists()
    # Mail aus (Entscheidung 2026-12-05): kein Fehler, eigener Zustand
    assert "mail" not in state(world)["errors"] and state(world)["mail_off"] is True


def test_database_failure(world):
    done = cli(world, "checkpoint", "run", db={"fail": True})
    assert done.returncode == 1 and "kaputt" in state(world)["errors"]["run"]
    assert "last_ok" not in state(world)


def test_verify(world):
    assert cli(world, "checkpoint", "verify", f"Nr. 1 · {H1.upper()}").returncode == 0
    done = cli(world, "checkpoint", "verify", f"Nr. 1 · {H2}")
    assert done.returncode == 2 and done.stdout.startswith("ABWEICHEND")
    assert cli(world, "checkpoint", "verify", f"Nr. 5 · {H2}").stdout.startswith("FEHLT")
    done = cli(world, "checkpoint", "verify", f"Nr. 1 · {H1}",
               db={"head": [1, H1, None], "rows": {"1": H1}, "broken": [1, "x"]})
    assert done.returncode == 2 and done.stdout.startswith("BESCHÄDIGT")
    assert cli(world, "checkpoint", "verify", "Unsinn").returncode == 2
    assert cli(world, "falsch").returncode == 64


def test_missing_config(world):
    (world / "books.json").unlink()
    done = cli(world, "checkpoint", "run")
    assert done.returncode == 1 and "nicht lesbar" in done.stderr
