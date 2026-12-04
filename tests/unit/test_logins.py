import pathlib

import pytest
from typer.testing import CliRunner

from upgrade_assurance_cli.cli import actions, main
from upgrade_assurance_cli.cli.inventory import (
    load_inventory,
    missing_logins,
    resolve_devices,
)
from upgrade_assurance_cli.cli.logins import ALL, PER_BATCH, PER_DEVICE, build_fallback
from upgrade_assurance_cli.cli.results import DeviceResult

INVENTORY = """\
batches:
  - name: alpha
    user: ua
    password: pa
    hosts: [10.0.0.1]
  - name: bravo
    hosts:
      - 10.1.0.1
      - host: 10.1.0.2
        name: fw-b2
  - name: charlie
    hosts: [10.2.0.1, 10.2.0.2]
  - name: user_only
    user: ux
    hosts: [10.3.0.1, 10.3.0.2]
"""


@pytest.fixture
def inventory(tmp_path):
    fp = tmp_path / "inv.yaml"
    fp.write_text(INVENTORY)
    fp.chmod(0o600)
    return load_inventory(fp)


class Asker:
    """Records every question; the answer is derived from the question so it is easy to assert on."""

    def __init__(self):
        self.asked = []

    def __call__(self, message, secret):
        self.asked.append(message)
        return message.replace(" ", "_").lower()


def never(needs):
    raise AssertionError("should not have been asked how to get the logins")


# ---- finding out who needs a login ----------------------------------------------------------------------------


def test_missing_logins_groups_devices_by_where_they_came_from(inventory):
    needs = missing_logins(["alpha", "bravo", "charlie", "10.9.9.9"], inventory)

    assert needs == {
        "bravo": ["10.1.0.1", "10.1.0.2"],
        "charlie": ["10.2.0.1", "10.2.0.2"],
        "typed addresses": ["10.9.9.9"],
    }  # alpha has a complete login, so it is not listed


def test_a_device_missing_only_its_password_still_counts(inventory):
    assert missing_logins(["user_only"], inventory) == {
        "user_only": ["10.3.0.1", "10.3.0.2"]
    }


def test_a_login_from_the_command_line_or_environment_covers_everything(inventory):
    assert missing_logins(["bravo", "charlie"], inventory, "someone", "secret") == {}
    assert (
        missing_logins(["user_only"], inventory, None, "secret") == {}
    )  # the user comes from the batch


def test_a_devices_file_is_its_own_group(tmp_path, inventory):
    devices = tmp_path / "devices.txt"
    devices.write_text("10.8.0.1\n10.8.0.2\n")
    assert missing_logins([str(devices)], inventory) == {
        "devices file": ["10.8.0.1", "10.8.0.2"]
    }


# ---- the three ways of asking ----------------------------------------------------------------------------------


def resolve(
    inventory, targets, strategy, username=None, password=None, label=lambda h: h
):
    needs = missing_logins(targets, inventory, username, password)
    asker = Asker()
    fallback = build_fallback(
        needs, username, password, asker, lambda found: strategy, label
    )
    return resolve_devices(targets, inventory, fallback), asker.asked


def test_one_login_for_all_asks_once(inventory):
    devices, asked = resolve(inventory, ["bravo", "charlie"], ALL)

    assert asked == ["Username", "Password"]
    assert {(d.username, d.password) for d in devices} == {("username", "password")}
    assert len(devices) == 4


def test_one_login_per_batch_asks_once_for_each_batch(inventory):
    devices, asked = resolve(inventory, ["alpha", "bravo", "charlie"], PER_BATCH)

    assert asked == [
        "Username for batch 'bravo'",
        "Password for batch 'bravo'",
        "Username for batch 'charlie'",
        "Password for batch 'charlie'",
    ]
    logins = {d.hostname: (d.username, d.password) for d in devices}
    assert logins["10.0.0.1"] == ("ua", "pa")  # alpha's own login is untouched
    assert (
        logins["10.1.0.1"]
        == logins["10.1.0.2"]
        == ("username_for_batch_'bravo'", "password_for_batch_'bravo'")
    )
    assert logins["10.2.0.1"] == logins["10.2.0.2"] != logins["10.1.0.1"]


