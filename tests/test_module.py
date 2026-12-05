"""Modul books: Vertrag, Schema, Templates, Quadlet und Status.

Rendert wie havora-core (Jinja2, StrictUndefined, Globals hostname, secret,
database, visibility), aber mit Stubs statt des Pakets. Den Modulvertrag
gegen das echte havora-core prüft die CI mit havora module lint.
"""
import configparser
import copy
import json
import os
import socketserver
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import jinja2
import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "module"
META = yaml.safe_load((MODULE / "module.yaml").read_text())
SCHEMA = json.loads((MODULE / "schema.json").read_text())


def defaults(schema, value=None):
    value = {} if value is None else copy.deepcopy(value)
    for key, sub in schema.get("properties", {}).items():
        if key not in value and "default" in sub:
            value[key] = copy.deepcopy(sub["default"])
        if isinstance(value.get(key), dict) and "properties" in sub:
            value[key] = defaults(sub, value[key])
    return value


def config(books=None):
    return {
        "customer": {"id": "muster", "name": "Muster", "timezone": "Europe/Berlin"},
        "domain": {"primary": "muster.de", "hostnames": {}},
        "books": defaults(SCHEMA["properties"]["books"], books or {}),
    }


def render(path, cfg, visibility="internal"):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.globals.update(
        config=cfg,
        hostname=lambda label: f"{label}.{cfg['domain']['primary']}",
        secret=lambda name: f"secret-{name}",
        database=lambda: {"name": "books", "user": "books", "port": 5432, "password": "Pw0rd123",
                          "runtime_user": "books_runtime", "runtime_password": "Rt/Pw:9"},
        smtp=lambda: {"source": "mail", "local": True, "host": "mail.muster.de", "port": 4587,
                      "encryption": "starttls", "username": "havora-smtp-books@muster.de", "password": "smtp-pw",
                      "sender": "Buchhaltung <buchhaltung@muster.de>", "sender_name": "Buchhaltung",
                      "sender_address": "buchhaltung@muster.de"},
        visibility=lambda label: visibility,
        home="/srv/hv/books",
    )
    return env.from_string(path.read_text()).render()


def env_file(text):
    out = {}
    for raw in text.splitlines():
        if raw and not raw.startswith("#"):
            key, _, value = raw.partition("=")
            out[key] = value
    return out


def test_schema_defaults_valid():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    cfg = config()
    jsonschema.validate({"books": cfg["books"]}, SCHEMA)
    assert cfg["books"]["access"] == {"owner_group": "havora-books-owners",
                                      "tax_advisor_group": "havora-books-taxadvisors"}


def test_module_contract():
    assert META["name"] == "books" and META["package"] == "havora-books"
    assert META["tier"] == "optional"
    assert META["user"] == "hv-books"
    assert {"db", "identity", "proxy"} <= set(META["requires"])
    # Getrennte Rollen (Entscheidung 2026-11-19)
    assert META["databases"] == [{"name": "books", "runtime_account": True}]
    assert META["smtp"] == {"name": "Buchhaltung"}
    assert "havora-books-checkpoint.timer" in META["enable"]
    assert {"books", "books/belege", "books/archiv"} == {d["name"] for d in META["datasets"]}
    # Kennzeichen für die Langzeit-Konfiguration von bashclub-zsync (erben die Kinder)
    assert META["datasets"][0]["properties"] == {"bashclub:zsync-longterm": "all"}
    # Namen nur unter exposure (ADR 0042)
    assert "hostnames" not in META and "internal_hostnames" not in META
    (web,) = META["exposure"]
    assert web["class"] == "optional" and web["default"] == "internal"
    assert web["hostnames"] == ["books"] and web["needs"] == ["identity.sso"]
    for key in ("label", "reason", "if_internal"):
        assert web[key]["de"]
    # Der Schlüssel der Daten darf nie rotiert werden
    rotate = {s["name"]: s.get("rotate") for s in META["secrets"]}
    assert rotate["books_encryption_key"] == "never"


def test_env_sso_only_and_database():
    env = env_file(render(MODULE / "templates/haben.env.j2", config()))
    assert env["OIDC_ONLY"] == "true"
    assert env["OIDC_ISSUER"] == "https://sso.muster.de"
    assert env["OIDC_CLIENT_ID"] == "books"
    assert env["OIDC_CLIENT_SECRET"] == "secret-oidc_books"
    assert env["OIDC_GROUP_INHABER"] == "havora-books-owners"
    assert env["OIDC_GROUP_STEUERBERATUNG"] == "havora-books-taxadvisors"
    assert env["BETTER_AUTH_URL"] == "https://books.muster.de"
    url = urllib.parse.urlsplit(env["DATABASE_URL"])
    assert (url.hostname, url.port, url.username, url.path) == ("169.254.1.3", 5432, "books_runtime", "/books")
    assert urllib.parse.unquote(url.password) == "Rt/Pw:9"
    owner = urllib.parse.urlsplit(env["MIGRATION_DATABASE_URL"])
    assert (owner.hostname, owner.username, urllib.parse.unquote(owner.password)) == \
        ("169.254.1.3", "books", "Pw0rd123")
    assert env["HABEN_UPDATE_CHECK"] == "off"
    assert env["HABEN_ENCRYPTION_KEY"] == "secret-books_encryption_key"
    # Leere Werte lehnt Haben teils ab (z. B. ELSTER_HERSTELLER_ID); nichts zu ELSTER, KI, Bank
    assert all(v for v in env.values())
    for key in ("ELSTER_HERSTELLER_ID", "ERIC_HOME", "ERIC_AUTO_INSTALL", "ANTHROPIC_API_KEY",
                "EXTRACTION_BASE_URL", "ENABLE_BANKING_APP_ID"):
        assert key not in env
    assert "HABEN_SCHEDULER" not in env
    env = env_file(render(MODULE / "templates/haben.env.j2", config({"scheduler": False})))
    assert env["HABEN_SCHEDULER"] == "off"


