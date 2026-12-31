"""Test the start scripts of the Home Assistant app without a container.

They run in Bash as they are, only below a folder of their own. A few stand-ins play
what the base image brings along: bashio with the options, the Supervisor behind curl,
PostgreSQL, and Hus itself, which writes down the environment it was started with.
"""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO = Path(__file__).parent.parent
ROOTFS = REPO / "hus" / "rootfs"
S6 = "etc/s6-overlay"
RUN_HUS = f"{S6}/s6-rc.d/hus/run"
INIT_HUS = f"{S6}/scripts/init-hus.sh"
INIT_DATABASE = f"{S6}/scripts/init-database.sh"
DISCOVERY = f"{S6}/scripts/discovery.sh"
INSTALL = "usr/local/bin/hus-install-integration"

# What the scripts read and write, as it is called in the container
FOLDERS = ("/data", "/config", "/app", "/run", "/etc/s6-overlay", "/usr/local", "/usr/share/hus")

BASHIO = r"""
bashio::config.has_value() { [[ -n "$(jq -r --arg k "$1" '.[$k] // empty' "${ROOT}/options.json")" ]]; }
bashio::config.true() { [[ "$(jq -r --arg k "$1" '.[$k]' "${ROOT}/options.json")" == true ]]; }
bashio::config() { jq -rj --arg k "$1" --arg d "${2:-}" '.[$k] // $d' "${ROOT}/options.json"; }
bashio::log.level() { echo "$1" > "${ROOT}/log_level"; }
for level in trace debug info notice warning error fatal; do
    eval "bashio::log.${level}() { echo \"${level}: \$*\" >> \"\${ROOT}/log\"; }"
done
"""

COMMANDS = {
    "su-exec": 'shift; exec "$@"',
    "chown": ":",
    "sync": ":",
    "sleep": 'echo "$1" >> "${ROOT}/slept"',
    # Nobody wants to wait for the real number of attempts
    "seq": 'echo "$*" > "${ROOT}/attempts"; echo 1 2 3',
    "hostname": "echo local-hus",
    "curl": """for address; do :; done
echo "$*" >> "${ROOT}/curl"
[[ "${address}" == */gesundheit ]] && exit 0
[[ -s "${ROOT}/answers${address#http://supervisor}" ]] && exec cat "${ROOT}/answers${address#http://supervisor}"
exit 22""",
    "pg_isready": '[[ -e "${ROOT}/postgres-ready" ]]',
    "initdb": 'mkdir -p "$2" && touch "$2/PG_VERSION" "$2/postgresql.conf"',
}


@pytest.fixture(autouse=True)
def berlin_time_zone() -> None:
    """Replace the fixture for all other tests, nobody needs Home Assistant here."""