def test_a_different_login_for_each_device_names_each_device_and_its_hostname(
    inventory,
):
    names = inventory.host_names()
    devices, asked = resolve(
        inventory,
        ["bravo"],
        PER_DEVICE,
        label=lambda h: f"{h} ({names[h]})" if h in names else h,
    )

    assert asked == [
        "Username for 10.1.0.1",
        "Password for 10.1.0.1",
        "Username for 10.1.0.2 (fw-b2)",
        "Password for 10.1.0.2 (fw-b2)",
    ]
    assert devices[0].password != devices[1].password


def test_only_the_missing_part_is_asked_for(inventory):
    devices, asked = resolve(inventory, ["user_only"], ALL)

    assert asked == ["Password"]  # the username already came from the batch
    assert {d.username for d in devices} == {"ux"}


def test_per_device_asks_only_for_the_password_when_the_user_is_known(inventory):
    _, asked = resolve(inventory, ["user_only"], PER_DEVICE)
    assert asked == ["Password for 10.3.0.1", "Password for 10.3.0.2"]


def test_a_supplied_login_means_no_questions_at_all(inventory):
    needs = missing_logins(["bravo", "charlie"], inventory, "u", "p")
    asker = Asker()
    fallback = build_fallback(needs, "u", "p", asker, never)
    devices = resolve_devices(["bravo", "charlie"], inventory, fallback)

    assert asker.asked == []
    assert {(d.username, d.password) for d in devices} == {("u", "p")}


def test_a_single_device_is_never_asked_how_to_get_its_login(inventory):
    asker = Asker()
    needs = missing_logins(["10.9.9.9"], inventory)
    devices = resolve_devices(
        ["10.9.9.9"], inventory, build_fallback(needs, None, None, asker, never)
    )

    assert asker.asked == ["Username", "Password"] and len(devices) == 1


# ---- the one-line commands -------------------------------------------------------------------------------------


@pytest.fixture
def captured_readiness(monkeypatch):
    captured = []

    def fake(exec_args):
        captured.extend(exec_args)
        return [DeviceResult(a.hostname, True) for a in exec_args]

    class Reports:
        def counts_as_rich_table(self):
            return ""

    monkeypatch.setattr(actions, "pooled_run_readiness_checks_on_devices", fake)
    monkeypatch.setattr(main, "generate_reports_from_store", lambda _: Reports())
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    return captured


def _logins(captured):
    return [(a.hostname, a.username, a.password) for a in captured]


def test_command_at_a_terminal_asks_whether_one_login_serves_all(
    monkeypatch, captured_readiness, tmp_path
):
    monkeypatch.setattr(main, "_is_interactive", lambda: True)
    result = CliRunner().invoke(
        main.app,
        ["readiness", "10.5.0.1", "10.5.0.2", "--result-store-path", str(tmp_path)],
        input="each\nuserA\npassA\nuserB\npassB\n",
    )

    assert result.exit_code == 0, result.output
    assert "2 devices have no username/password in the inventory" in result.output
    assert _logins(captured_readiness) == [
        ("10.5.0.1", "userA", "passA"),
        ("10.5.0.2", "userB", "passB"),
    ]


def test_command_at_a_terminal_can_use_one_login_for_all(
    monkeypatch, captured_readiness, tmp_path
):
    monkeypatch.setattr(main, "_is_interactive", lambda: True)
    result = CliRunner().invoke(
        main.app,
        ["readiness", "10.5.0.1", "10.5.0.2", "--result-store-path", str(tmp_path)],
        input="all\nshared\nsecret\n",
    )

    assert result.exit_code == 0, result.output
    assert _logins(captured_readiness) == [
        ("10.5.0.1", "shared", "secret"),
        ("10.5.0.2", "shared", "secret"),
    ]


def test_command_in_a_script_never_asks_how_and_uses_one_shared_login(
    captured_readiness, tmp_path
):
    result = CliRunner().invoke(  # not a terminal: behaves exactly as before
        main.app,
        ["readiness", "10.5.0.1", "10.5.0.2", "--result-store-path", str(tmp_path)],
        input="shared\nsecret\n",
    )

    assert result.exit_code == 0, result.output
    assert "How should I get their login" not in result.output
    assert _logins(captured_readiness) == [
        ("10.5.0.1", "shared", "secret"),
        ("10.5.0.2", "shared", "secret"),
    ]


