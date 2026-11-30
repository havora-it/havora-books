"""sbin/havora-books groups: AD-Gruppen aus books.access anlegen, Admins einmalig in die Inhaber-Gruppe
(samba-tool ersetzt durch fake_samba_exec)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from test_module import MODULE, config, render

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "sbin/havora-books"
OWNERS, TAX = "havora-books-owners", "havora-books-taxadvisors"


def groups_json(users=None, books=None):
    cfg = config(books)
    if users is not None:
        cfg["users"] = users
    return json.loads(render(MODULE / "templates/groups.json.j2", cfg))


@pytest.fixture
def world(tmp_path):
    users = [{"username": "admin.anna", "admin": True}, {"username": "bert"}]
    (tmp_path / "books-groups.json").write_text(json.dumps(groups_json(users)))
    ad = {"groups": {"Domain Users": {"members": []}}, "users": {"admin.anna": "20261130", "bert": "20261130"}}
    (tmp_path / "ad.json").write_text(json.dumps(ad))
    return tmp_path


def cli(world, *args):
    env = dict(os.environ, HAVORA_BOOKS_GROUPS=str(world / "books-groups.json"),
               HAVORA_BOOKS_STATE=str(world / "state"), HAVORA_SAMBA_EXEC=str(ROOT / "tests/fake_samba_exec"),
               FAKE_AD=str(world / "ad.json"))
    return subprocess.run([str(CLI), *args], env=env, capture_output=True, text=True, timeout=60)


def ad(world):
    return json.loads((world / "ad.json").read_text())


def test_template():
    g = groups_json([{"username": "admin.anna", "admin": True}, {"username": "bert", "admin": False},
                     {"username": "carla"}])
    assert [x["name"] for x in g["groups"]] == [OWNERS, TAX]
    assert all(x["description"].startswith("Havora Buchhaltung: ") for x in g["groups"])
    assert g["members_group"] == OWNERS and g["exclusive_group"] == TAX and g["members"] == ["admin.anna"]
    # Ohne users (z. B. Tests) leer; eigene Gruppennamen aus books.access
    g = groups_json(books={"access": {"owner_group": "Chefs", "tax_advisor_group": "StB"}})
    assert [x["name"] for x in g["groups"]] == ["Chefs", "StB"] and g["members"] == []


def test_creates_groups_and_adds_admins_once(world):
    done = cli(world, "groups")
    assert done.returncode == 0, done.stderr
    assert f"Gruppen angelegt: {OWNERS}, {TAX}" in done.stdout
    a = ad(world)
    assert a["groups"][OWNERS]["members"] == ["admin.anna"] and a["groups"][TAX]["members"] == []
    assert "Inhaber" in a["groups"][OWNERS]["description"]
    # Zweiter Lauf: nichts neu; nimmt ein Admin Anna heraus, bleibt sie draußen
    a["groups"][OWNERS]["members"] = []
    (world / "ad.json").write_text(json.dumps(a))
    done = cli(world, "groups")
    assert done.returncode == 0 and "Gruppen vorhanden" in done.stdout
    a = ad(world)
    assert a["groups"][OWNERS]["members"] == []
    assert not [c for c in a["calls"] if c[:2] == ["group", "add"]][2:]
    state = json.loads((world / "state/groups-state.json").read_text())
    assert state["answer_users_added"] == ["admin.anna|20261130"]


def test_skips_tax_advisor_and_missing_account(world):
    a = ad(world)
    a["groups"][TAX] = {"description": "x", "members": ["admin.anna"]}
    del a["users"]["admin.anna"]
    (world / "ad.json").write_text(json.dumps(a))
    # Konto fehlt noch: keine Aufnahme, kein Vermerk (nächster Lauf)
    assert cli(world, "groups").returncode == 0
    assert ad(world)["groups"][OWNERS]["members"] == []
    assert json.loads((world / "state/groups-state.json").read_text())["answer_users_added"] == []
    # Konto da, aber in der Gruppe der Steuerberatung: nicht zusätzlich Inhaber
    a = ad(world)
    a["users"]["admin.anna"] = "20261130"
    (world / "ad.json").write_text(json.dumps(a))
    done = cli(world, "groups")
    assert done.returncode == 0 and "nicht zusätzlich" in done.stdout
    assert ad(world)["groups"][OWNERS]["members"] == []


def test_samba_not_ready(world):
    a = ad(world)
    a["ready"] = False
    (world / "ad.json").write_text(json.dumps(a))
    done = cli(world, "groups")
    assert done.returncode == 1 and "Samba-DC nicht bereit" in done.stderr


def test_usage():
    assert subprocess.run([str(CLI), "groups", "--wait", "x"], capture_output=True, timeout=30).returncode == 64