class App:
    """The files of the app below a folder, and a way to run its scripts there."""

    def __init__(self, root: Path) -> None:
        """Copy the files and set up everything around them."""
        self.root = root
        self.supervisor = {"SUPERVISOR_TOKEN": "token", "TZ": "Europe/Helsinki"}
        shutil.copytree(ROOTFS, root, dirs_exist_ok=True)
        for script in [path for path in root.rglob("*") if path.is_file()]:
            text = script.read_text(encoding="utf-8").replace(
                "#!/command/with-contenv bashio\n", '#!/bin/bash\nsource "${ROOT}/bashio.sh"\n'
            )
            for folder in FOLDERS:
                text = re.sub(rf"(?<![\w.}}]){folder}(?=[/\"\s]|$)", f"{root}{folder}", text)
            script.write_text(text, encoding="utf-8")
        shutil.copytree(
            REPO / "custom_components" / "hus",
            root / "usr/share/hus/custom_components/hus",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        self.write("bashio.sh", BASHIO)
        for name, body in COMMANDS.items():
            self.write(f"bin/{name}", f"#!/bin/bash\n{body}\n").chmod(0o755)
        self.write(
            "app/build/index.js",
            "require('fs').writeFileSync(process.env.ROOT + '/env', JSON.stringify(process.env))",
        )
        self.write(
            "app/node_modules/web-push/index.js",
            "exports.generateVAPIDKeys = () => ({ publicKey: 'public', privateKey: 'private' })",
        )
        self.write("data/secrets/db_password", "p/w")
        self.write("data/secrets/vapid.json", '{"publicKey": "a", "privateKey": "b"}')
        self.write(
            "answers/addons/self/info", '{"data": {"slug": "abc_hus", "hostname": "abc-hus"}}'
        )
        for folder in ("config", "run/postgresql", "run/s6/basedir/bin"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        self.options()

    def write(self, name: str, text: str) -> Path:
        """Write a file and return it."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, name: str) -> str:
        """Return the content of a file, or nothing if it does not exist."""
        path = self.root / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def options(self, **changes: Any) -> None:
        """Set the options, everything else is what the app comes with."""
        config = yaml.safe_load((REPO / "hus" / "config.yaml").read_text(encoding="utf-8"))
        assert changes.keys() <= config["schema"].keys()
        self.write("options.json", json.dumps({**config["options"], **changes}))

    def run(self, script: str, *arguments: str) -> int:
        """Run a script and return its exit code."""
        result = subprocess.run(  # noqa: S603
            [self.root / script, *arguments],
            env={
                "PATH": f"{self.root}/bin:{os.environ['PATH']}",
                "ROOT": str(self.root),
                **self.supervisor,
            },
            capture_output=True,
            timeout=60,
            check=False,
        )
        self.output = f"{result.stdout.decode()}{result.stderr.decode()}{self.read('log')}"
        return result.returncode

    def start_hus(self, **options: Any) -> dict[str, str]:
        """Start Hus with these options and return the environment it sees."""
        self.options(**options)
        assert self.run(RUN_HUS) == 0, self.output
        environment: dict[str, str] = json.loads(self.read("env"))
        return environment


@pytest.fixture
def app(tmp_path: Path) -> App:
    """Return the app in a folder of its own."""
    return App(tmp_path / "root")


def test_versions_agree() -> None:
    """Test the app, the image of Hus in it, and the integration are of the same version.

    A fourth number is an update of the app itself on top of the same Hus. If the
    integration has changed as well, it needs that number too: The app only copies one
    that is newer than the one that is installed.
    """
    config = yaml.safe_load((REPO / "hus/config.yaml").read_text(encoding="utf-8"))
    version: str = config["version"]
    hus = ".".join(version.split(".")[:3])
    dockerfile = (REPO / "hus/Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"^ARG HUS_IMAGE=(.*)$", dockerfile, re.MULTILINE) == [
        f"ghcr.io/bryggers/hus:{hus}"
    ]
    assert re.findall(r"^ARG BUILD_VERSION=(.*)$", dockerfile, re.MULTILINE) == [version]
    manifest = json.loads((REPO / "custom_components/hus/manifest.json").read_text())
    assert manifest["version"] in (hus, version)
    project = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert f'\nversion = "{manifest["version"]}"\n' in project
    changelog = (REPO / "hus/CHANGELOG.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.*)$", changelog, re.MULTILINE)[0] == version


@pytest.mark.parametrize("version", ["0.26.0", "0.26.0.1"])
def test_image_of_hus_the_workflow_takes(tmp_path: Path, version: str) -> None:
    """Test the workflow, which overrides the image in the Dockerfile, takes the same one."""
    workflow = yaml.safe_load(
        (REPO / ".github/workflows/build-app.yaml").read_text(encoding="utf-8")
    )
    [step] = [step for step in workflow["jobs"]["prepare"]["steps"] if step.get("id") == "meta"]
    (tmp_path / "hus").mkdir()
    (tmp_path / "hus/config.yaml").write_text(f'version: "{version}"\n', encoding="utf-8")
    subprocess.run(  # noqa: S603
        ["/bin/bash", "-euc", re.sub(r"\$\{\{.*?\}\}", "", step["run"])],
        cwd=tmp_path,
        env={
            "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
        },
        check=True,
    )
    output = (tmp_path / "output").read_text(encoding="utf-8").splitlines()
    assert f"version={version}" in output
    assert "hus_image=ghcr.io/bryggers/hus:0.26.0" in output


@pytest.mark.parametrize(
    ("app_version", "server_version", "matches"),
    [("0.12.0", "0.12.0", True), ("0.12.0.1", "0.12.0", True), ("0.12.0", "0.15.0", False)],
)
def test_bundled_server_version(
    tmp_path: Path, app_version: str, server_version: str, matches: bool
) -> None:
    """Run the build check with the package copied from the server image."""
    dockerfile = (REPO / "hus/Dockerfile").read_text(encoding="utf-8")
    [check] = re.findall(r"^RUN node <<'JS'\n(.*?)^JS$", dockerfile, re.MULTILINE | re.DOTALL)
    (tmp_path / "package.json").write_text(json.dumps({"version": server_version}))
    result = subprocess.run(
        ["node"],  # noqa: S607
        cwd=tmp_path,
        env={**os.environ, "BUILD_VERSION": app_version},
        input=check,
        text=True,
        capture_output=True,
        check=False,
    )
    assert (result.returncode == 0) is matches
    if not matches:
        assert server_version in result.stderr
        assert app_version in result.stderr


def test_home_assistant_the_app_needs() -> None:
    """Test the app, the Marketplace, and the README ask for the same Home Assistant."""
    minimum = json.loads((REPO / "hacs.json").read_text(encoding="utf-8"))["homeassistant"]
    config = yaml.safe_load((REPO / "hus/config.yaml").read_text(encoding="utf-8"))
    assert config["homeassistant"] == minimum
    month = ".".join(minimum.split(".")[:2])
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert f"\n- Home Assistant {month} or newer\n" in readme


def test_image_of_the_app() -> None:
    """Test the image waits as long as its scripts do, and brings all licenses along."""
    dockerfile = (REPO / "hus/Dockerfile").read_text(encoding="utf-8")
    grace = re.search(r"--start-period=(\d+)m ", dockerfile)
    waiting = re.search(r"\$\(seq 1 (\d+)\)", (ROOTFS / INIT_DATABASE).read_text(encoding="utf-8"))
    assert grace is not None
    assert waiting is not None
    assert int(grace[1]) * 60 >= int(waiting[1])
    assert "\nCOPY LICENSE /usr/share/hus/LICENSE\n" in dockerfile
    assert "\nCOPY --from=hus --chown=hus:hus /app/lizenzen ./lizenzen\n" in dockerfile


def test_options_are_described() -> None:
    """Test every option has a text in both languages, and a line in the documentation."""
    schema = yaml.safe_load((REPO / "hus/config.yaml").read_text())["schema"]
    documentation = (REPO / "hus/DOCS.md").read_text(encoding="utf-8")
    for language in ("de", "en"):
        path = REPO / "hus/translations" / f"{language}.yaml"
        texts = yaml.safe_load(path.read_text(encoding="utf-8"))["configuration"]
        assert list(texts) == list(schema)
        assert all(text["name"] and text["description"] for text in texts.values())
    for option in schema:
        assert f"| `{option}` |" in documentation, option


def test_hus_starts_without_any_setup(app: App) -> None:
    """Test what Hus gets to know if nobody has changed an option."""
    environment = app.start_hus()
    expected = {
        "DATABASE_URL": "postgres://hus:p%2Fw@127.0.0.1:5432/hus",
        "HA_URL": "http://supervisor/core",
        "HA_TOKEN": "token",
        "HA_APP_SLUG": "abc_hus",
        "HA_INGRESS": "an",
        "HA_INGRESS_ANMELDUNG": "alle",
        "HA_INGRESS_ROLLE": "alles",
        # The Supervisor names the time zone of Home Assistant
        "TZ": "Europe/Helsinki",
    }
    assert expected.items() <= environment.items()
    absent = {"ORIGIN", "ADDRESS_HEADER", "HAUSHALT_NAME", "LOKALE_KONTEN", "VM_URL"}
    assert not absent & environment.keys()


def test_no_time_zone_is_made_up(app: App) -> None:
    """Test Hus asks Home Assistant for the time zone if the Supervisor does not name it."""
    del app.supervisor["TZ"]
    assert "TZ" not in app.start_hus()
    assert "TZ=" not in (REPO / "hus/Dockerfile").read_text(encoding="utf-8")


def test_notifications_need_no_setup(app: App) -> None:
    """Test the keys for Web Push are created once, and Hus gets them with a contact."""
    keys = app.root / "data/secrets/vapid.json"
    keys.unlink()
    assert app.run(INIT_HUS) == 0, app.output
    assert json.loads(keys.read_text()) == {"publicKey": "public", "privateKey": "private"}
    environment = app.start_hus(origin="https://hus.example.net")
    assert environment["VAPID_PUBLIC_KEY"] == "public"
    assert environment["VAPID_PRIVATE_KEY"] == "private"
    # Not the origin, Apple refuses names that only exist at home
    assert environment["VAPID_SUBJECT"] == "https://github.com/bryggers/hus"

    # New ones would cut off every phone, so that is only for keys that are of no use
    for before, after in (('{"publicKey": "old", "privateKey": "old"}', "old"), ("{", "public")):
        app.write("data/secrets/vapid.json", before)
        assert app.run(INIT_HUS) == 0, app.output
        assert app.start_hus()["VAPID_PUBLIC_KEY"] == after


@pytest.mark.parametrize(
    ("contact", "expected"),
    [
        ("anna@example.net", "mailto:anna@example.net"),
        (" mailto:anna@example.net ", "mailto:anna@example.net"),
        ("https://example.net/anna", "https://example.net/anna"),
        # With anything else, every message would fail
        ("Anna", "https://github.com/bryggers/hus"),
        ("http://example.net", "https://github.com/bryggers/hus"),
    ],
)
def test_contact_for_notifications(app: App, contact: str, expected: str) -> None:
    """Test a contact the push services do not accept is ignored, with a word about it."""
    assert app.start_hus(vapid_subject=contact)["VAPID_SUBJECT"] == expected
    ignored = "example.net" not in expected
    assert ("warning: Ignoring vapid_subject" in app.output) is ignored
    assert "Anna" not in app.output


@pytest.mark.parametrize(
    ("origin", "expected", "header"),
    [
        ("https://hus.example.net", "https://hus.example.net", "x-forwarded-for"),
        ("https://hus.example.net/jetzt?a=b", "https://hus.example.net", "x-forwarded-for"),
        # No proxy in front, so nobody but the visitor could fill in this header
        ("http://192.168.1.20:3200/", "http://192.168.1.20:3200", None),
        ("https://ha.example.net/api/hassio_ingress/geheim/jetzt", None, None),
        ("https://ha.example.net/app/abc_hus", None, None),
        ("https://ha.example.net/5b9ec76c_hus/ingress", None, None),
        ("ftp://hus.example.net", None, None),
        ("http://192.168.1.20:0", None, None),
    ],
)
def test_public_address(app: App, origin: str, expected: str | None, header: str | None) -> None:
    """Test the address of any page will do, and one from the sidebar does no harm."""
    environment = app.start_hus(origin=origin)
    assert environment.get("ORIGIN") == expected
    assert environment.get("ADDRESS_HEADER") == header
    assert ("warning: Ignoring origin" in app.output) is (expected is None)
    # An address of the sidebar contains the key to a session
    assert "geheim" not in app.output


def test_pictures_of_apps(app: App) -> None:
    """Test Hus only asks Apple for them if somebody wants that, whatever its own default is."""
    assert app.start_hus()["APP_BILDER"] == "aus"
    assert app.start_hus(app_pictures=True)["APP_BILDER"] == "an"


@pytest.mark.parametrize(
    ("address", "accepted"),
    [
        ("http://192.168.1.20:8428", True),
        (" HTTPS://victoria.example.net/ ", True),
        ("http://anna:geheim@victoria.example.net:8428", True),
        ("http://anna:geheim%23@victoria.example.net:8428", True),
        # Hus does not start with any of these
        ("tcp://anna:geheim@victoria.example.net", False),
        ("http://192.168.1.20:84280", False),
        ("http://[fe80::1:8428", False),
        ("http://anna:geheim#@victoria.example.net:8428", False),
        ("http://anna:geheim?@victoria.example.net:8428", False),
        ("http://anna:geheim/@victoria.example.net:8428", False),
        # Would be port 12 of a server called anna
        ("http://anna:12/geheim@victoria.example.net:8428", False),
    ],
)
def test_curves_from_victoriametrics(app: App, address: str, accepted: bool) -> None:
    """Test Hus reads old values where the household keeps them, or starts without."""
    environment = app.start_hus(victoriametrics_url=address)
    assert environment.get("VM_URL") == (address.strip() if accepted else None)
    assert ("warning: Ignoring victoriametrics_url" in app.output) is not accepted
    assert "geheim" not in app.output


def test_options_are_not_logged(app: App) -> None:
    """Test bashio does not reach the level at which it writes down every option."""
    app.start_hus(log_level="trace")
    assert app.read("log_level").strip() == "debug"
    app.start_hus(log_level="warning")
    assert app.read("log_level").strip() == "warning"


def test_supervisor_socket_without_token(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    """The socket identifies the app, including for Core and discovery."""
    monkeypatch.chdir(app.root)
    app.supervisor = {"SUPERVISOR_SOCKET": "supervisor.sock"}
    app.write("data/secrets/discovery_api_key", "hus_key")
    app.write("answers/discovery", '{"data": {"uuid": "1234"}}')
    with socket.socket(socket.AF_UNIX) as supervisor:
        supervisor.bind("supervisor.sock")
        environment = app.start_hus()
        assert environment["HA_APP_SLUG"] == "abc_hus"
        assert environment["HA_SOCKET"] == str(app.root / "run/hus-supervisor/api.sock")
        assert "HA_TOKEN" not in environment
        assert app.run(DISCOVERY) == 0, app.output
        calls = app.read("curl").splitlines()
        assert calls[-1].endswith("/discovery")
        for line in calls:
            assert ("--unix-socket supervisor.sock" in line) == ("/gesundheit" not in line)
            assert "Authorization:" not in line


def test_supervisor_without_socket(app: App) -> None:
    """An older Supervisor or a missing socket needs the token over TCP."""
    app.supervisor["SUPERVISOR_SOCKET"] = "missing.sock"
    assert app.start_hus()["HA_TOKEN"] == "token"
    assert "Authorization: Bearer token" in app.read("curl")
    assert "--unix-socket" not in app.read("curl")


def test_supervisor_does_not_answer(app: App) -> None:
    """Test Hus still knows it is an app, or it would offer to change its connection."""
    (app.root / "answers/addons/self/info").unlink()
    assert app.start_hus()["HA_APP_SLUG"] == "local_hus"


def test_waiting_for_a_slow_database(app: App) -> None:
    """Test recovering after a power failure may take minutes on a slow SD card."""
    assert app.run(INIT_DATABASE) == 1
    assert (app.read("attempts"), app.read("slept")) == ("1 600\n", "1\n1\n1\n")
    assert "fatal: PostgreSQL 18 did not become ready within 10 minutes." in app.output


def test_a_database_that_does_not_start(app: App) -> None:
    """Test nobody waits for a PostgreSQL that has given up, and the next start is fresh."""
    app.write("run/s6/basedir/bin/halt", "#!/bin/bash\n").chmod(0o755)
    app.run(f"{S6}/s6-rc.d/postgres/finish", "1", "0")
    assert app.run(INIT_DATABASE) == 1
    assert not app.read("slept")
    assert "fatal: PostgreSQL 18 does not start." in app.output

    assert app.run(INIT_HUS) == 0, app.output
    app.run(INIT_DATABASE)
    assert app.read("slept")


def restore(app: App, *, hot: bool = True, **stand_ins: str) -> int:
    """Start with a backup that was just restored, and note what happens to the database."""
    app.write("postgres-ready", "")
    if hot:
        app.write("data/backup/hus.dump", "dump")
        app.write("data/backup/restoring", "")
    app.write("app/src/lib/server/db/migrate.ts", "")
    # Would need a real one
    app.write("usr/local/bin/hus-ensure-api-key.mjs", "")
    note = 'echo "$(basename "$0")" >> "${ROOT}/database"; ls "${ROOT}/data/backup" >> "${ROOT}/database"'
    commands = {"pg_restore": note, "psql": f'{note}; cat >> "${{ROOT}}/database"', **stand_ins}
    for name, body in commands.items():
        app.write(f"bin/{name}", f"#!/bin/bash\n{body}\n").chmod(0o755)
    return app.run(INIT_DATABASE)


def cold_backup(app: App) -> None:
    """Supervisor replaces the data directory, omitting files matching backup_exclude."""
    config = yaml.safe_load((REPO / "hus/config.yaml").read_text(encoding="utf-8"))
    data = app.root / "data"
    for path in data.rglob("*"):
        if path.is_file() and any(path.match(glob) for glob in config.get("backup_exclude", [])):
            path.unlink()


def test_restore_while_stopped(app: App) -> None:
    """A cold restore invalidates access once, without reloading the database."""
    assert app.run(INIT_HUS) == 0
    assert restore(app, hot=False) == 0, app.output
    cold_backup(app)
    assert app.run(INIT_HUS) == 0
    assert restore(app, hot=False) == 0, app.output
    assert restore(app, hot=False) == 0, app.output
    assert "pg_restore" not in app.read("database")
    assert re.findall(r"^DELETE FROM (.*);$", app.read("database"), re.MULTILINE) == [
        "sitzung",
        "einladung WHERE eingeloest_am IS NULL",
        "passwort_link WHERE eingeloest_am IS NULL",
    ]


def test_cold_restore_retries_after_failure(app: App) -> None:
    """Never start Hus with the old sessions if cleanup failed."""
    assert app.run(INIT_HUS) == 0
    assert restore(app, hot=False) == 0
    cold_backup(app)
    assert restore(app, hot=False, psql='grep -q "DELETE FROM sitzung" && exit 3 || exit 0') == 1
    assert restore(app, hot=False) == 0
    assert "DELETE FROM sitzung" in app.read("database")


def test_restart_or_update_keeps_access(app: App) -> None:
    """An existing installation starts without markers. A power cut can leave a dump."""
    app.write("data/postgres/PG_VERSION", "18")
    app.write("data/postgres/postgresql.conf", "")
    assert app.run(INIT_HUS) == 0
    assert restore(app, hot=False) == 0
    app.write("data/backup/hus.dump", "left behind")
    assert app.run(INIT_HUS) == 0
    assert restore(app, hot=False) == 0
    assert "pg_restore" not in app.read("database")
    assert "DELETE FROM" not in app.read("database")


def test_nobody_comes_back_with_a_backup(app: App) -> None:
    """Test a lost phone that was signed out stays out, and so does an old invitation."""
    assert restore(app) == 0, app.output
    _, restored = app.read("database").split("pg_restore\n")
    assert re.findall(r"^DELETE FROM (.*);$", restored, re.MULTILINE) == [
        "sitzung",
        "einladung WHERE eingeloest_am IS NULL",
        "passwort_link WHERE eingeloest_am IS NULL",
    ]
    # Until then, the next start has to load the backup once more
    assert restored.index("restoring") < restored.index("DELETE FROM sitzung")
    assert sorted(path.name for path in (app.root / "data/backup").iterdir()) == [
        "hus-local",
        "hus-managed",
        "restored",
    ]


def test_a_backup_that_does_not_load_completely(app: App) -> None:
    """Test the next start tries again, rather than going on with everybody signed in."""
    failing = 'grep -q "DELETE FROM sitzung" && exit 3 || exit 0'
    assert restore(app, psql=failing) == 1
    assert "fatal: The backup could not be loaded." in app.output
    assert {"hus.dump", "restoring"} <= {path.name for path in (app.root / "data/backup").iterdir()}


def test_integration_is_installed_and_updated(app: App) -> None:
    """Test the integration is copied if it is missing or older, and never over a newer one."""
    bundled = app.root / "usr/share/hus/custom_components/hus/manifest.json"
    target = app.root / "config/custom_components/hus"
    assert app.run(INSTALL) == 0
    version = json.loads((target / "manifest.json").read_text())["version"]
    # The last one is an update of the app itself
    for brought, installed, expected in (
        (version, "0.0.9", version),
        (version, version, version),
        (version, "99.0.0", "99.0.0"),
        (f"{version}.1", version, f"{version}.1"),
    ):
        for path, number in ((bundled, brought), (target / "manifest.json", installed)):
            path.write_text(json.dumps({"domain": "hus", "version": number}), encoding="utf-8")
        assert app.run(INSTALL) == 0
        assert json.loads((target / "manifest.json").read_text())["version"] == expected
    assert [path.name for path in target.parent.iterdir()] == ["hus"]


@pytest.mark.parametrize("manifest", [None, "", "{", '{"domain": "haus", "version": "0.0.1"}'])
def test_an_unknown_folder_stays_as_it_is(app: App, manifest: str | None) -> None:
    """Test nothing is deleted that this app has not put there."""
    app.write("config/custom_components/hus/eigenes.py", "# by hand")
    if manifest is not None:
        app.write("config/custom_components/hus/manifest.json", manifest)
    assert app.run(INIT_HUS) == 0, app.output
    assert app.read("config/custom_components/hus/eigenes.py") == "# by hand"
    assert app.read("config/custom_components/hus/manifest.json") == (manifest or "")
    assert "warning: Cannot identify the integration" in app.output


def test_hus_starts_without_the_integration(app: App) -> None:
    """Test a full disk or a broken folder costs the integration, not the whole app."""
    half = 'mkdir "${@: -1}" && touch "${@: -1}/manifest.json"; exit 1'
    app.write("bin/cp", f"#!/bin/bash\n{half}\n").chmod(0o755)
    assert app.run(INIT_HUS) == 0, app.output
    assert "warning: Could not install the integration" in app.output
    assert not list((app.root / "config/custom_components").iterdir())


def test_discovery_is_announced(app: App) -> None:
    """Test the Supervisor learns where Hus is, and gets a second chance to listen."""
    app.write("data/secrets/discovery_api_key", "hus_key\n")
    assert app.run(DISCOVERY) == 0
    attempts = [line for line in app.read("curl").splitlines() if line.endswith("/discovery")]
    assert len(attempts) == 3
    assert "warning: Failed to publish Supervisor discovery" in app.output
    assert "hus_key" not in app.output
    # Whoever takes the call but never answers must not hold up the rest
    assert all("--max-time" in line for line in app.read("curl").splitlines())
    payload = re.search(r"-d (\{.*\}) ", attempts[0])
    assert payload is not None
    assert json.loads(payload[1]) == {
        "service": "hus",
        "config": {"host": "abc-hus", "port": 3000, "api_key": "hus_key", "slug": "abc_hus"},
    }

    app.write("answers/discovery", '{"data": {"uuid": "1234"}}')
    assert app.run(DISCOVERY) == 0
    assert "info: Published Supervisor discovery" in app.output