def test_command_with_credentials_given_asks_nothing(
    monkeypatch, captured_readiness, tmp_path
):
    monkeypatch.setattr(main, "_is_interactive", lambda: True)
    result = CliRunner().invoke(
        main.app,
        [
            "readiness",
            "10.5.0.1",
            "10.5.0.2",
            "--username",
            "u",
            "--password",
            "p",
            "--result-store-path",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "How should I get" not in result.output
    assert {(a.username, a.password) for a in captured_readiness} == {("u", "p")}


# ---- whose login a device gets: its own, then its batch's, never another batch's ---------------------------------

SHARED_ADDRESSES = """\
firewalls:
  - host: 10.9.9.9
    user: standalone_user
    password: %(solo)s
batches:
  - name: has_login
    user: admin
    password: %(batch)s
    hosts:
      - 10.0.0.1
      - 10.0.0.2
  - name: no_login
    hosts:
      - 10.0.0.1
      - 10.0.0.2
      - 10.0.0.3
      - 10.9.9.9
  - name: one_override
    hosts:
      - host: 10.5.0.1
        user: own_user
        password: %(own)s
      - 10.5.0.2
      - 10.5.0.3
""" % {"solo": "standalone_pw", "batch": "batch_a_pw", "own": "own_pw"}


@pytest.fixture
def shared(tmp_path):
    fp = tmp_path / "shared.yaml"
    fp.write_text(SHARED_ADDRESSES)
    fp.chmod(0o600)
    return load_inventory(fp)


def by_host(devices):
    return {d.hostname: (d.username, d.password) for d in devices}


def test_a_batch_without_a_login_does_not_borrow_one_from_another_batch(shared):
    """The same addresses are in 'has_login' (which has a login) and 'no_login' (which has none)."""
    needs = missing_logins(["no_login"], shared)

    assert needs == {
        "no_login": ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
    }  # 10.9.9.9 has its standalone entry
    devices, asked = resolve(shared, ["no_login"], ALL)
    logins = by_host(devices)
    assert asked == [
        "Username",
        "Password",
    ]  # asked, instead of silently using has_login's password
    assert (
        logins["10.0.0.1"]
        == logins["10.0.0.2"]
        == logins["10.0.0.3"]
        == ("username", "password")
    )
    assert logins["10.9.9.9"] == ("standalone_user", "standalone_pw")


def test_each_batch_keeps_its_own_login_for_the_same_address(shared):
    only_has = by_host(resolve(shared, ["has_login"], ALL)[0])
    only_no = by_host(resolve(shared, ["no_login"], ALL)[0])

    assert only_has["10.0.0.1"] == ("admin", "batch_a_pw")
    assert only_no["10.0.0.1"] == ("username", "password")  # not has_login's


def test_a_devices_own_login_wins_and_is_never_asked_for_or_shared(shared):
    needs = missing_logins(["one_override"], shared)
    assert needs == {
        "one_override": ["10.5.0.2", "10.5.0.3"]
    }  # the device with its own login is skipped

    devices, asked = resolve(shared, ["one_override"], ALL)
    logins = by_host(devices)
    assert asked == ["Username", "Password"]  # once, for the two devices without one
    assert logins["10.5.0.1"] == ("own_user", "own_pw")  # kept
    assert logins["10.5.0.2"] == logins["10.5.0.3"] == ("username", "password")
    assert (
        logins["10.5.0.1"] != logins["10.5.0.2"]
    )  # its password was not handed to the others


def test_a_devices_own_login_is_kept_when_asking_for_each_device(shared):
    devices, asked = resolve(shared, ["one_override"], PER_DEVICE)

    assert asked == [
        "Username for 10.5.0.2", "Password for 10.5.0.2",
        "Username for 10.5.0.3", "Password for 10.5.0.3",
    ]  # fmt: skip
    assert by_host(devices)["10.5.0.1"] == ("own_user", "own_pw")


def test_targeting_an_address_directly_still_finds_its_login_from_a_batch(shared):
    """Naming a single device is unambiguous, so its login is found wherever it is listed."""
    devices = resolve_devices(
        ["10.0.0.1"], shared, build_fallback({}, None, None, Asker(), never)
    )
    assert by_host(devices)["10.0.0.1"] == ("admin", "batch_a_pw")


def test_the_prompt_says_that_existing_logins_are_kept(
    inventory, monkeypatch, tmp_path
):
    from upgrade_assurance_cli.cli import main

    monkeypatch.setattr(main, "_is_interactive", lambda: True)
    monkeypatch.setattr(actions, "pooled_run_readiness_checks_on_devices", lambda a: [])
    result = CliRunner().invoke(
        main.app,
        ["readiness", "10.5.0.1", "10.5.0.2", "--result-store-path", str(tmp_path)],
        input="all\nu\np\n",
    )
    assert "keeps it" in " ".join(result.output.split())