def test_env_rejects_newline_in_group():
    with pytest.raises(jinja2.UndefinedError):
        render(MODULE / "templates/haben.env.j2", config({"access": {"owner_group": "a\nOIDC_ONLY=false"}}))


@pytest.mark.parametrize("visibility", ["internal", "public"])
def test_caddy_follows_exposure(visibility):
    text = render(MODULE / "templates/proxy.caddy.j2", config(), visibility)
    assert "books.muster.de {" in text
    assert f"import havora-{visibility}" in text
    assert "reverse_proxy 127.0.0.1:8235" in text


def test_quadlet_rules():
    text = render(MODULE / "quadlet/havora-books-haben.container", config())
    q = configparser.ConfigParser(strict=False, interpolation=None)
    q.optionxform = str
    q.read_string(text)
    c, s = q["Container"], q["Service"]
    assert c["Image"] == "registry.havora-it.de/havora-books/haben:0.11"
    assert c["PublishPort"].startswith("127.0.0.1:8235:")
    assert c["Notify"] == "healthy" and c["HealthOnFailure"] == "kill"
    assert c["HealthCmd"] and c["ReadOnly"] == "true" and c["DropCapability"] == "all"
    # Quadlet (Podman 5.4.2) verliert ein abschließendes " im Wert (0.1.1)
    assert not c["HealthCmd"].endswith('"')
    assert c["AutoUpdate"] == "registry"
    assert s["Restart"] == "on-failure" and s["RestartSec"] == "10s"
    assert s["MemoryHigh"] and s["MemoryMax"]
    assert META["healthchecks"] == ["havora-books-haben"]


class _Login(BaseHTTPRequestHandler):
    code = 200

    def do_GET(self):
        self.send_response(self.code)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = socketserver.TCPServer(("127.0.0.1", 0), _Login)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def status(tmp_path, url, unit="active", sso="true"):
    (tmp_path / "haben.env").write_text(f"OIDC_ONLY={sso}\n")
    env = dict(os.environ, HAVORA_HOME=str(tmp_path), HAVORA_BOOKS_URL=url, HAVORA_BOOKS_UNIT_STATE=unit)
    done = subprocess.run([str(MODULE / "bin/status")], env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_status_ok(tmp_path, server):
    out = status(tmp_path, f"http://127.0.0.1:{server.server_address[1]}")
    assert out.startswith('0 "Buchhaltung" - ') and "Testmodul" in out


def test_status_not_active(tmp_path, server):
    assert status(tmp_path, f"http://127.0.0.1:{server.server_address[1]}", unit="failed").startswith("2 ")


def test_status_without_sso(tmp_path, server):
    assert status(tmp_path, f"http://127.0.0.1:{server.server_address[1]}", sso="false").startswith("2 ")


def test_status_unreachable(tmp_path):
    assert status(tmp_path, "http://127.0.0.1:9").startswith("2 ")


def test_testing_only_marker():
    control = (ROOT / "debian/control").read_text()
    assert "\nXB-Havora-Channel: testing\n" in control


def test_books_json():
    cfg = json.loads(render(MODULE / "templates/books.json.j2", config()))
    assert cfg["checkpoint"] == {"monitoring": True, "replication": True, "mail_to": [], "mail_interval_days": 7}
    assert cfg["smtp"] is None and cfg["archive_dir"] == "/srv/hv/books/archiv"
    assert cfg["retention"] == {"replica_years": 10} and cfg["server"] == "books.muster.de"
    cfg = json.loads(render(MODULE / "templates/books.json.j2", config({"checkpoint": {"mail_to": ["a@b.de"]}})))
    assert cfg["smtp"]["username"] == "havora-smtp-books@muster.de"
    jsonschema.validate({"books": config({"checkpoint": {"mail_to": ["a@b.de"]}})["books"]}, SCHEMA)
    for bad in ({"retention": {"replica_years": 9}}, {"checkpoint": {"mail_to": ["kein"]}}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"books": config(bad)["books"]}, SCHEMA)


def test_mail_off_notice():
    (notice,) = [n for n in META["notices"] if n["path"] == "books/checkpoint/mail_to"]
    assert "smtp() is none" in notice["when"] and "Mail aus" in notice["message"]


