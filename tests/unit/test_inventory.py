import pytest
from typer.testing import CliRunner

from upgrade_assurance_cli.cli.results import DeviceResult
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    Inventory,
    InventoryError,
    ResolvedDevice,
    load_inventory,
    resolve_devices,
)

INVENTORY_YAML = """
panoramas:
  - host: panorama1.local
    user: user1
    password: PasswordA
  - host: panorama2.local
    user: user1
    password: PasswordB

firewalls:
  - host: fw-standalone.local
    user: admin
    password_env: UA_TEST_FW_PASSWORD

batches:
  - name: batch_firewalls_1
    user: user1
    password: PasswordC
    hosts:
      - 10.1.1.5
      - 10.1.1.6
      - fw-edge-01.local
      - host: 10.1.1.7
        password: PasswordD
"""


@pytest.fixture
def inventory_file(tmp_path):
    fp = tmp_path / "inventory.yaml"
    fp.write_text(INVENTORY_YAML)
    return fp


@pytest.fixture
def inventory(inventory_file):
    return load_inventory(inventory_file)


class RecordingPrompt:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, text, hide_input=False):
        self.calls.append(text)
        return self.answers[text]


def prompter(username=None, password=None, answers=None):
    p = RecordingPrompt(
        answers or {"username": "prompted_user", "password": "prompted_pw"}
    )
    return CredentialPrompter(username, password, p), p


def test_batch_expands_with_batch_credentials_and_host_override(inventory):
    fallback, p = prompter()
    devices = resolve_devices(["batch_firewalls_1"], inventory, fallback)

    assert devices == [
        ResolvedDevice("10.1.1.5", "user1", "PasswordC"),
        ResolvedDevice("10.1.1.6", "user1", "PasswordC"),
        ResolvedDevice("fw-edge-01.local", "user1", "PasswordC"),
        ResolvedDevice("10.1.1.7", "user1", "PasswordD"),
    ]
    assert p.calls == []


def test_individual_host_in_inventory_uses_its_credentials(inventory):
    fallback, p = prompter()
    devices = resolve_devices(["10.1.1.6", "panorama1.local"], inventory, fallback)

    assert devices == [
        ResolvedDevice("10.1.1.6", "user1", "PasswordC"),
        ResolvedDevice("panorama1.local", "user1", "PasswordA"),
    ]
    assert p.calls == []


def test_unknown_host_falls_back_to_prompt_once(inventory):
    fallback, p = prompter()
    devices = resolve_devices(
        ["10.9.9.9", "10.9.9.10", "10.1.1.5"], inventory, fallback
    )

    assert devices == [
        ResolvedDevice("10.9.9.9", "prompted_user", "prompted_pw"),
        ResolvedDevice("10.9.9.10", "prompted_user", "prompted_pw"),
        ResolvedDevice("10.1.1.5", "user1", "PasswordC"),
    ]
    assert p.calls == ["username", "password"]


def test_unknown_host_uses_cli_credentials_without_prompting(inventory):
    fallback, p = prompter("cli_user", "cli_pw")
    devices = resolve_devices(["10.9.9.9"], inventory, fallback)

    assert devices == [ResolvedDevice("10.9.9.9", "cli_user", "cli_pw")]
    assert p.calls == []


def test_a_panorama_style_address_is_refused_with_a_clear_reason(inventory_file):
    from upgrade_assurance_cli.cli.inventory_report import inventory_problems
    from upgrade_assurance_cli.cli.results import friendly_error
    from upgrade_assurance_cli.cli.runner import (
        get_firewall_proxy_from_args,
        through_panorama,
    )

    assert through_panorama("panorama1.local:012345678901")
    assert not through_panorama("fe80::1") and not through_panorama("2001:db8::10")
    assert not through_panorama("10.1.1.5")
    with pytest.raises(Exception) as refused:
        get_firewall_proxy_from_args("u", "p", "panorama1.local:012345678901")
    assert "own management address" in friendly_error(refused.value)

    inventory_file.write_text(
        inventory_file.read_text()
        + "  - name: old\n    hosts:\n      - pano.local:012345678901\n"
    )
    problems = inventory_problems(load_inventory(inventory_file))
    assert any("pano.local:012345678901" in p for p in problems)


def test_password_env(inventory, monkeypatch):
    monkeypatch.setenv("UA_TEST_FW_PASSWORD", "secret_from_env")
    fallback, p = prompter()
    devices = resolve_devices(["fw-standalone.local"], inventory, fallback)

    assert devices == [
        ResolvedDevice("fw-standalone.local", "admin", "secret_from_env")
    ]


def test_password_env_unset_falls_back_to_password_only(inventory, monkeypatch):
    monkeypatch.delenv("UA_TEST_FW_PASSWORD", raising=False)
    fallback, p = prompter()
    devices = resolve_devices(["fw-standalone.local"], inventory, fallback)

    assert devices == [ResolvedDevice("fw-standalone.local", "admin", "prompted_pw")]
    assert p.calls == ["password"]


def test_duplicates_are_removed_and_device_files_still_work(inventory, tmp_path):
    devices_file = tmp_path / "devices.txt"
    devices_file.write_text("10.1.1.5\n\n10.9.9.9\n")
    fallback, _ = prompter()
    devices = resolve_devices(
        ["batch_firewalls_1", str(devices_file)], inventory, fallback
    )

    assert [d.hostname for d in devices] == [
        "10.1.1.5",
        "10.1.1.6",
        "fw-edge-01.local",
        "10.1.1.7",
        "10.9.9.9",
    ]