def test_retention_notice():
    (notice,) = [n for n in META["notices"] if n["path"] == "books/retention/replica_years"]
    assert notice["level"] == "info" and "replica_years" in notice["message"]


def _resolve(cfg, path):
    value = cfg
    for part in path.split("."):
        value = value[part]
    return value


def test_directory_groups():
    """AD-Gruppen nur deklariert (ADR 0052), havora-identity legt sie an."""
    groups = META["directory"]["groups"]
    assert [g["name"] for g in groups] == [{"config": "books.access.owner_group"},
                                           {"config": "books.access.tax_advisor_group"}]
    assert [g["initial_members"] for g in groups] == ["admins", "none"]
    cfg = config()
    for g in groups:
        assert g["kind"] == "access" and g["description"].startswith("Havora: ")
        # Pfad existiert in der wirksamen Konfiguration (Vorgabe aus dem Schema)
        assert isinstance(_resolve(cfg, g["name"]["config"]), str)
    # Authelia lässt genau diese Gruppen herein
    assert META["oidc_clients"][0]["allowed_groups"] == \
        "[" + ", ".join("config." + g["name"]["config"] for g in groups) + "]"
    # Kein Handschritt und kein eigener AD-Code mehr
    text = (MODULE / "module.yaml").read_text() + (ROOT / "README.md").read_text()
    assert "samba-tool group add" not in text
    assert not list((ROOT / "debian").glob("*groups*"))


@pytest.mark.parametrize("owner,tax,shown", [
    ("havora-books-owners", "havora-books-taxadvisors", False),
    ("buchhaltung", "Buchhaltung", True),
])
def test_same_group_notice(owner, tax, shown):
    (notice,) = [n for n in META["notices"] if n["path"] == "books/access"]
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    cfg = config({"access": {"owner_group": owner, "tax_advisor_group": tax}})
    assert env.compile_expression(notice["when"])(config=cfg) is shown
    assert notice.get("level", "warning") == "warning"


def checkpoint_status(tmp_path, state, cfg=None):
    (tmp_path / "state").mkdir(exist_ok=True)
    if state is not None:
        (tmp_path / "state/checkpoint.json").write_text(json.dumps(state))
    (tmp_path / "books.json").write_text(json.dumps(cfg or {"checkpoint": {"monitoring": True, "replication": True,
                                                                        "mail_to": []}}))
    (tmp_path / "haben.env").write_text("OIDC_ONLY=true\n")
    env = dict(os.environ, HAVORA_HOME=str(tmp_path), HAVORA_BOOKS_URL="http://127.0.0.1:9",
               HAVORA_BOOKS_UNIT_STATE="failed", HAVORA_BOOKS_STATE=str(tmp_path / "state"),
               HAVORA_BOOKS_CONFIG=str(tmp_path / "books.json"))
    done = subprocess.run([str(MODULE / "bin/status")], env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    (first, second) = done.stdout.strip().splitlines()
    assert first.startswith('2 "Buchhaltung" ')
    return second


def _ago(hours):
    import datetime
    t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


HASH = "ab" * 32


def test_checkpoint_status(tmp_path):
    assert checkpoint_status(tmp_path, None).startswith('1 "Buchhaltung Prüfwert" - noch kein')
    ok = {"last_ok": _ago(0.5), "head": {"seq": 42, "hash": HASH, "at": "2026-11-19T10:00:00Z"}, "errors": {}}
    out = checkpoint_status(tmp_path, ok)
    assert out.startswith('0 "Buchhaltung Prüfwert" seq=42|age_hours=0.5 Nr. 42 · ' + HASH)
    assert "Ziele: Monitoring, Replikat" in out
    hidden = checkpoint_status(tmp_path, ok, {"checkpoint": {"monitoring": False, "mail_to": ["a@b.de"]}})
    assert HASH not in hidden and "Mail an a@b.de" in hidden
    off = checkpoint_status(tmp_path, dict(ok, mail_off=True), {"checkpoint": {"mail_to": ["a@b.de"]}})
    assert off.startswith("0 ") and "Mail aus" in off and "Mail an a@b.de" not in off
    assert checkpoint_status(tmp_path, dict(ok, last_ok=_ago(5))).startswith("1 ")
    assert checkpoint_status(tmp_path, dict(ok, last_ok=_ago(30))).startswith("2 ")
    assert checkpoint_status(tmp_path, dict(ok, errors={"mail": "kaputt"})).startswith("1 ")
    bad = dict(ok, findings=[{"seq": 7, "expected": HASH, "actual": None, "text": "Nr. 7 fehlt in der Kette"}])
    out = checkpoint_status(tmp_path, bad)
    assert out.startswith("2 ") and "ABWEICHUNG" in out and "Nr. 7 fehlt" in out


def test_systemd_units():
    service = (ROOT / "debian/havora-books.havora-books-checkpoint.service").read_text()
    assert "ExecStart=/usr/sbin/havora-books checkpoint run" in service
    assert "OnCalendar=hourly" in (ROOT / "debian/havora-books.havora-books-checkpoint.timer").read_text()
    assert "--no-enable --no-start" in (ROOT / "debian/rules").read_text()