def test_no_inventory_keeps_previous_behaviour():
    fallback, p = prompter()
    devices = resolve_devices(["fw1", "fw2"], None, fallback)

    assert devices == [
        ResolvedDevice("fw1", "prompted_user", "prompted_pw"),
        ResolvedDevice("fw2", "prompted_user", "prompted_pw"),
    ]
    assert p.calls == ["username", "password"]


@pytest.mark.parametrize(
    "content",
    [
        "batches:\n  - name: a\n    hosts: [x]\n  - name: a\n    hosts: [y]\n",
        "firewalls:\n  - host: x\n    password: a\n    password_env: B\n",
        "unknown_section: []\n",
        "batches:\n  - name: a\n",
        "[not, a, mapping]\n",
    ],
)
def test_invalid_inventory_raises(tmp_path, content):
    fp = tmp_path / "bad.yaml"
    fp.write_text(content)
    with pytest.raises(InventoryError):
        load_inventory(fp)


def test_empty_inventory_file_is_valid(tmp_path):
    fp = tmp_path / "empty.yaml"
    fp.write_text("")
    assert load_inventory(fp) == Inventory()


def test_readiness_cli_with_inventory_batch(inventory_file, tmp_path, monkeypatch):
    from upgrade_assurance_cli.cli import actions, main

    captured = []

    def fake_pool(exec_args):
        captured.extend(exec_args)
        return [DeviceResult(a.hostname, True) for a in exec_args]

    monkeypatch.setattr(actions, "pooled_run_readiness_checks_on_devices", fake_pool)
    monkeypatch.setattr(main, "generate_reports_from_store", lambda _: _FakeReports())
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)

    result = CliRunner().invoke(
        main.app,
        [
            "readiness",
            "batch_firewalls_1",
            "--inventory",
            str(inventory_file),
            "--result-store-path",
            str(tmp_path / "store"),
        ],
    )

    assert result.exit_code == 0, result.output
    assert [(a.hostname, a.username, a.password) for a in captured] == [
        ("10.1.1.5", "user1", "PasswordC"),
        ("10.1.1.6", "user1", "PasswordC"),
        ("fw-edge-01.local", "user1", "PasswordC"),
        ("10.1.1.7", "user1", "PasswordD"),
    ]


def test_cli_invalid_inventory_exits_cleanly(tmp_path):
    from upgrade_assurance_cli.cli import actions, main

    fp = tmp_path / "bad.yaml"
    fp.write_text("unknown_section: []\n")
    result = CliRunner().invoke(main.app, ["readiness", "fw1", "--inventory", str(fp)])
    assert result.exit_code == 1


class _FakeReports:
    def counts_as_rich_table(self):
        return ""

    def device_readiness_report_as_rich_table(self, device):
        return ""


def test_batch_of_panoramas_uses_each_panoramas_own_credentials(tmp_path, caplog):
    fp = tmp_path / "panos.yaml"
    fp.write_text("""
panoramas:
  - host: pan1.local
    user: u1
    password: pw1
  - host: pan2.local
    user: u2
    password: pw2
  - host: pan3.local
    user: u3
    password: pw3
batches:
  - name: all_panoramas
    hosts:
      - pan1.local
      - pan2.local
      - host: pan3.local
        user: override_user
        password: override_pw
      - pan4.local
""")
    fallback, p = prompter("fallback_user", "fallback_pw")

    with caplog.at_level("WARNING"):
        devices = resolve_devices(["all_panoramas"], load_inventory(fp), fallback)

    assert devices == [
        ResolvedDevice("pan1.local", "u1", "pw1"),
        ResolvedDevice("pan2.local", "u2", "pw2"),
        ResolvedDevice("pan3.local", "override_user", "override_pw"),
        ResolvedDevice("pan4.local", "fallback_user", "fallback_pw"),
    ]
    assert p.calls == []
    assert "more than once" not in caplog.text


def test_direct_target_with_conflicting_entries_warns_and_uses_first(tmp_path, caplog):
    fp = tmp_path / "conflict.yaml"
    fp.write_text("""
panoramas:
  - host: pan3.local
    user: u3
    password: pw3
batches:
  - name: b
    hosts:
      - host: pan3.local
        user: other
        password: otherpw
""")
    fallback, _ = prompter()

    with caplog.at_level("WARNING"):
        devices = resolve_devices(["pan3.local"], load_inventory(fp), fallback)

    assert devices == [ResolvedDevice("pan3.local", "u3", "pw3")]
    assert "more than once" in caplog.text


def test_hostnames_from_the_inventory_are_attached_to_devices(tmp_path):
    fp = tmp_path / "named.yaml"
    fp.write_text("""
panoramas:
  - host: pan1.local
    name: panorama-one
    user: pa
    password: pw
batches:
  - name: b
    user: u
    password: p
    hosts:
      - host: 10.0.0.1
        name: fw-edge-01
        serial: 0123456789
      - 10.0.0.2
""")
    fallback, _ = prompter()
    inventory = load_inventory(fp)
    devices = resolve_devices(["b", "pan1.local", "10.9.9.9"], inventory, fallback)

    assert [(d.hostname, d.name) for d in devices] == [
        ("10.0.0.1", "fw-edge-01"),
        ("10.0.0.2", None),
        ("pan1.local", "panorama-one"),
        ("10.9.9.9", None),
    ]
    assert inventory.batches[0].host_entries()[0].serial == "0123456789"
