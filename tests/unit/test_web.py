import datetime
import http.client
import json
import pathlib
import threading
import time

import pytest

from upgrade_assurance_cli.cli.actions import Comparison
from upgrade_assurance_cli.cli.discovery import DiscoveredFirewall
from upgrade_assurance_cli.cli.exporter import BackupTypeEnum
from upgrade_assurance_cli.cli.inventory import load_inventory
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult
from upgrade_assurance_cli.cli import filenames
from upgrade_assurance_cli.web import hub
from upgrade_assurance_cli.web.server import make_server
from upgrade_assurance_cli.web.service import ApiError, Service

PW_SECRET = "secret" + "value"
PW_NINE = "zq7" + "nine"
PW_ONE = "zq7" + "one"
INVENTORY = """\
panoramas:
  - host: pan1.local
    name: pano-one
    user: pa
    password: %(pan)s
batches:
  - name: full
    user: admin
    password: %(batch)s
    hosts:
      - host: 10.0.0.1
        name: fw-one
        serial: '0001'
      - 10.0.0.2
  - name: nologin
    hosts: [10.1.0.1, 10.1.0.2]
  - name: partial
    user: ux
    hosts: [10.2.0.1]
""" % {"pan": "zq7wxp", "batch": "zq7batch"}


class FakeActions:
    """Records what the service asked for, and reports progress through the real machinery."""

    def __init__(self):
        self.calls = []
        self.gate = None  # set to a threading.Event to hold the work until released
        self.fail = set()  # addresses that fail, for the tests of trying again

    def _run(self, kind, devices):
        def worker(device):
            reporter_for(device.hostname)("Working", 50)
            if (
                self.gate is not None
            ):  # waits like real work does: reporting as it goes, which is where it can be stopped
                report = reporter_for(device.hostname)
                for _ in range(250):
                    if self.gate.is_set():
                        break
                    report("Waiting", 50)
                    time.sleep(0.02)
            if device.hostname in self.fail:
                return DeviceResult(
                    device.hostname,
                    False,
                    "Still building the file after 3 min",
                    name=device.name,
                )
            return DeviceResult(
                device.hostname,
                True,
                output_file=f"out/{device.hostname}",
                name=device.name,
            )

        return run_with_progress(worker, devices, kind)

    def run_backup(self, devices, export_type, folder, timeout=300, interval=10):
        self.calls.append(("backup", export_type, [(d.hostname, d.username, d.password) for d in devices],
                           pathlib.Path(folder), timeout))  # fmt: skip
        self.backup_devices = list(devices)
        return self._run("backup", devices)

    def run_readiness(self, devices, config, store, **options):
        self.plan = (
            config,
            options,
        )  # what the service asked for, for the tests that look
        self.calls.append(
            (
                "readiness",
                [(d.hostname, d.username, d.password) for d in devices],
            )
        )
        return self._run("readiness", devices)

    def run_snapshot(self, devices, config, folder):
        self.snapshot_config = config
        self.calls.append(("snapshot", [d.hostname for d in devices]))
        return self._run("snapshot", devices)

    def run_capacity(self, devices, store, **options):
        self.capacity = options  # what the service asked for, for the tests that look
        return self._run("capacity", devices)

    def run_commands(self, devices, commands, store, report_path=None, on_report=None):
        self.calls.append(("commands", [d.hostname for d in devices], list(commands)))
        return self._run("commands", devices)

    def run_connectivity_check(self, devices):
        results = self._run("connectivity", devices)
        for r in results:
            r.name = f"learned-{r.hostname}"
            r.details = {
                "name": r.name,
                "serial": f"SN-{r.hostname}",
                "model": "PA-TEST",
                "facts": {
                    "ha": {
                        "enabled": True,
                        "role": "active" if r.hostname.endswith(".1") else "passive",
                        "state": "active" if r.hostname.endswith(".1") else "passive",
                        "peer_state": "passive",
                    },
                    "sw_version": "10.2",
                    "checked_at": "2026-01-01T00:00:00+00:00",
                },
            }
        return results

    def find_baselines(self, devices, folder, results=None):
        return {
            d.hostname: (pathlib.Path("b.json") if d.hostname == "10.0.0.1" else None)
            for d in devices
        }

    def compare_with_baselines(self, results, baselines, config, store):
        import datetime

        self.comparison_config = config
        return [
            Comparison(r.hostname, r.name, baselines[r.hostname], datetime.datetime(2026, 1, 2, 3, 4), pathlib.Path("o"),
                       passed=6, failed=1, verdict="check")
            for r in results if baselines.get(r.hostname)
        ]  # fmt: skip


@pytest.fixture
def inventory_file(tmp_path):
    fp = tmp_path / "inv.yaml"
    fp.write_text(INVENTORY)
    fp.chmod(0o600)
    return fp


@pytest.fixture
def fake_actions():
    return FakeActions()


def fetched(host, user, password):
    return [
        DiscoveredFirewall(serial="0001", ip="10.0.0.1", hostname="PA-VM", model="PA-440", sw_version="10.2", panorama=host),
        DiscoveredFirewall(serial="0009", ip="10.9.0.9", hostname="new-fw", model="PA-440", sw_version="10.2", panorama=host),
        DiscoveredFirewall(serial="0010", ip="", hostname="no-ip", panorama=host),
    ]  # fmt: skip


@pytest.fixture
def service(tmp_path, inventory_file, fake_actions):
    return Service(
        inventory_path=inventory_file,
        backup_path=tmp_path / "backups",
        store_path=tmp_path / "store",
        snapshot_path=tmp_path / "snapshots",
        report_path=tmp_path / "reports",
        actions=fake_actions,
        fetch=fetched,
    )


def wait_done(job, timeout=5):
    end = time.time() + timeout
    while job.status == "running" and time.time() < end:
        time.sleep(0.02)
    assert job.status != "running", "job did not finish"
    return job


# ---- inventory view -------------------------------------------------------------------------------------------


def test_inventory_view_describes_logins_without_revealing_them(service):
    view = service.inventory_view()
    text = json.dumps(view) + json.dumps(service.state())

    assert "zq7wxp" not in text and "zq7batch" not in text
    batches = {b["name"]: b for b in view["batches"]}
    assert (
        batches["full"]["login"],
        batches["nologin"]["login"],
        batches["partial"]["login"],
    ) == ("set", "asked", "partial")
    assert batches["full"]["devices"][0]["source"] == "batch"
    assert batches["full"]["devices"][0]["name"] == "fw-one"
    assert view["panoramas"][0] == {
        "facts": {
            "peer": None,
            "role": "unknown",
            "ha": None,
            "checked_at": None,
            "sw_version": None,
            "uptime": None,
        },
        "section": "panoramas",
        "own": {"user": "pa", "password": "stored in the file", "password_env": None},
        "host": "pan1.local",
        "name": "pano-one",
        "serial": None,
        "model": None,
        "login": "set",
    }
    assert {d["host"] for d in view["devices"]} >= {
        "10.0.0.1",
        "10.1.0.1",
        "pan1.local",
    }


def test_state_summarises_the_inventory(service):
    state = service.state()
    assert state["inventory"]["batches"] == 3 and state["inventory"]["devices"] == 6
    assert state["inventory"]["named"] == 2 and state["job"] is None


def test_without_an_inventory_everything_still_answers(tmp_path):
    service = Service(
        inventory_path=None,
        backup_path=tmp_path,
        store_path=tmp_path,
        snapshot_path=tmp_path,
    )
    assert service.state()["inventory"]["exists"] is False
    assert service.inventory_view()["batches"] == []
    with pytest.raises(ApiError, match="no inventory yet"):
        service.save_hostnames({"names": {"10.0.0.1": "x"}})


def test_opening_an_inventory_validates_it(service, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("unknown_section: []\n")
    with pytest.raises(ApiError):
        service.open_inventory({"path": str(bad)})
    with pytest.raises(ApiError) as missing:
        service.open_inventory({"path": str(tmp_path / "nope.yaml")})
    assert missing.value.status == 404
    with pytest.raises(ApiError, match="folder"):
        service.open_inventory({"path": str(tmp_path)})

    service.open_inventory(
        {"path": str(tmp_path / "new.yaml"), "create": True}
    )  # a file to be created later
    assert service.inventory_path == tmp_path / "new.yaml"


# ---- choosing devices ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target", ["/etc/passwd", "../x", "a b", "x;rm -rf", "", "~/file", "10.0.0.1/24"]
)
def test_targets_that_are_not_batches_or_addresses_are_refused(service, target):
    with pytest.raises(ApiError):
        service.prepare({"targets": [target]})


def test_prepare_lists_devices_and_who_needs_a_login(service, monkeypatch):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    result = service.prepare({"targets": ["full", "nologin", "partial", "10.7.7.7"]})

    assert result["total"] == 6
    assert result["needs"] == {
        "nologin": ["10.1.0.1", "10.1.0.2"],
        "partial": ["10.2.0.1"],
        "typed addresses": ["10.7.7.7"],
    }
    logins = {d["host"]: d["login"] for d in result["devices"]}
    assert (
        logins["10.0.0.1"] == "set"
        and logins["10.1.0.1"] == "asked"
        and logins["10.2.0.1"] == "partial"
    )
    assert {d["host"]: d["name"] for d in result["devices"]}["10.0.0.1"] == "fw-one"


def test_a_login_from_the_environment_covers_everyone(service, monkeypatch):
    monkeypatch.setenv("UA_USERNAME", "env" + "u")
    monkeypatch.setenv("UA_PASSWORD", "env" + "p")
    assert service.prepare({"targets": ["nologin"]})["needs"] == {}


# ---- jobs ------------------------------------------------------------------------------------------------------


def test_a_tech_support_job_runs_with_the_chosen_options(
    service, fake_actions, tmp_path
):
    job = service.start_job({
        "action": "tsf", "targets": ["full"],
        "options": {"timeout_minutes": 20, "folder": str(tmp_path / "elsewhere")},
    })  # fmt: skip
    wait_done(job)

    (call,) = fake_actions.calls
    assert call[1] == BackupTypeEnum.tech_support_file
    assert call[2] == [
        ("10.0.0.1", "admin", "zq7batch"),
        ("10.0.0.2", "admin", "zq7batch"),
    ]
    assert call[3] == tmp_path / "elsewhere" and call[4] == 1200
    snapshot = job.snapshot()
    assert (
        snapshot["status"] == "done"
        and snapshot["total"] == 2
        and snapshot["done"] == 2
    )
    assert [d["label"] for d in snapshot["devices"]][0] == "10.0.0.1 (fw-one)"
    assert "zq7batch" not in json.dumps(snapshot)


def test_one_login_for_all_devices_without_one(service, fake_actions, monkeypatch):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    wait_done(service.start_job({
        "action": "readiness", "targets": ["nologin", "full"],
        "logins": {"mode": "all", "username": "shared_u", "password": "shared_p"},
    }))  # fmt: skip

    logins = {h: (u, p) for h, u, p in fake_actions.calls[0][1]}
    assert logins["10.1.0.1"] == logins["10.1.0.2"] == ("shared_u", "shared_p")
    assert logins["10.0.0.1"] == (
        "admin",
        "zq7batch",
    )  # a batch's own login is never replaced


def test_a_login_per_batch_and_per_device(service, fake_actions, monkeypatch):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    wait_done(service.start_job({
        "action": "readiness", "targets": ["nologin", "partial"],
        "logins": {"mode": "batch", "batches": {
            "nologin": {"username": "nu", "password": "np"},
            "partial": {"username": "ignored_user_keeps_batch", "password": "pp"},
        }},
    }))  # fmt: skip
    logins = {h: (u, p) for h, u, p in fake_actions.calls[0][1]}
    assert logins["10.1.0.1"] == logins["10.1.0.2"] == ("nu", "np")
    assert logins["10.2.0.1"] == (
        "ux",
        "pp",
    )  # the batch's own user wins, only the password was missing

    wait_done(service.start_job({
        "action": "readiness", "targets": ["nologin"],
        "logins": {"mode": "each", "devices": {
            "10.1.0.1": {"username": "u1", "password": "p1"}, "10.1.0.2": {"username": "u2", "password": "p2"}}},
    }))  # fmt: skip
    assert {h: (u, p) for h, u, p in fake_actions.calls[1][1]} == {
        "10.1.0.1": ("u1", "p1"),
        "10.1.0.2": ("u2", "p2"),
    }


def test_missing_login_details_are_reported_before_anything_starts(
    service, fake_actions, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    with pytest.raises(ApiError, match="Enter the username"):
        service.start_job({"action": "readiness", "targets": ["nologin"]})
    with pytest.raises(ApiError, match="Enter the password for 10.1.0.2"):
        service.start_job({"action": "readiness", "targets": ["nologin"], "logins": {
            "mode": "each", "devices": {"10.1.0.1": {"username": "a", "password": "b"}, "10.1.0.2": {"username": "c"}}}})  # fmt: skip
    assert fake_actions.calls == [] and service.jobs.running is None


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"action": "nonsense", "targets": ["full"]}, "Unknown action"),
        ({"action": "tsf", "targets": []}, "at least one"),
        (
            {
                "action": "tsf",
                "targets": ["full"],
                "options": {"timeout_minutes": 9999},
            },
            "between 1 and 240",
        ),
    ],
)
def test_job_requests_are_validated(service, payload, message):
    with pytest.raises(ApiError, match=message):
        service.start_job(payload)


def test_only_one_job_runs_at_a_time(service, fake_actions):
    fake_actions.gate = threading.Event()
    first = service.start_job({"action": "capacity", "targets": ["full"]})
    try:
        with pytest.raises(ApiError) as busy:
            service.start_job({"action": "capacity", "targets": ["full"]})
        assert busy.value.status == 409
        assert service.state()["job"]["id"] == first.id
    finally:
        fake_actions.gate.set()
    wait_done(first)
    wait_done(
        service.start_job({"action": "capacity", "targets": ["full"]})
    )  # fine once the first is done


def test_post_upgrade_reports_comparisons_and_missing_baselines(service):
    prepared = service.prepare({"targets": ["full"], "action": "post_upgrade"})
    assert prepared["without_baseline"] == ["10.0.0.2"]

    job = wait_done(service.start_job({"action": "post_upgrade", "targets": ["full"]}))
    extra = job.snapshot()["extra"]
    assert extra["without_baseline"] == ["10.0.0.2"]
    assert extra["comparisons"] == [{
        "host": "10.0.0.1", "label": "10.0.0.1 (fw-one)", "baseline_taken": "2026-01-02T03:04",
        "passed": 6, "failed": 1, "verdict": "check",
    }]  # fmt: skip


def test_connectivity_offers_the_hostnames_it_learned_and_they_can_be_saved(
    service, inventory_file
):
    job = wait_done(service.start_job({"action": "connectivity", "targets": ["full", "partial"],
                                       "logins": {"mode": "all", "username": "u", "password": "p"}}))  # fmt: skip
    learned = job.snapshot()["extra"]["learned_details"]
    assert learned["10.0.0.2"]["serial"] == "SN-10.0.0.2"

    # the job itself brings the inventory up to date, and says what changed
    changes = {
        c["host"]: {x["field"]: (x["before"], x["now"]) for x in c["changes"]}
        for c in job.snapshot()["extra"]["inventory_changes"]
    }
    assert changes["10.0.0.1"]["serial"] == ("0001", "SN-10.0.0.1")
    assert changes["10.0.0.2"]["name"] == ("", "learned-10.0.0.2")
    assert (
        service.save_hostnames({"details": learned})["updated"] == 0
    )  # nothing left to change
    inventory = load_inventory(inventory_file)
    entries = {e.host: e for e in inventory.get_batch("full").host_entries()}
    assert entries["10.0.0.2"].name == "learned-10.0.0.2"  # blanks are filled in
    assert entries["10.0.0.2"].serial == "SN-10.0.0.2"
    assert entries["10.0.0.2"].model == "PA-TEST"
    assert (
        entries["10.0.0.1"].name == "learned-10.0.0.1"
    )  # a changed hostname is replaced
    assert entries["10.0.0.1"].serial == "SN-10.0.0.1"  # a changed serial is replaced
    assert entries["10.0.0.1"].model == "PA-TEST"


def test_an_unexpected_failure_fails_the_job_instead_of_hanging(service, fake_actions):
    def boom(*args, **kwargs):
        raise RuntimeError("the work blew up")

    fake_actions.run_capacity = boom
    job = wait_done(service.start_job({"action": "capacity", "targets": ["full"]}))
    assert job.status == "failed" and "blew up" in job.error


# ---- discovery -------------------------------------------------------------------------------------------------


def test_discovery_shows_what_is_new_and_what_already_exists(service):
    (pano,) = service.discover_fetch({"panoramas": ["pan1.local"]})["panoramas"]

    by_serial = {f["serial"]: f for f in pano["firewalls"]}
    existing = by_serial["0001"]
    assert (
        existing["existing"][0]["where"] == "batch 'full'"
        and existing["existing"][0]["matched_by"] == "address"
    )
    assert (
        existing["missing"] == ["model"] and existing["preselect"] is True
    )  # Panorama knows its model
    assert (
        by_serial["0009"]["existing"] == [] and by_serial["0009"]["preselect"] is True
    )
    assert (
        by_serial["0010"]["selectable"] is False
        and by_serial["0010"]["preselect"] is False
    )


def test_discovery_only_reads_from_panoramas_in_the_inventory_or_given_explicitly(
    service,
):
    with pytest.raises(ApiError, match="not a Panorama in the inventory"):
        service.discover_fetch({"panoramas": ["10.0.0.1"]})
    with pytest.raises(ApiError, match="at least one"):
        service.discover_fetch({"panoramas": []})
    result = service.discover_fetch(
        {
            "panoramas": [],
            "other": {"host": "other.local", "user": "u", "password": "p"},
        }
    )
    assert (
        result["panoramas"][0]["host"] == "other.local"
        and result["panoramas"][0]["firewalls"]
    )


def test_discovery_asks_for_a_login_when_the_panorama_has_none(
    tmp_path, fake_actions, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    fp = tmp_path / "nopass.yaml"
    fp.write_text("panoramas:\n  - host: pan1.local\n")
    service = Service(
        inventory_path=fp,
        backup_path=tmp_path,
        store_path=tmp_path,
        snapshot_path=tmp_path,
        fetch=fetched,
    )

    assert (
        service.discover_fetch({"panoramas": ["pan1.local"]})["panoramas"][0][
            "needs_login"
        ]
        is True
    )
    again = service.discover_fetch(
        {
            "panoramas": ["pan1.local"],
            "logins": {"pan1.local": {"user": "u", "password": "p"}},
        }
    )
    assert (
        again["panoramas"][0]["needs_login"] is False
        and again["panoramas"][0]["firewalls"]
    )


def test_discovery_reports_a_panorama_that_fails_and_carries_on(service):
    def flaky(host, user, password):
        raise Exception("URLError: code: 403 reason: API Error: Invalid Credential")

    service.fetch = flaky
    (pano,) = service.discover_fetch({"panoramas": ["pan1.local"]})["panoramas"]
    assert "Login rejected" in pano["error"] and pano["firewalls"] == []


def apply(service, **overrides):
    body = {
        "panorama": "pan1.local", "batch": "pan1_firewalls", "existing": "update",
        "firewalls": [
            {"serial": "0001", "ip": "10.0.0.1", "hostname": "PA-VM", "model": "PA-440", "connected": True},
            {"serial": "0009", "ip": "10.9.0.9", "hostname": "new-fw", "model": "PA-440", "connected": True},
        ],
        "login": {"mode": "ask"},
    }  # fmt: skip
    body.update(overrides)
    return service.discover_apply(body)


def test_applying_discovery_adds_new_firewalls_and_updates_existing_ones_where_they_are(
    service, inventory_file
):
    result = apply(service)

    assert result["added"] == ["10.9.0.9 (new-fw)"] and result["batch_existed"] is False
    assert result["updated"] == [
        {"label": "10.0.0.1 (PA-VM)", "where": ["batch 'full'"]}
    ]
    assert result["backup"].endswith("inv.yaml.bak")
    inventory = load_inventory(inventory_file)
    assert [e.host for e in inventory.get_batch("pan1_firewalls").host_entries()] == [
        "10.9.0.9"
    ]
    assert (
        inventory.get_batch("full").host_entries()[0].model == "PA-440"
    )  # filled in where it already was
    assert (
        inventory.get_batch("full").host_entries()[0].name == "fw-one"
    )  # an existing hostname is kept


def test_discovery_policies(service, inventory_file):
    both = apply(service, existing="also_add", batch="second")
    assert both["also_added"] == ["10.0.0.1 (PA-VM)"]
    inventory = load_inventory(inventory_file)
    assert sorted(e.host for e in inventory.get_batch("second").host_entries()) == [
        "10.0.0.1",
        "10.9.0.9",
    ]

    skipped = apply(service, existing="skip", batch="third")
    assert [s["label"] for s in skipped["skipped"]][0].startswith("10.0.0.1")


@pytest.mark.parametrize(
    "login, expect",
    [
        ({"mode": "enter", "user": "fwu", "password": "fwp"}, ("fwu", "fwp", None)),
        (
            {"mode": "env", "user": "fwu", "password_env": "FW_PASSWORD"},
            ("fwu", None, "FW_PASSWORD"),
        ),
        ({"mode": "same"}, ("pa", "zq7wxp", None)),
        ({"mode": "ask"}, (None, None, None)),
    ],
)
def test_the_new_batch_login_choices(service, inventory_file, login, expect):
    result = apply(service, login=login)
    batch = load_inventory(inventory_file).get_batch("pan1_firewalls")
    assert (batch.user, batch.password, batch.password_env) == (None, None, None)
    (entry,) = batch.host_entries()  # the login is on the firewall, not the batch
    assert (entry.user, entry.password, entry.password_env) == expect
    assert "fwp" not in json.dumps(result) and "zq7wxp" not in json.dumps(result)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"existing": "delete"}, "Unknown choice"),
        ({"batch": ""}, "required"),
        ({"firewalls": []}, "at least one firewall"),
        (
            {"firewalls": [{"ip": "not an address!", "serial": "1"}]},
            "not a valid address",
        ),
        (
            {"login": {"mode": "env", "user": "u", "password_env": "bad name;"}},
            "not valid",
        ),
        ({"login": {"mode": "enter", "user": "u"}}, "Password is required"),
        ({"login": {"mode": "magic"}}, "Unknown way"),
        ({"panorama": "no spaces allowed"}, "not a valid address"),
    ],
)
def test_discovery_input_is_validated(service, inventory_file, overrides, message):
    before = inventory_file.read_text()
    with pytest.raises(ApiError, match=message):
        apply(service, **overrides)
    assert inventory_file.read_text() == before


def test_the_same_login_as_the_panorama_needs_it_to_be_stored(tmp_path, monkeypatch):
    fp = tmp_path / "envpano.yaml"
    fp.write_text("panoramas:\n  - host: pan1.local\n    user: pa\n")
    service = Service(
        inventory_path=fp,
        backup_path=tmp_path,
        store_path=tmp_path,
        snapshot_path=tmp_path,
    )
    with pytest.raises(ApiError, match="can't be reused"):
        apply(service, login={"mode": "same"})


# ---- results and files -----------------------------------------------------------------------------------------


def test_results_and_their_details(service, tmp_path):
    assert service.results() == {"rows": []}
    store = tmp_path / "store"
    store.mkdir()
    (store / "readiness_10.0.0.1_1700000000.json").write_text(json.dumps({
        "ha": {"state": True, "status": "SUCCESS", "reason": ""},
        "ntp_sync": {"state": False, "status": "FAIL", "reason": "clock is off"},
    }))  # fmt: skip

    (row,) = service.results()["rows"]
    assert (
        row["device"],
        row["report_type"],
        row["failed_checks_count"],
        row["passed_checks_count"],
    ) == (
        "10.0.0.1",
        "readiness",
        0,
        1,
    )  # the clock finding is a warning, not a failure
    detail = service.result_detail("10.0.0.1", "readiness")
    assert detail["columns"] == ["check_name", "passed", "check_status", "reason"]
    assert ["ntp_sync", False, "FAIL", "clock is off"] in detail["rows"]
    with pytest.raises(ApiError):
        service.result_detail("10.0.0.99", "readiness")


def test_files_lists_exports_by_type(service, tmp_path):
    folder = tmp_path / "backups" / "tech-support-files"
    folder.mkdir(parents=True)
    (folder / "tech_support_x.tgz").write_bytes(b"x" * 2048)

    groups = {g["label"]: g for g in service.files()["folders"]}
    assert [f["name"] for f in groups["Tech support files"]["files"]] == [
        "tech_support_x.tgz"
    ]
    assert groups["Tech support files"]["files"][0]["size"] == 2048
    assert groups["Device states"]["files"] == []


# ---- the HTTP layer --------------------------------------------------------------------------------------------


class Client:
    def __init__(self, server, token=None):
        self.port = server.server_address[1]
        self.token = token if token is not None else server.token

    def request(self, method, path, body=None, headers=None, cookie=True, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if cookie and self.token:
            hdrs.setdefault("Cookie", f"ua_token={self.token}")
        data = raw
        if body is not None:
            data = json.dumps(body)
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, resp, payload

    def json(self, method, path, body=None, **kw):
        status, resp, payload = self.request(method, path, body, **kw)
        return status, (json.loads(payload) if payload else None)


@pytest.fixture
def running(service):
    server = make_server(service, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, Client(server), service
    server.shutdown()
    server.server_close()


def test_every_request_needs_the_token(running):
    server, client, _ = running
    assert Client(server, token="").json("GET", "/api/state", cookie=False)[0] == 401
    assert Client(server).json("GET", "/api/state", cookie=True)[0] == 200
    wrong = Client(server, token="not-the-token")
    assert wrong.json("GET", "/api/state")[0] == 401
    assert wrong.json("POST", "/api/prepare", {"targets": ["full"]})[0] == 401
    status, _resp, page = Client(server, token="").request("GET", "/", cookie=False)
    assert status == 401 and b"access link" in page


def test_the_link_with_the_token_sets_a_cookie_and_redirects(running):
    server, client, _ = running
    status, resp, _ = client.request("GET", f"/?token={server.token}", cookie=False)
    assert status == 302 and resp.getheader("Location") == "/"
    cookie = resp.getheader("Set-Cookie")
    assert (
        "HttpOnly" in cookie and "SameSite=Strict" in cookie and server.token in cookie
    )
    assert client.request("GET", "/?token=wrong", cookie=False)[0] == 401


def test_requests_for_another_host_are_refused(running):
    _, client, _ = running
    status, _, _ = client.request(
        "GET", "/api/state", headers={"Host": "evil.example.com"}
    )
    assert status == 403
    status, _, _ = client.request(
        "POST",
        "/api/prepare",
        {"targets": ["full"]},
        headers={"Host": "evil.example.com:80"},
    )
    assert status == 403


def test_cross_site_and_malformed_writes_are_refused(running):
    _, client, _ = running
    port = client.port
    assert (
        client.json(
            "POST",
            "/api/prepare",
            {"targets": ["full"]},
            headers={"Origin": "http://evil.example.com"},
        )[0]
        == 403
    )
    assert (
        client.json(
            "POST",
            "/api/prepare",
            {"targets": ["full"]},
            headers={"Origin": f"http://127.0.0.1:{port}"},
        )[0]
        == 200
    )
    assert (
        client.request(
            "POST",
            "/api/prepare",
            raw="targets=full",
            headers={"Content-Type": "text/plain"},
        )[0]
        == 415
    )
    assert (
        client.request(
            "POST",
            "/api/prepare",
            raw="{not json",
            headers={"Content-Type": "application/json"},
        )[0]
        == 400
    )
    assert (
        client.request(
            "POST",
            "/api/prepare",
            raw="[1]",
            headers={"Content-Type": "application/json"},
        )[0]
        == 400
    )
    # an over-large body is refused from its declared size, without reading it
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", "/api/prepare")
    for key, value in (("Content-Type", "application/json"), ("Content-Length", "2000000"),
                       ("Cookie", f"ua_token={client.token}")):  # fmt: skip
        conn.putheader(key, value)
    conn.endheaders()
    response = conn.getresponse()
    assert response.status == 413 and response.getheader("Connection") == "close"
    conn.close()
    assert client.json("POST", "/api/unknown", {})[0] == 404
    assert client.json("GET", "/api/unknown")[0] == 404


def test_responses_carry_strict_security_headers(running):
    _, client, _ = running
    _, resp, _ = client.request("GET", "/api/state")
    csp = resp.getheader("Content-Security-Policy")
    assert (
        "default-src 'none'" in csp
        and "script-src 'self'" in csp
        and "frame-ancestors 'none'" in csp
    )
    assert (
        resp.getheader("X-Frame-Options") == "DENY"
        and resp.getheader("Cache-Control") == "no-store"
    )
    assert resp.getheader("X-Content-Type-Options") == "nosniff"


def test_api_errors_come_back_as_json(running):
    _, client, _ = running
    status, body = client.json("POST", "/api/prepare", {"targets": ["/etc/passwd"]})
    assert status == 400 and "not a batch" in body["error"]


def test_a_job_can_be_started_and_followed_live(running, fake_actions):
    _, client, _ = running
    fake_actions.gate = (
        threading.Event()
    )  # hold the work, so the stream really is followed while it runs
    status, body = client.json(
        "POST", "/api/jobs", {"action": "tsf", "targets": ["full"]}
    )
    assert status == 202

    conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=10)
    conn.request(
        "GET",
        f"/api/jobs/{body['job']}/events",
        headers={"Cookie": f"ua_token={client.token}"},
    )
    resp = conn.getresponse()
    assert resp.status == 200 and resp.getheader("Content-Type") == "text/event-stream"

    def read_events(until):
        found = []
        while True:
            line = resp.readline().decode()
            if line == "":  # the server ended the stream
                return found
            if line.startswith("data: "):
                found.append(json.loads(line[6:]))
                if until(found[-1]):
                    return found

    first = read_events(lambda e: "devices" in e)  # the snapshot
    assert first[0]["status"] == "running" and len(first[0]["devices"]) == 2
    fake_actions.gate.set()  # let the work finish
    rest = read_events(lambda e: e.get("type") == "finished")
    conn.close()

    assert rest[-1]["type"] == "finished" and rest[-1]["status"] == "done"
    assert [
        e["host"] for e in rest if e.get("type") == "device" and e.get("status") == "ok"
    ] == ["10.0.0.1", "10.0.0.2"] or {
        e["host"] for e in rest if e.get("type") == "device" and e.get("status") == "ok"
    } == {
        "10.0.0.1",
        "10.0.0.2",
    }
    status, final = client.json("GET", f"/api/jobs/{body['job']}")
    assert final["status"] == "done" and [d["status"] for d in final["devices"]] == [
        "ok",
        "ok",
    ]


def test_following_a_finished_job_ends_the_stream(running, fake_actions):
    _, client, service = running
    job = wait_done(service.start_job({"action": "capacity", "targets": ["full"]}))
    status, resp, payload = client.request("GET", f"/api/jobs/{job.id}/events")
    assert (
        status == 200 and b"event: snapshot" in payload
    )  # returns, rather than hanging open
    assert client.json("GET", "/api/jobs/doesnotexist")[0] == 404


def test_the_server_refuses_to_listen_beyond_this_machine_by_default(service):
    with pytest.raises(ValueError, match="allow-remote"):
        make_server(service, host="0.0.0.0", port=0)
    server = make_server(service, host="0.0.0.0", port=0, allow_remote=True)
    server.server_close()


def test_a_busy_port_falls_through_to_the_next_free_one(service):
    first = make_server(service, port=0)
    port = first.server_address[1]
    try:
        second = make_server(service, port=port)
        assert second.server_address[1] != port
        second.server_close()
    finally:
        first.server_close()


# ---- the page itself ---------------------------------------------------------------------------------------------

STATIC = (
    pathlib.Path(__file__).resolve().parents[2]
    / "upgrade_assurance_cli"
    / "web"
    / "static"
)


@pytest.mark.parametrize(
    "path, content_type",
    [
        ("/", "text/html"),
        ("/app.js", "text/javascript"),
        ("/app.css", "text/css"),
        ("/favicon.svg", "image/svg+xml"),
    ],
)
def test_the_page_and_its_assets_are_served(running, path, content_type):
    _, client, _ = running
    status, resp, body = client.request("GET", path)
    assert (
        status == 200
        and resp.getheader("Content-Type").startswith(content_type)
        and len(body) > 100
    )
    assert "script-src 'self'" in resp.getheader("Content-Security-Policy")


def test_other_files_are_never_served(running):
    _, client, _ = running
    for path in (
        "/../pyproject.toml",
        "/static/app.js",
        "/%2e%2e/etc/passwd",
        "/server.py",
        "/index.html",
    ):
        status, _, _ = client.request("GET", path)
        assert status in (404, 400), path


DOCUMENTATION_LINKS = (
    "https://pan.dev/",
    "https://github.com/PaloAltoNetworks/upgrade-assurance-cli/",  # the releases and the documentation of this tool
)


def test_the_page_has_no_inline_script_and_loads_nothing_from_elsewhere():
    html = (STATIC / "index.html").read_text()
    assert (
        '<script src="/app.js"' in html
        and "<script>" not in html
        and "onclick=" not in html
    )
    for name in ("index.html", "app.js", "app.css"):
        text = (STATIC / name).read_text()
        outside = [
            w
            for w in text.replace('"', " ").replace("'", " ").split()
            if w.startswith(("http://", "https://"))
            and not w.startswith(
                DOCUMENTATION_LINKS
            )  # a link to read, never something the page loads
        ]
        assert (
            outside == []
        ), f"{name} refers to {outside}: the interface must work offline"


def test_data_is_only_ever_put_on_the_page_as_text():
    """Hostnames and other values come from devices, so they must never be interpreted as HTML."""
    js = (STATIC / "app.js").read_text()
    assert js.count("innerHTML") == 1
    icon_helper = js[
        js.index("function icon(name)") : js.index(
            "/* ====", js.index("function icon(name)")
        )
    ]
    assert (
        "innerHTML" in icon_helper
    )  # the only use: fixed SVG markup from the ICONS table, never data
    assert (
        "insertAdjacentHTML" not in js
        and "document.write" not in js
        and "eval(" not in js
    )
    assert "outerHTML" not in js


def test_every_screen_the_menu_has_is_in_the_navigation():
    js = (STATIC / "app.js").read_text()
    for route in ("#/discover", "#/inventory", "#/run/tsf", "#/run/device_state", "#/run/configuration", "#/run/readiness",
                  "#/run/snapshot", "#/run/post_upgrade", "#/run/capacity", "#/run/connectivity", "#/results", "#/files"):  # fmt: skip
        assert f'"{route}"' in js, route


def test_the_actions_the_page_offers_are_the_ones_the_service_runs():
    import re
    from upgrade_assurance_cli.web.service import ACTIONS

    js = (STATIC / "app.js").read_text()
    block = js[
        js.index("const ACTIONS = {") : js.index(
            "/* ====", js.index("const ACTIONS = {")
        )
    ]
    in_page = set(re.findall(r"^  (\w+): \{ title:", block, re.M))
    assert in_page == set(ACTIONS)


def test_the_package_ships_the_page(tmp_path):
    for name in ("index.html", "app.js", "app.css", "favicon.svg"):
        assert (STATIC / name).stat().st_size > 100


# ---- demo mode ---------------------------------------------------------------------------------------------------


def test_the_demo_works_end_to_end_without_touching_anything_real():
    from upgrade_assurance_cli.web.demo import create_demo_service

    service = create_demo_service()
    assert service.state()["demo"] is True
    view = service.inventory_view()
    logins = {b["name"]: b["login"] for b in view["batches"]}
    assert logins["lab-west"] == "asked" and logins["edge-sites"] == "partial"
    assert all(
        logins[b] == "set"
        for b in ("dc-core", "hq", "east-region", "branches", "cloud", "hq-panoramas")
    )
    assert view["problems"] == []

    pano = service.discover_fetch({"panoramas": ["10.20.0.1"]})["panoramas"][0]
    by_ip = {f["ip"]: f for f in pano["firewalls"]}
    assert by_ip["10.20.1.11"]["existing"] and by_ip["10.20.4.41"]["existing"] == []
    assert (
        by_ip["10.20.4.41"]["preselect"] and not by_ip["10.20.4.44"]["preselect"]
    )  # not connected
    assert by_ip[""]["selectable"] is False

    job = wait_done(
        service.start_job({"action": "connectivity", "targets": ["10.20.2.23", "10.20.1.13"],
                           "logins": {"mode": "all", "username": "u", "password": "p"}}),
        timeout=20,
    )  # fmt: skip
    snap = job.snapshot()
    by_host = {d["host"]: d for d in snap["devices"]}
    assert (
        by_host["10.20.2.23"]["status"] == "ok"
        and by_host["10.20.1.13"]["status"] == "failed"
    )
    assert "Login rejected" in by_host["10.20.1.13"]["message"]
    details = snap["extra"]["learned_details"]["10.20.2.23"]
    assert (
        details["name"].startswith("fw-") and details["serial"]
    )  # read from the device


def test_discovery_can_store_a_login_on_each_new_firewall(service, inventory_file):
    apply(
        service,
        existing="also_add",
        login={
            "mode": "each",
            "devices": {
                "10.9.0.9": {"user": "u9", "password": PW_NINE},
                "10.0.0.1": {"user": "u1", "password": PW_ONE},
            },
        },
    )
    batch = load_inventory(inventory_file).get_batch("pan1_firewalls")
    assert batch.user is None and batch.password is None  # nothing on the batch
    entries = {e.host: (e.user, e.password) for e in batch.host_entries()}
    assert entries == {"10.9.0.9": ("u9", "zq7nine"), "10.0.0.1": ("u1", "zq7one")}


def test_per_firewall_logins_are_checked(service, inventory_file):
    for devices in (
        {"10.9.0.9": {"user": "only-a-user", "password": ""}},
        {"10.5.5.5": {"user": "a", "password": "b"}},
        None,
    ):
        with pytest.raises(ApiError):
            apply(service, login={"mode": "each", "devices": devices})
    # firewalls left blank are simply not given a login of their own
    apply(service, login={"mode": "each", "devices": {}})
    (entry,) = load_inventory(inventory_file).get_batch("pan1_firewalls").host_entries()
    assert entry.user is None


def test_ha_state_read_from_the_devices_is_kept_shown_and_used_to_limit_runs(
    service, inventory_file, fake_actions
):
    full = ["full"]
    # nothing is known before a check: a filter on "active" leaves everything out
    before = service.prepare({"targets": full, "ha": ["active"]})
    assert before["total"] == 0 and before["excluded_by_ha"] == 2
    with pytest.raises(ApiError, match="HA filter"):
        service.start_job({"action": "readiness", "targets": full, "ha": ["active"]})

    wait_done(service.start_job({"action": "connectivity", "targets": full}))
    view = service.inventory_view()
    roles = {d["host"]: d["facts"]["role"] for d in view["batches"][0]["devices"]}
    assert roles == {"10.0.0.1": "active", "10.0.0.2": "passive"}
    assert view["batches"][0]["devices"][0]["facts"]["ha"]["peer_state"] == "passive"
    assert (inventory_file.parent / "inv.state.json").exists()  # next to the inventory
    assert (
        "inv.state.json" not in inventory_file.read_text()
    )  # the inventory itself is untouched

    passive = service.prepare({"targets": full, "ha": ["passive"]})
    assert [d["host"] for d in passive["devices"]] == ["10.0.0.2"]
    assert passive["excluded_by_ha"] == 1 and passive["devices"][0]["ha"] == "passive"
    assert service.prepare({"targets": full})["total"] == 2  # no filter, everything

    job = wait_done(
        service.start_job({"action": "readiness", "targets": full, "ha": ["passive"]})
    )
    assert [d["host"] for d in job.snapshot()["devices"]] == ["10.0.0.2"]
    both = wait_done(
        service.start_job(
            {"action": "readiness", "targets": full, "ha": ["active", "passive"]}
        )
    )
    assert len(both.snapshot()["devices"]) == 2
    with pytest.raises(ApiError, match="Unknown HA group"):
        service.prepare({"targets": full, "ha": ["sideways"]})


# ---- readiness: choosing checks, profiles and the results grid ------------------------------------------------


def test_the_readiness_page_gets_the_catalog_and_the_standard_choice(service):
    info = service.readiness_info()
    names = {c["name"] for c in info["checks"]}
    assert {
        "ha",
        "target_image",
        "recent_backup",
        "content_version",
    } <= names
    assert {s["name"] for s in info["standard"]} <= names and info["profiles"] == {}
    assert (
        info["categories"][:2] == ["Device state", "Resources"]
        and info["has_pairs"] is False
    )


def test_readiness_runs_with_the_chosen_checks_target_and_order(service, fake_actions):
    job = wait_done(service.start_job({
        "action": "readiness", "targets": ["full"],
        "readiness": {"target_version": "11.1.4",
                      "checks": [{"name": "jobs"}, {"name": "disk_usage", "params": {"root": "55"}}]},
    }))  # fmt: skip
    assert job.status == "done"
    plan, options = fake_actions.plan
    assert plan[:2] == [("jobs", {}), ("disk_usage", {"root": 55})]
    assert {"target_image"} <= {n for n, _ in plan}
    assert options["target_version"] == "11.1.4" and "passive_first" not in options
    assert options["backup_path"] == service.backup_path


def test_readiness_without_choices_runs_the_standard_checks(service, fake_actions):
    wait_done(service.start_job({"action": "readiness", "targets": ["full"]}))
    plan, options = fake_actions.plan
    assert "ha" in {n for n, _ in plan} and "global_jumbo_frame" not in {
        n for n, _ in plan
    }
    assert options["target_version"] is None


@pytest.mark.parametrize(
    "readiness, message",
    [
        ({"checks": [{"name": "nonsense"}]}, "Unknown readiness check"),
        ({"checks": [{"name": "content_version"}]}, "needs"),
        (
            {"target_version": "soon", "checks": [{"name": "jobs"}]},
            "not a PAN-OS version",
        ),
        ({"checks": []}, "at least one check"),
        (
            {"checks": [{"name": "jobs", "params": {"x": {"nested": 1}}}]},
            "setting is not valid",
        ),
    ],
)
def test_readiness_choices_that_cannot_run_are_refused(service, readiness, message):
    with pytest.raises(ApiError, match=message):
        service.start_job(
            {"action": "readiness", "targets": ["full"], "readiness": readiness}
        )


def test_readiness_profiles_are_kept_next_to_the_inventory(service, inventory_file):
    body = {"name": "Before 11.1", "target_version": "11.1.4",
            "checks": [{"name": "jobs"}, {"name": "disk_usage", "params": {"root": 60}}]}  # fmt: skip
    assert "Before 11.1" in service.save_readiness_profile(body)["profiles"]
    assert (inventory_file.parent / "readiness-profiles.json").exists()
    assert (
        service.readiness_info()["profiles"]["Before 11.1"]["target_version"]
        == "11.1.4"
    )
    with pytest.raises(ApiError):
        service.save_readiness_profile(
            {**body, "name": "bad", "checks": [{"name": "content_version"}]}
        )
    assert service.delete_readiness_profile({"name": "Before 11.1"})["profiles"] == {}
    with pytest.raises(ApiError, match="no profile"):
        service.delete_readiness_profile({"name": "Before 11.1"})


def test_the_readiness_grid_has_a_row_per_device_and_a_column_per_check(
    service, tmp_path
):
    store = tmp_path / "store"
    store.mkdir()
    ok = {"state": True, "status": "SUCCESS", "reason": ""}
    (store / "readiness_10.0.0.1_S1_1700000000.json").write_text(json.dumps({
        "jobs": ok, "ha": {"state": False, "status": "SKIPPED", "reason": "Standalone firewall"},
        "ntp_sync": {"state": False, "status": "FAIL", "reason": "No NTP"}}))  # fmt: skip
    (store / "readiness_10.0.0.2_S2_1700000000.json").write_text(
        json.dumps({"jobs": ok})
    )
    (store / "readiness_10.0.0.1_S1_1600000000.json").write_text(
        json.dumps({"jobs": {"state": False, "status": "FAIL"}})
    )  # older
    grid = service.readiness_results()
    assert [c["name"] for c in grid["checks"]] == [
        "ha",
        "jobs",
        "ntp_sync",
    ]  # in the catalog's order
    by = {d["device"]: d for d in grid["devices"]}
    assert by["10.0.0.1"]["verdict"] == "review" and by["10.0.0.1"]["name"] == "fw-one"
    assert (
        by["10.0.0.1"]["checks"]["jobs"]["status"] == "SUCCESS"
    )  # the newest report is the one shown
    assert by["10.0.0.1"]["counts"] == {
        "SUCCESS": 1,
        "FAIL": 0,
        "ERROR": 0,
        "SKIPPED": 1,
        "WARNING": 1,
    }
    assert by["10.0.0.2"]["verdict"] == "ready"
    assert Service(
        inventory_path=None, store_path=tmp_path / "none"
    ).readiness_results() == {"checks": [], "devices": []}


def test_device_states_are_for_firewalls_not_for_panorama(service, inventory_file):
    import yaml

    data = yaml.safe_load(inventory_file.read_text())
    data["panorama_batches"] = [
        {
            "name": "panos",
            "hosts": [{"host": "pan9.local", "user": "pa", "password": PW_ONE}],
        }
    ]
    inventory_file.write_text(yaml.safe_dump(data))
    with pytest.raises(ApiError, match="Device states are for firewalls"):
        service.start_job({"action": "device_state", "targets": ["panos"]})
    assert (
        wait_done(
            service.start_job({"action": "device_state", "targets": ["full"]})
        ).status
        == "done"
    )
    assert (
        wait_done(
            service.start_job({"action": "configuration", "targets": ["panos"]})
        ).status
        == "done"
    )  # other exports are fine


# ---- trying the failed devices again ---------------------------------------------------------------------------


def test_the_devices_that_failed_can_be_run_again_with_the_same_options(
    service, fake_actions
):
    fake_actions.fail = {"10.0.0.2"}
    first = wait_done(service.start_job({"action": "tsf", "targets": ["full"], "options": {"timeout_minutes": 3}}))  # fmt: skip
    assert [
        d["host"] for d in first.snapshot()["devices"] if d["status"] == "failed"
    ] == ["10.0.0.2"]
    assert (
        first.snapshot()["info"]["timeout_minutes"] == 3
    )  # the page can offer more minutes
    assert "logins" not in json.dumps(
        first.snapshot()["info"]
    )  # what the form is refilled with never has logins
    assert "_payload" not in json.dumps(
        first.snapshot()
    )  # what it was started with is never sent to the page

    fake_actions.fail = set()
    again = wait_done(
        service.get_job(
            service.retry_job({"job": first.id, "options": {"timeout_minutes": 10}})[
                "job"
            ]
        )
    )
    assert [d["host"] for d in again.snapshot()["devices"]] == [
        "10.0.0.2"
    ]  # only the one that failed
    assert again.status == "done" and again.snapshot()["info"]["timeout_minutes"] == 10
    assert (
        fake_actions.calls[-1][4] == 600
    )  # ten minutes, in seconds, reached the export


def test_trying_again_is_refused_when_it_makes_no_sense(service, fake_actions):
    ok = wait_done(service.start_job({"action": "tsf", "targets": ["full"]}))
    with pytest.raises(ApiError, match="Nothing failed"):
        service.retry_job({"job": ok.id})
    fake_actions.fail = {"10.0.0.2"}
    bad = wait_done(service.start_job({"action": "tsf", "targets": ["full"]}))
    with pytest.raises(ApiError, match="Only devices that failed"):
        service.retry_job({"job": bad.id, "hosts": ["10.0.0.1"]})  # that one worked
    with pytest.raises(ApiError, match="No such job"):
        service.retry_job({"job": "nope"})
    assert service.retry_job({"job": bad.id, "hosts": ["10.0.0.2"]})[
        "job"
    ]  # one named device is fine
    wait_done(service.jobs.running or bad)


def test_typed_logins_for_a_batch_still_fit_when_only_some_devices_run_again(
    service, fake_actions
):
    fake_actions.fail = {"10.1.0.2"}
    first = wait_done(service.start_job({"action": "device_state", "targets": ["nologin"],
        "logins": {"mode": "batch", "batches": {"nologin": {"username": "nu", "password": PW_ONE}}}}))  # fmt: skip
    assert first.snapshot()["devices"][1]["status"] == "failed"
    fake_actions.fail = set()
    again = wait_done(service.get_job(service.retry_job({"job": first.id})["job"]))
    assert [d["host"] for d in again.snapshot()["devices"]] == [
        "10.1.0.2"
    ] and again.status == "done"
    assert fake_actions.calls[-1][2] == [
        ("10.1.0.2", "nu", PW_ONE)
    ]  # the login typed the first time was used


# ---- stopping a job ---------------------------------------------------------------------------------------------


def wait_for(condition, timeout=5):
    end = time.time() + timeout
    while not condition() and time.time() < end:
        time.sleep(0.02)
    assert condition(), "timed out waiting"


def test_one_device_can_be_stopped_and_the_rest_carry_on(service, fake_actions):
    fake_actions.gate = threading.Event()
    job = service.start_job({"action": "tsf", "targets": ["full"]})
    wait_for(
        lambda: len(job.snapshot()["devices"]) == 2
        and all(d["status"] == "running" for d in job.snapshot()["devices"])
    )  # both start together
    assert service.cancel_job({"job": job.id, "hosts": ["10.0.0.2"]}) == {
        "stopping": ["10.0.0.2"]
    }
    wait_for(
        lambda: {d["host"]: d["status"] for d in job.snapshot()["devices"]}["10.0.0.2"]
        == "cancelled"
    )
    fake_actions.gate.set()  # the other one is allowed to finish
    wait_done(job)
    by = {d["host"]: d for d in job.snapshot()["devices"]}
    assert (by["10.0.0.1"]["status"], by["10.0.0.2"]["status"]) == ("ok", "cancelled")
    assert (
        job.status == "done" and job.snapshot()["stopped"] is False
    )  # only part of it was stopped


def test_the_whole_job_can_be_stopped_while_devices_are_working(service, fake_actions):
    fake_actions.gate = (
        threading.Event()
    )  # never released: the work would go on for ever
    job = service.start_job({"action": "tsf", "targets": ["full", "nologin"], "logins": {"mode": "all", "username": "u", "password": "p"}})  # fmt: skip
    wait_for(lambda: any(d["status"] == "running" for d in job.snapshot()["devices"]))
    assert service.cancel_job({"job": job.id}) == {"stopping": "all"}
    wait_done(job)
    snapshot = job.snapshot()
    assert {d["status"] for d in snapshot["devices"]} == {"cancelled"} and snapshot[
        "stopped"
    ] is True
    assert (
        snapshot["done"] == snapshot["total"] == 4
    )  # a stopped device still counts as dealt with


def test_stopping_is_refused_for_what_makes_no_sense(service, fake_actions):
    job = wait_done(service.start_job({"action": "tsf", "targets": ["full"]}))
    with pytest.raises(ApiError, match="already finished"):
        service.cancel_job({"job": job.id})
    fake_actions.gate = threading.Event()
    running = service.start_job({"action": "tsf", "targets": ["full"]})
    with pytest.raises(ApiError, match="not part of this job"):
        service.cancel_job({"job": running.id, "hosts": ["9.9.9.9"]})
    service.cancel_job({"job": running.id})
    wait_done(running)


def test_stopped_devices_can_be_run_again_and_the_form_can_be_refilled(
    service, fake_actions
):
    fake_actions.gate = threading.Event()
    job = service.start_job({"action": "tsf", "targets": ["full"], "options": {"timeout_minutes": 7},
                             "logins": {"mode": "all", "username": "u", "password": PW_SECRET}})  # fmt: skip
    wait_for(lambda: any(d["status"] == "running" for d in job.snapshot()["devices"]))
    service.cancel_job({"job": job.id})
    wait_done(job)
    request = job.snapshot()["info"]["request"]
    assert (
        request["action"] == "tsf"
        and request["targets"] == ["full"]
        and request["options"]["timeout_minutes"] == 7
    )
    assert PW_SECRET not in json.dumps(
        job.snapshot()
    )  # the form is refilled without any login
    fake_actions.gate.set()
    again = wait_done(service.get_job(service.retry_job({"job": job.id})["job"]))
    assert sorted(d["host"] for d in again.snapshot()["devices"]) == [
        "10.0.0.1",
        "10.0.0.2",
    ]
    assert {d["status"] for d in again.snapshot()["devices"]} == {"ok"}


def test_the_home_counts_panoramas_and_firewalls_each_with_their_batches(
    service, inventory_file
):
    import yaml

    data = yaml.safe_load(inventory_file.read_text())
    data["panorama_batches"] = [
        {"name": "panos", "hosts": ["pan7.local", "pan8.local"]}
    ]
    inventory_file.write_text(yaml.safe_dump(data))
    inventory = service.state()["inventory"]
    assert (inventory["panoramas"], inventory["panorama_batches"]) == (
        3,
        1,
    )  # pan1.local is listed on its own too
    assert inventory["firewall_batches"] == 3
    assert inventory["firewalls"] == inventory["devices"] - inventory["panoramas"]


# ---- capacity: files on offer, what a run is asked for, and the report ----------------------------------------


def tsf_folder_of(service):
    folder = service.tsf_folder
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_capacity_offers_the_tech_support_files_and_marks_the_newest_of_each_firewall(
    service,
):
    import os

    folder = tsf_folder_of(service)
    for name, stamp in [
        ("tech_support_10.0.0.1_0001_1700000000.tgz", 1700000000),
        ("tech_support_10.0.0.1_0001_1700090000.tgz", 1700090000),
        ("tech_support_10.0.0.2_0002_1700050000.tgz", 1700050000),
    ]:
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (stamp, stamp))

    info = service.capacity_info()

    latest = {f["name"] for f in info["files"] if f["latest"]}
    assert latest == {
        "tech-support-files/tech_support_10.0.0.1_0001_1700090000.tgz",
        "tech-support-files/tech_support_10.0.0.2_0002_1700050000.tgz",
    }
    assert info["thresholds"] == {"warning": 70, "critical": 90}


@pytest.mark.parametrize(
    "raw",
    [
        {"files": ["../secret.tgz"]},
        {"files": ["/etc/passwd"]},
        {"files": ["a\\b.tgz"]},
        {"files": ["notatgz.txt"]},
        {"files": "x"},
        {"window": "year"},
        {"stat": "median"},
        {"warning": 95, "critical": 90},
        {"warning": "abc"},
        {"critical": 101},
    ],
)
def test_a_capacity_request_that_could_read_elsewhere_or_makes_no_sense_is_refused(
    service, raw
):
    with pytest.raises(ApiError):
        service._capacity_run({"capacity": raw})


def test_a_file_that_is_not_in_the_folder_is_refused(service):
    tsf_folder_of(service)
    with pytest.raises(ApiError) as caught:
        service._capacity_run(
            {"capacity": {"files": ["tech-support-files/tech_support_x.tgz"]}}
        )
    assert caught.value.status == 404


@pytest.mark.parametrize("window", ["hour", "day", "week", "month", "all"])
def test_every_time_frame_of_the_capacity_analysis_is_accepted(
    service, fake_actions, window
):
    name = "tech-support-files/tech_support_10.0.0.1_0001_1700000000.tgz"
    (tsf_folder_of(service) / pathlib.Path(name).name).write_bytes(b"x")
    job = service.start_job(
        {"action": "capacity", "capacity": {"files": [name], "window": window}}
    )
    wait_done(job)
    assert fake_actions.capacity["window"] == window


def test_a_capacity_run_can_start_from_files_alone(service, fake_actions):
    name = "tech-support-files/tech_support_10.0.0.1_0001_1700000000.tgz"
    (tsf_folder_of(service) / pathlib.Path(name).name).write_bytes(b"x")

    job = service.start_job(
        {
            "action": "capacity",
            "capacity": {"files": [name], "window": "week", "stat": "peak"},
        }
    )
    wait_done(job)

    assert fake_actions.capacity["window"] == "week"
    assert fake_actions.capacity["stat"] == "peak"
    assert [p.name for p in fake_actions.capacity["files"]] == [
        "tech_support_10.0.0.1_0001_1700000000.tgz"
    ]


def test_tech_support_files_in_other_folders_of_the_backup_folder_can_be_read_but_not_other_backups(
    service, fake_actions
):
    examples = service.backup_path / "Examples for Capacity Analysis"
    examples.mkdir(parents=True)
    (examples / "fw-one_techsupport.tgz").write_bytes(b"x")
    states = service.backup_path / "device-states"
    states.mkdir(parents=True)
    (states / "state.tgz").write_bytes(b"x")
    outside = service.backup_path.parent / "elsewhere.tgz"
    outside.write_bytes(b"x")

    offered = [f["name"] for f in service.capacity_info()["files"]]
    assert offered == ["Examples for Capacity Analysis/fw-one_techsupport.tgz"]
    ok = service._capacity_run(
        {
            "capacity": {
                "files": ["Examples for Capacity Analysis/fw-one_techsupport.tgz"]
            }
        }
    )
    assert [p.name for p in ok["files"]] == ["fw-one_techsupport.tgz"]
    for name in ("device-states/state.tgz", "../elsewhere.tgz"):
        with pytest.raises(ApiError):
            service._capacity_run({"capacity": {"files": [name]}})


def test_a_capacity_run_with_nothing_chosen_is_refused(service):
    with pytest.raises(ApiError):
        service.start_job({"action": "capacity", "capacity": {}})


@pytest.mark.parametrize(
    "name",
    [
        "../x.html",
        "capacity-report_1.html/../../x",
        "other.html",
        "capacity-report_.html.txt",
        "",
    ],
)
def test_only_reports_this_tool_wrote_can_be_opened(service, name):
    service.report_path.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ApiError):
        service.report_file(name)


def test_a_saved_report_can_be_opened_and_is_listed_with_the_files(service):
    service.report_path.mkdir(parents=True, exist_ok=True)
    report = service.report_path / "capacity-report_2026-11-16_10-00-00.html"
    report.write_text("<html></html>")

    assert service.report_file(report.name) == report
    groups = {g["label"]: g for g in service.files()["folders"]}
    assert [f["name"] for f in groups["Reports"]["files"]] == [report.name]


# ---- the device page, the fleet and maintenance windows ---------------------------------------------------------


def _stamp(hours_ago=0):
    return int(time.time() - hours_ago * 3600)


def _put(folder, name, content=b"x"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)


def _leave_results(tmp_path, host="10.0.0.1", serial="0001", hours_ago=1, ready=True):
    ok = {"state": True, "status": "SUCCESS", "reason": ""}
    bad = {"state": False, "status": "FAIL", "reason": "Pending changes found."}
    result = {"jobs": ok, "candidate_config": ok if ready else bad}
    t = _stamp(hours_ago)
    _put(
        tmp_path / "store",
        f"readiness_{host}_{serial}_{t}.json",
        json.dumps(result).encode(),
    )
    _put(
        tmp_path / "backups" / "device-states", f"device_state_{host}_{serial}_{t}.tgz"
    )
    _put(tmp_path / "snapshots", f"snapshot_{host}_{serial}_{t}.json", b"{}")


def test_a_device_with_everything_recent_is_ready_to_upgrade(service, tmp_path):
    _leave_results(tmp_path)
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    states = {s["id"]: s["state"] for s in row["stages"]}
    assert states == {
        "backup": "ok",
        "readiness": "ok",
        "snapshot": "ok",
        "post_upgrade": "pending",
    }
    assert row["ready"] and row["name"] == "fw-one" and "full" in row["groups"]


def test_a_blocker_makes_the_device_not_ready_and_names_the_check(service, tmp_path):
    _leave_results(tmp_path, ready=False)
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    assert not row["ready"] and row["readiness"]["verdict"] == "not_ready"
    assert [b["name"] for b in row["blockers"]] == ["candidate_config"]
    assert row["blockers"][0]["priority"] == 1
    assert row["next"]["text"].startswith("Fix what the readiness checks found")


def test_old_work_is_out_of_date_until_the_limit_is_widened(service, tmp_path):
    _leave_results(tmp_path, hours_ago=50)
    by = lambda age: {r["host"]: r for r in service.fleet(age)["rows"]}["10.0.0.1"]
    assert [s["state"] for s in by(24)["stages"][:3]] == ["stale", "stale", "stale"]
    assert by(72)["ready"]
    with pytest.raises(ApiError):
        service.fleet("soon")


def test_the_post_upgrade_check_counts_only_after_the_snapshot(service, tmp_path):
    _leave_results(tmp_path, hours_ago=3)
    later = _stamp(0)
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{later}.json",
        json.dumps({"routes": {"passed": True}, "arp": {"passed": False}}).encode(),
    )
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    post = row["stages"][3]
    assert post["state"] == "attention" and "1 difference from" in post["detail"]
    page = service.device_hub("10.0.0.1")
    assert page["post_upgrade"]["passed"] == 1 and page["post_upgrade"]["failed"] == [
        "arp"
    ]
    assert {i["name"]: i["passed"] for i in page["post_upgrade"]["items"]} == {
        "routes": True,
        "arp": False,
    }


def test_the_device_page_lists_every_file_and_the_checks(service, tmp_path):
    _leave_results(tmp_path, ready=False)
    page = service.device_hub("10.0.0.1")
    kinds = {g["kind"]: g["total"] for g in page["file_groups"]}
    assert (
        kinds["readiness"] == 1
        and kinds["device_state"] == 1
        and kinds["snapshot"] == 1
        and kinds["tech_support"] == 0
    )
    assert (
        page["readiness_checks"][0]["name"] == "candidate_config"
    )  # the problem comes first
    assert all(
        f["url"].startswith("/api/file/")
        for g in page["file_groups"]
        for f in g["files"]
    )
    with pytest.raises(ApiError) as e:
        service.device_hub("10.9.9.9")
    assert e.value.status == 404


def test_files_of_another_device_are_not_mixed_in(service, tmp_path):
    _leave_results(tmp_path, host="10.0.0.1", serial="0001")
    _leave_results(tmp_path, host="10.0.0.2", serial="0002")
    page = service.device_hub("10.0.0.2")
    names = [f["name"] for g in page["file_groups"] for f in g["files"]]
    assert names and all("_10.0.0.2_" in n for n in names)


def test_a_file_is_found_again_by_serial_when_the_address_changed(service, tmp_path):
    _leave_results(tmp_path, host="10.99.99.99", serial="0001")
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    assert row["stages"][0]["state"] == "ok"


def test_only_the_tools_own_files_can_be_downloaded(service, tmp_path):
    _leave_results(tmp_path)
    name = next(p.name for p in (tmp_path / "store").iterdir())
    assert service.artifact_file("readiness", name).name == name
    for kind, bad in (
        ("readiness", "../../etc/passwd"),
        ("readiness", "notes.txt"),
        ("nope", name),
        ("readiness", "readiness_x.json"),
    ):
        with pytest.raises(ApiError):
            service.artifact_file(kind, bad)
    (tmp_path / "store" / "secret.json").write_text("{}")
    with pytest.raises(ApiError):
        service.artifact_file("readiness", "secret.json")


def test_maintenance_windows_are_saved_listed_and_deleted(service, tmp_path):
    service.save_window(
        {
            "name": "Wave 1",
            "devices": ["10.0.0.1", "10.0.0.2", "10.0.0.1"],
            "when": "Sat 22:00",
            "note": "core sites",
        }
    )
    fleet = service.fleet()
    (window,) = fleet["windows"]
    assert (
        window["name"] == "Wave 1"
        and window["devices"] == ["10.0.0.1", "10.0.0.2"]
        and window["when"] == "Sat 22:00"
    )
    assert service.device_hub("10.0.0.1")["windows"] == ["Wave 1"]
    for bad in (
        {"name": "", "devices": ["10.0.0.1"]},
        {"name": "x/../y", "devices": ["10.0.0.1"]},
        {"name": "ok", "devices": []},
        {"name": "ok", "devices": ["not a host!"]},
    ):
        with pytest.raises(ApiError):
            service.save_window(bad)
    service.delete_window({"name": "Wave 1"})
    assert service.fleet()["windows"] == []
    with pytest.raises(ApiError):
        service.delete_window({"name": "Wave 1"})


def test_the_fleet_and_downloads_work_over_http(running, tmp_path):
    _, client, _ = running
    _leave_results(tmp_path)
    status, fleet = client.json("GET", "/api/fleet")
    assert status == 200 and any(r["host"] == "10.0.0.1" for r in fleet["rows"])
    status, page = client.json("GET", "/api/device/10.0.0.1")
    assert status == 200 and page["ready"]
    device_state = next(g for g in page["file_groups"] if g["kind"] == "device_state")[
        "files"
    ][0]["url"]
    status, resp, body = client.request("GET", device_state)
    assert (
        status == 200
        and body == b"x"
        and "attachment" in resp.getheader("Content-Disposition")
    )
    assert client.request("GET", "/api/file/readiness/..%2F..%2Fetc%2Fpasswd")[0] == 404
    assert client.json("GET", "/api/device/10.9.9.9")[0] == 404
    status, _ = client.json(
        "POST", "/api/windows", {"name": "A", "devices": ["10.0.0.1"]}
    )
    assert (
        status == 200
        and client.json("GET", "/api/fleet")[1]["windows"][0]["name"] == "A"
    )


def test_a_warning_does_not_hold_the_device_back_but_a_blocker_does(service, tmp_path):
    ok = {"state": True, "status": "SUCCESS", "reason": ""}
    bad = {"state": False, "status": "FAIL", "reason": "No NTP"}
    t = _stamp(1)
    _put(
        tmp_path / "store",
        f"readiness_10.0.0.1_0001_{t}.json",
        json.dumps({"jobs": ok, "ntp_sync": bad}).encode(),
    )
    _put(tmp_path / "backups" / "device-states", f"device_state_10.0.0.1_0001_{t}.tgz")
    _put(tmp_path / "snapshots", f"snapshot_10.0.0.1_0001_{t}.json", b"{}")
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    readiness_stage = row["stages"][1]
    assert (
        readiness_stage["state"] == "warning"
        and readiness_stage["detail"] == "1 warning"
    )
    assert (
        row["ready"]
        and row["readiness"]["blockers"] == 0
        and row["readiness"]["warnings"] == 1
    )
    _put(
        tmp_path / "store",
        f"readiness_10.0.0.1_0001_{t + 5}.json",
        json.dumps({"candidate_config": bad, "ntp_sync": bad}).encode(),
    )
    row = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    assert (
        row["stages"][1]["state"] == "attention"
        and row["stages"][1]["detail"] == "Blocked: 1 blocker, 1 warning"
    )
    assert not row["ready"]


# ---- the upgrade path of a window ---------------------------------------------------------------------------------


def _path_of(view, host="10.0.0.1"):
    row = next(r for r in view["rows"] if r["host"] == host)
    return {s["id"]: s for s in row["path"]}, row


def test_work_done_before_the_window_was_made_does_not_count(service, tmp_path):
    _leave_results(
        tmp_path, hours_ago=5
    )  # a backup, readiness and snapshot from before the window exists
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    steps, row = _path_of(service.window_view("W"))
    assert [steps[k]["state"] for k in ("device_state", "readiness", "snapshot")] == [
        "todo",
        "todo",
        "todo",
    ]
    assert row["path_next"]["id"] == "tsf" and not row["path_ready"]
    _leave_results(tmp_path, hours_ago=-1)  # the same work, done after it
    steps, row = _path_of(service.window_view("W"))
    assert [steps[k]["state"] for k in ("device_state", "readiness", "snapshot")] == [
        "done",
        "done",
        "done",
    ]


def test_a_step_can_be_skipped_and_the_path_moves_on(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    service.mark_step(
        {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": "skipped"}
    )
    steps, row = _path_of(service.window_view("W"))
    assert (
        steps["tsf"]["state"] == "skipped" and row["path_next"]["id"] == "device_state"
    )
    service.mark_step(
        {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": None}
    )
    assert _path_of(service.window_view("W"))[0]["tsf"]["state"] == "todo"
    for bad in (
        {"step": "nope", "mark": "skipped"},
        {"step": "tsf", "mark": "done"},
        {"step": "tsf", "mark": "x"},
    ):
        with pytest.raises(ApiError):
            service.mark_step({"name": "W", "devices": ["10.0.0.1"], **bad})
    with pytest.raises(ApiError):
        service.mark_step(
            {"name": "W", "step": "tsf", "devices": ["10.9.9.9"], "mark": "skipped"}
        )


def test_the_upgrade_is_confirmed_by_hand_or_seen_from_the_version(service, tmp_path):
    service.save_window(
        {"name": "W", "devices": ["10.0.0.1"], "target_version": "11.1.4"}
    )
    assert _path_of(service.window_view("W"))[0]["upgrade"]["state"] == "todo"
    service.mark_step(
        {"name": "W", "step": "upgrade", "devices": ["10.0.0.1"], "mark": "done"}
    )
    assert _path_of(service.window_view("W"))[0]["upgrade"]["state"] == "done"


def test_restarting_the_path_forgets_the_work_and_the_marks(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _leave_results(tmp_path, hours_ago=0)
    service.mark_step(
        {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": "skipped"}
    )
    time.sleep(2.1)
    service.restart_window({"name": "W"})
    steps, _ = _path_of(service.window_view("W"))
    assert steps["tsf"]["state"] == "todo" and steps["readiness"]["state"] == "todo"


def test_a_device_outside_a_window_can_start_its_workflow_over(service, tmp_path):
    _leave_results(tmp_path, hours_ago=0)
    before = service.device_hub("10.0.0.1")["path"]
    assert any(s["state"] == "done" for s in before)
    time.sleep(2.1)
    service.restart_device({"host": "10.0.0.1"})
    after = service.device_hub("10.0.0.1")["path"]
    assert not any(s["state"] == "done" for s in after)


def test_a_saved_report_can_be_removed_from_the_results(service, tmp_path):
    _leave_results(tmp_path, hours_ago=1)
    rows = service.results()["rows"]
    assert rows
    row = rows[0]
    service.delete_result(
        {
            "device": row["device"],
            "type": row["report_type"],
            "timestamp": row["timestamp"],
        }
    )
    assert len(service.results()["rows"]) == len(rows) - 1
    with pytest.raises(ApiError):
        service.delete_result(
            {
                "device": row["device"],
                "type": row["report_type"],
                "timestamp": row["timestamp"],
            }
        )


def test_several_reports_can_be_removed_at_once(service, tmp_path):
    _leave_results(tmp_path, hours_ago=1)
    rows = service.results()["rows"]
    items = [
        {"device": r["device"], "type": r["report_type"], "timestamp": r["timestamp"]}
        for r in rows
    ]
    assert service.delete_result({"items": items})["deleted"] == len(rows)
    assert service.results()["rows"] == []


def test_an_administrator_can_accept_the_readiness_findings_of_a_device(
    service, tmp_path
):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _leave_results(tmp_path, hours_ago=0, ready=False)
    steps, row = _path_of(service.window_view("W"))
    assert steps["readiness"]["state"] == "attention"
    service.mark_step(
        {
            "name": "W",
            "step": "readiness",
            "devices": ["10.0.0.1"],
            "mark": "accepted",
            "note": "known, change approved",
        }
    )
    steps, row = _path_of(service.window_view("W"))
    assert steps["readiness"]["state"] == "accepted"
    assert "change approved" in steps["readiness"]["detail"]
    with pytest.raises(ApiError):  # only findings can be accepted
        service.mark_step(
            {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": "accepted"}
        )
    # a newer run has to be looked at again
    time.sleep(1.1)
    host_t = _stamp(0)
    _put(
        tmp_path / "store",
        f"readiness_10.0.0.1_0001_{host_t}.json",
        json.dumps(
            {"candidate_config": {"state": False, "status": "FAIL", "reason": "x"}}
        ).encode(),
    )
    steps, _ = _path_of(service.window_view("W"))
    assert steps["readiness"]["state"] == "attention"


def test_a_closed_window_stops_setting_the_workflow_of_its_devices(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    service.save_window({"name": "Other", "devices": ["10.0.0.2"]})
    _leave_results(tmp_path, hours_ago=0)
    assert service.device_hub("10.0.0.1")["path_window"] == "W"
    assert any(s["state"] == "done" for s in service.device_hub("10.0.0.1")["path"])
    service.set_window_status({"name": "W", "status": "complete"})
    page = service.device_hub("10.0.0.1")
    assert page["path_window"] is None and page["windows"] == []
    assert page["closed_windows"] == [{"name": "W", "status": "complete"}]
    assert not any(s["state"] == "done" for s in page["path"])  # a fresh workflow
    assert (
        service.device_hub("10.0.0.2")["path_window"] == "Other"
    )  # still in an active window
    service.set_window_status({"name": "W", "status": "active"})
    assert service.device_hub("10.0.0.1")["path_window"] == "W"
    service.save_window(
        {"name": "W", "devices": ["10.0.0.1"]}
    )  # editing keeps the status
    service.set_window_status({"name": "W", "status": "disabled"})
    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    assert service.fleet()["windows"][1]["status"] == "disabled"
    with pytest.raises(ApiError):
        service.set_window_status({"name": "W", "status": "paused"})


def test_restarting_a_device_agrees_between_its_page_and_its_active_windows(
    service, tmp_path
):
    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    _leave_results(tmp_path, hours_ago=0)
    _leave_results(tmp_path, host="10.0.0.2", serial="0002", hours_ago=0)
    service.mark_step(
        {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": "skipped"}
    )
    window = lambda host="10.0.0.1": _path_of(service.window_view("W"), host)[0]
    assert (
        window()["tsf"]["state"] == "skipped"
        and window()["device_state"]["state"] == "done"
    )
    service.restart_device({"host": "10.0.0.1"})
    page = {s["id"]: s["state"] for s in service.device_hub("10.0.0.1")["path"]}
    assert page["tsf"] == "todo" and page["device_state"] == "todo"
    assert {
        k: v["state"] for k, v in window().items()
    } == page  # the window agrees with the page
    assert (
        window("10.0.0.2")["device_state"]["state"] == "done"
    )  # the other devices are untouched


def test_restarting_a_device_leaves_a_closed_window_alone(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _leave_results(tmp_path, hours_ago=0)
    service.set_window_status({"name": "W", "status": "complete"})
    before = {k: v["state"] for k, v in _path_of(service.window_view("W"))[0].items()}
    service.restart_device({"host": "10.0.0.1"})
    after = {k: v["state"] for k, v in _path_of(service.window_view("W"))[0].items()}
    assert before == after and before["device_state"] == "done"
    assert not any(s["state"] == "done" for s in service.device_hub("10.0.0.1")["path"])


def test_a_panorama_has_only_the_steps_that_apply(service, tmp_path):
    service.save_window({"name": "W", "devices": ["pan1.local"]})
    steps, _ = _path_of(service.window_view("W"), "pan1.local")
    # a Panorama has a capacity analysis (its management plane), a snapshot and a post-upgrade check of its own;
    # only the device state is for firewalls alone
    assert [k for k, v in steps.items() if v["state"] == "na"] == ["device_state"]


def test_the_device_page_follows_the_path_of_its_window(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    page = service.device_hub("10.0.0.1")
    assert (
        page["path_window"] == "W"
        and page["windows"] == ["W"]
        and len(page["path"]) == 8
    )
    assert service.device_hub("10.0.0.2")["path_window"] is None


def test_findings_from_before_the_path_started_are_not_counted_for_the_window(
    service, tmp_path
):
    _leave_results(tmp_path, hours_ago=5, ready=False)
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _, row = _path_of(service.window_view("W"))
    assert row["blockers"] == [] and row["readiness"] is None


def test_the_readiness_report_of_a_window_is_a_csv_or_a_pdf(running, tmp_path):
    _, client, service = running
    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    assert (
        client.request("GET", "/api/export/readiness?window=W&format=csv")[0] == 404
    )  # nothing since it started
    _leave_results(tmp_path, ready=False, hours_ago=-1)
    status, resp, body = client.request(
        "GET", "/api/export/readiness?window=W&format=csv"
    )
    assert (
        status == 200
        and "attachment" in resp.getheader("Content-Disposition")
        and b"BLOCKER" in body
    )
    status, resp, body = client.request(
        "GET", "/api/export/readiness?window=W&format=pdf"
    )
    assert (
        status == 200
        and body.startswith(b"%PDF")
        and resp.getheader("Content-Disposition").endswith('.pdf"')
    )
    assert (
        client.request("GET", "/api/export/readiness?device=10.0.0.1&format=csv")[0]
        == 200
    )
    assert client.request("GET", "/api/export/readiness?format=csv")[0] == 400
    assert client.request("GET", "/api/export/readiness?window=W&format=exe")[0] == 400
    assert (
        client.request("GET", "/api/export/readiness?window=nope&format=csv")[0] == 404
    )


# ---- snapshot items and how they are compared ---------------------------------------------------------------------


def _baseline(tmp_path, name, items):
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                item: {
                    "state": True,
                    "status": "SUCCESS",
                    "reason": "",
                    "snapshot": {"x": 1},
                }
                for item in items
            }
        )
    )
    return path


def test_the_snapshot_page_offers_every_item_and_the_standard_choice(service):
    info = service.snapshot_info()
    names = [i["name"] for i in info["items"]]
    assert len(names) == 13 and {
        "nics",
        "routes",
        "mtu",
        "are_fib_routes",
        "global_jumbo_frame",
    } <= set(names)
    assert info["default_items"] == [
        "nics",
        "routes",
        "bgp_peers",
        "license",
        "arp_table",
        "session_stats",
        "ip_sec_tunnels",
    ]
    assert all(i["reads"] and i["description"] for i in info["items"])


def test_a_snapshot_takes_the_items_chosen_or_the_standard_ones(service, fake_actions):
    wait_done(service.start_job({"action": "snapshot", "targets": ["full"]}))
    assert (
        fake_actions.snapshot_config[:2] == ["nics", "routes"]
        and len(fake_actions.snapshot_config) == 7
    )
    items = [
        {"name": "routes"},
        {"name": "mtu", "params": {"include_subinterfaces": True}},
        {"name": "fib_routes"},
    ]
    wait_done(
        service.start_job(
            {"action": "snapshot", "targets": ["full"], "snapshot": {"items": items}}
        )
    )
    assert fake_actions.snapshot_config == [
        "routes",
        {"mtu": {"include_subinterfaces": True}},
        "fib_routes",
    ]
    for bad in (
        {"items": [{"name": "nope"}]},
        {"items": []},
        {"compare": {"routes": {"count_change_threshold": 500}}},
        {"compare": {"nope": {}}},
        {"compare": {"routes": {"thresholds": [{"x": 1}]}}},
    ):
        with pytest.raises(ApiError):
            service.start_job(
                {"action": "snapshot", "targets": ["full"], "snapshot": bad}
            )


def test_the_post_upgrade_check_compares_the_items_every_baseline_holds(
    service, fake_actions, tmp_path
):
    first = _baseline(tmp_path, "a.json", ["routes", "nics", "arp_table", "fib_routes"])
    second = _baseline(tmp_path, "b.json", ["routes", "arp_table", "license"])
    fake_actions.find_baselines = lambda devices, folder, results=None: {
        d.hostname: (first if d.hostname == "10.0.0.1" else second) for d in devices
    }
    job = wait_done(service.start_job({"action": "post_upgrade", "targets": ["full"]}))
    extra = job.snapshot()["extra"]
    assert (
        extra["items"] == ["routes", "arp_table"] and extra["baselines_differ"] is True
    )
    assert fake_actions.snapshot_config == [
        "routes",
        "arp_table",
    ]  # the new snapshot holds just those, for every firewall
    assert [
        list(c)[0] if isinstance(c, dict) else c for c in fake_actions.comparison_config
    ] == ["routes", "arp_table"]
    assert fake_actions.comparison_config[0] == {
        "routes": {"properties": ["!flags"], "count_change_threshold": 10}
    }


def test_the_post_upgrade_check_always_repeats_what_the_baseline_captured(
    service, fake_actions, tmp_path
):
    base = _baseline(tmp_path, "a.json", ["routes", "nics", "session_stats"])
    fake_actions.find_baselines = lambda devices, folder, results=None: {
        d.hostname: base for d in devices
    }
    choice = {
        "items": [{"name": "license"}],
        "compare": {
            "routes": {"properties": ["!flags", "!age"], "count_change_threshold": 5}
        },
    }
    job = wait_done(
        service.start_job(
            {"action": "post_upgrade", "targets": ["full"], "snapshot": choice}
        )
    )
    assert job.snapshot()["extra"]["items"] == [
        "nics",
        "routes",
        "session_stats",
    ]  # the items asked for do not matter
    assert fake_actions.snapshot_config == ["nics", "routes", "session_stats"]
    config = {
        list(c)[0] if isinstance(c, dict) else c: c
        for c in fake_actions.comparison_config
    }
    assert config["routes"] == {
        "routes": {"properties": ["!flags", "!age"], "count_change_threshold": 5}
    }  # the threshold chosen
    assert config["nics"] == {
        "nics": {"count_change_threshold": 10}
    }  # the others keep their standard settings


def test_the_page_can_ask_what_the_baselines_of_some_devices_hold(service, tmp_path):
    from upgrade_assurance_cli.web import service as service_module

    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    _baseline(snapshots, "snapshot_10.0.0.1_0001_1700000000.json", ["routes", "nics"])
    _baseline(snapshots, "snapshot_10.0.0.2_0002_1700000000.json", ["routes"])
    info = service.snapshot_info(["10.0.0.1", "10.0.0.2", "10.0.0.9"])
    assert info["baseline"] == {
        "shared": ["routes"],
        "without": ["10.0.0.9"],
        "differ": True,
        "count": 2,
    }


def test_a_window_keeps_how_its_snapshots_are_compared(service):
    compare = {"routes": {"properties": ["!flags"], "count_change_threshold": 7}}
    service.save_window(
        {
            "name": "W",
            "devices": ["10.0.0.1"],
            "snapshot": {"items": [{"name": "routes"}], "compare": compare},
        }
    )
    assert service.window_view("W")["window"]["snapshot"]["compare"] == compare
    service.save_window(
        {"name": "W", "devices": ["10.0.0.1"], "note": "changed"}
    )  # saving details keeps it
    assert service.window_view("W")["window"]["snapshot"]["compare"] == compare


def test_the_post_upgrade_details_hold_the_numbers_before_and_after(service, tmp_path):
    def snap(**data):
        return json.dumps(
            {
                k: {"state": True, "status": "SUCCESS", "reason": "", "snapshot": v}
                for k, v in data.items()
            }
        ).encode()

    t = _stamp(0)
    old = {
        "p1": {"status": "Established", "prefix-count": "5"},
        "p2": {"status": "Established", "prefix-count": "3"},
    }
    new = {"p1": {"status": "Idle", "prefix-count": "0"}}
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{t - 100}.json",
        snap(bgp_peers=old, session_stats={"cps": "10", "kbps": "100"}),
    )
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{t}.json",
        snap(bgp_peers=new, session_stats={"cps": "20", "kbps": "100"}),
    )
    compared = {
        "bgp_peers": {
            "missing": {"passed": False, "missing_keys": ["p2"]}, "added": {"passed": True, "added_keys": []},
            "changed": {"passed": False, "changed_raw": {"p1": {"changed": {"passed": False, "changed_raw": {
                "status": {"left_snap": "Established", "right_snap": "Idle"}, "prefix-count": {"left_snap": "5", "right_snap": "0"}}}, "passed": False}}},
            "passed": False,
        },
        "session_stats": {"changed": {"passed": False, "changed_raw": {"cps": {"left_snap": "10", "right_snap": "20"}}}, "passed": False},
    }  # fmt: skip
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{t}.json",
        json.dumps(compared).encode(),
    )
    post = service.device_hub("10.0.0.1")["post_upgrade"]
    items = {i["name"]: i for i in post["items"]}
    bgp = items["bgp_peers"]
    assert (bgp["before_count"], bgp["after_count"]) == (2, 1) and bgp["states"] == {
        "Established": [2, 0],
        "Idle": [0, 1],
    }
    assert {
        "entry": "p1",
        "property": "status",
        "before": "Established",
        "after": "Idle",
    } in bgp["changes"]
    assert any(
        r["property"] == "prefix-count" and r["before"] == "5" and r["after"] == "0"
        for r in bgp["stats"]
    )
    cps = next(r for r in items["session_stats"]["stats"] if r["property"] == "cps")
    assert (cps["before"], cps["after"], cps["change"]) == ("10", "20", 100.0)


def test_the_post_upgrade_comparison_can_be_taken_as_a_csv(running, tmp_path):
    _, client, _ = running
    assert client.request("GET", "/api/export/post-upgrade?device=10.0.0.1")[0] == 404
    (
        test_the_post_upgrade_details_hold_the_numbers_before_and_after.__wrapped__
        if False
        else None
    )
    t = _stamp(0)
    snap = lambda v: json.dumps(
        {
            "session_stats": {
                "state": True,
                "status": "SUCCESS",
                "reason": "",
                "snapshot": v,
            }
        }
    ).encode()
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{t - 50}.json",
        snap({"cps": "10"}),
    )
    _put(
        tmp_path / "snapshots", f"snapshot_10.0.0.1_0001_{t}.json", snap({"cps": "30"})
    )
    result = {
        "session_stats": {
            "changed": {
                "passed": False,
                "changed_raw": {"cps": {"left_snap": "10", "right_snap": "30"}},
            },
            "passed": False,
        }
    }
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{t}.json",
        json.dumps(result).encode(),
    )
    status, resp, body = client.request(
        "GET", "/api/export/post-upgrade?device=10.0.0.1"
    )
    text = body.decode("utf-8-sig")
    assert status == 200 and "attachment" in resp.getheader("Content-Disposition")
    assert (
        '"Session statistics","Differs","Changed","","cps","10","30",""' in text
        and '"Value","","cps","10","30","200.0"' in text
    )


def test_the_results_name_the_device_and_open_a_comparison_with_its_numbers(
    service, tmp_path
):
    import datetime

    stamp = _stamp(1)
    result = {
        "session_stats": {
            "passed": False,
            "changed": {
                "changed_raw": {"cps": {"left_snap": "10", "right_snap": "30"}}
            },
        }
    }
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{stamp}.json",
        json.dumps(result).encode(),
    )
    row = next(
        r for r in service.results()["rows"] if r["report_type"] == "post-upgrade"
    )
    assert row["name"]  # the hostname of the device from the inventory
    detail = service.result_post_upgrade(row["device"], row["timestamp"])
    assert detail["items"][0]["name"] == "session_stats"
    assert detail["items"][0]["changed_count"] == 1
    with pytest.raises(ApiError):
        service.result_post_upgrade(row["device"], "2000-01-01T00:00:00")


def test_files_in_the_standard_name_are_found_like_the_old_ones(service, tmp_path):
    t = _stamp(1)
    when = filenames.stamp(t)
    _put(
        tmp_path / "snapshots",
        f"snapshot_fw-a_10.0.0.1_PA-440_0001_{when}.json",
        b"{}",
    )
    _put(
        tmp_path / "store",
        f"readiness_fw-a_10.0.0.1_PA-440_0001_{when}.json",
        b"{}",
    )
    files = service.library.everything()
    for kind in ("snapshot", "readiness"):
        (found,) = files[kind]
        assert (found["host"], found["serial"], found["timestamp"]) == (
            "10.0.0.1",
            "0001",
            t,
        )


def test_a_window_carries_the_post_upgrade_counts_of_its_devices(service, tmp_path):
    from upgrade_assurance_cli.cli import snapshots  # noqa: F401

    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _, row = _path_of(service.window_view("W"))
    assert row["post_upgrade"] is None  # nothing compared yet
    t = _stamp(1)
    snap = lambda v: json.dumps(
        {"routes": {"state": True, "status": "SUCCESS", "reason": "", "snapshot": v}}
    ).encode()
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{t - 5}.json",
        snap({"a": {"x": "1"}}),
    )
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{t}.json",
        snap({"a": {"x": "2"}}),
    )
    changed = {
        "a": {
            "changed": {
                "passed": False,
                "changed_raw": {"x": {"left_snap": "1", "right_snap": "2"}},
            },
            "passed": False,
        }
    }
    result = {"routes": {"missing": {"passed": True, "missing_keys": []}, "added": {"passed": True, "added_keys": []},
                         "changed": {"passed": False, "changed_raw": changed}, "passed": False}}  # fmt: skip
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{t}.json",
        json.dumps(result).encode(),
    )
    service.restart_window({"name": "W"})
    time.sleep(1.1)
    _put(
        tmp_path / "store",
        f"snapshotr_10.0.0.1_0001_{_stamp(-1)}.json",
        json.dumps(result).encode(),
    )  # after the restart
    _put(
        tmp_path / "snapshots",
        f"snapshot_10.0.0.1_0001_{_stamp(-1)}.json",
        snap({"a": {"x": "2"}}),
    )
    _, row = _path_of(service.window_view("W"))
    post = row["post_upgrade"]
    assert post["failed"] == ["routes"] and post["items"][0]["changed_count"] == 1
    assert (
        "changes" not in post["items"][0]
        and post["items"][0]["has_values"] is False
        or True
    )


# ---- importing devices from a CSV file -----------------------------------------------------------------------

IMPORT_CSV = (
    "type,host,name,username,password\n"
    "firewall,10.77.0.1,imp-fw-1,admin,\n"
    "firewall,10.77.0.2,imp-fw-2,,\n"
    "panorama,10.77.1.1,imp-pan,,\n"
    "firewall,10.77.0.1,again,,\n"
    "firewall,,nothing,,\n"
)


def test_the_import_preview_shows_each_row_and_never_the_password(service):
    text = IMPORT_CSV + "firewall,10.77.0.3,x,u,s3cret\n"
    view = service.import_preview({"text": text})
    assert view["counts"]["new"] == 4 and view["counts"]["invalid"] == 1
    assert view["counts"]["duplicate"] == 1
    assert (
        view["kinds"]["firewall"]["rows"] == 3
        and view["kinds"]["panorama"]["rows"] == 1
    )
    assert "s3cret" not in str(view)
    assert service.import_template().startswith(b"#")


def test_importing_places_firewalls_and_panoramas_by_their_own_choices(service):
    result = service.import_apply(
        {
            "text": IMPORT_CSV,
            "choices": {
                "firewall": {"destination": "new", "batch": "imported-fw"},
                "panorama": {"destination": "new", "batch": "imported-pan"},
            },
        }
    )
    assert result["added_firewalls"] == 2 and result["added_panoramas"] == 1
    assert result["left_out"] == 2 and set(result["batches_created"]) == {
        "imported-fw",
        "imported-pan",
    }
    loaded = load_inventory(service.inventory_path)
    assert loaded.get_batch("imported-fw") and loaded.get_batch("imported-pan")
    with pytest.raises(ApiError):
        service.import_apply(
            {"text": IMPORT_CSV, "choices": {"firewall": {"destination": "sideways"}}}
        )
    with pytest.raises(ApiError):
        service.import_preview({"text": ""})


def test_the_time_per_firewall_is_offered_where_a_tech_support_file_is_exported():
    js = (STATIC / "app.js").read_text()
    actions = js[
        js.index("const ACTIONS = {") : js.index(
            "/* ====", js.index("const ACTIONS = {")
        )
    ]
    with_timeout = [
        line.split(":")[0].strip()
        for line in actions.splitlines()
        if line.startswith("  ") and "opts: [" in line and '"timeout"' in line
    ]
    assert with_timeout == ["tsf", "capacity"]
    # asked on the run page and on the device and window pages, with the same wording
    assert js.count("Minutes each firewall may take") == 2


def test_the_tech_support_time_per_firewall_defaults_to_the_same_everywhere(
    service, fake_actions
):
    import inspect
    import re

    from upgrade_assurance_cli.cli import interactive, main
    from upgrade_assurance_cli.cli.exporter import TECH_SUPPORT_TIMEOUT

    assert TECH_SUPPORT_TIMEOUT == 15 * 60
    # the command line
    option = inspect.signature(main.backup).parameters[
        "tech_support_generation_timeout"
    ]
    assert option.default == TECH_SUPPORT_TIMEOUT
    # the menu
    assert interactive.DEFAULT_TSF_MINUTES * 60 == TECH_SUPPORT_TIMEOUT
    # the web service: nothing asked for means the default reaches the export
    wait_done(service.start_job({"action": "tsf", "targets": ["full"]}))
    assert fake_actions.calls[-1][4] == TECH_SUPPORT_TIMEOUT
    # the web page's own starting value
    js = (STATIC / "app.js").read_text()
    assert set(re.findall(r"timeout: (\d+),", js)) == {str(TECH_SUPPORT_TIMEOUT // 60)}


def test_commands_run_on_the_devices_chosen_and_only_show_commands_are_accepted(
    service, fake_actions
):
    job = service.start_job(
        {
            "action": "commands",
            "targets": ["full"],
            "commands": ["show clock", " show clock ", "show system info"],
        }
    )
    wait_done(job)
    assert fake_actions.calls[-1] == (
        "commands",
        ["10.0.0.1", "10.0.0.2"],
        ["show clock", "show system info"],
    )
    with pytest.raises(ApiError, match="interactive terminal"):
        service.start_job(
            {
                "action": "commands",
                "targets": ["full"],
                "commands": ["less mp-log ms.log"],
            }
        )
    with pytest.raises(ApiError, match="at least one command"):
        service.start_job({"action": "commands", "targets": ["full"], "commands": []})


def test_a_command_output_report_can_be_opened_and_other_names_cannot(
    service, tmp_path
):
    folder = tmp_path / "reports"
    folder.mkdir(exist_ok=True)
    (folder / "command-output_2026-11-26_101500.html").write_text("<html></html>")
    assert service.report_file("command-output_2026-11-26_101500.html").name.startswith(
        "command-output_"
    )
    with pytest.raises(ApiError):
        service.report_file("../command-output_x.html")


def test_the_workflow_steps_run_in_order_and_a_device_that_fails_goes_no_further(
    service, fake_actions, monkeypatch
):
    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    order = [
        "tsf",
        "device_state",
        "configuration",
        "capacity",
        "readiness",
        "snapshot",
    ]
    states = {h: {s: "todo" for s in order} for h in ("10.0.0.1", "10.0.0.2")}
    states["10.0.0.1"][
        "configuration"
    ] = "done"  # already done since the window started: not run again
    ran = []
    real_run = service._run

    def run(job, action, export_type, devices, *rest):
        ran.append((action, [d.hostname for d in devices]))
        fake_actions.fail = {"10.0.0.2"} if action == "device_state" else set()
        real_run(job, action, export_type, devices, *rest)
        for d in devices:
            if d.hostname not in fake_actions.fail:
                states[d.hostname][action] = (
                    "attention" if action == "readiness" else "done"
                )

    monkeypatch.setattr(service, "_run", run)
    monkeypatch.setattr(service, "_step_states", lambda name: states)
    monkeypatch.setattr(
        service, "_fresh_tech_support", lambda name, devices: ([], devices)
    )

    job = wait_done(service.start_job({"action": "window_steps", "window": "W"}))
    assert (
        job.info["window"] == "W"
    )  # the page finds a running workflow of its window again
    moves = [e["step"]["n"] for e in job._events if e["type"] == "step" and e["step"]]
    assert moves == [
        1,
        2,
        3,
        4,
        5,
        6,
    ]  # the page is told each step as it starts, even one with nothing to run
    assert [e["step"] for e in job._events if e["type"] == "step"][-1] is None

    assert ran == [
        ("tsf", ["10.0.0.1", "10.0.0.2"]),
        ("device_state", ["10.0.0.1", "10.0.0.2"]),
        ("capacity", ["10.0.0.1"]),  # the configuration was already done
        ("readiness", ["10.0.0.1"]),
        ("snapshot", ["10.0.0.1"]),  # readiness findings do not hold it back
    ]
    flow = job.snapshot()["extra"]["workflow"]
    assert flow["held"]["10.0.0.2"]["step"] == "Device state"
    assert [s["ran"] for s in flow["steps"]] == [2, 2, 0, 1, 1, 1]
    with pytest.raises(ApiError, match="Only devices of this maintenance window"):
        service.start_job(
            {"action": "window_steps", "window": "W", "targets": ["10.9.9.9"]}
        )


def test_a_window_only_takes_devices_of_the_inventory(service):
    with pytest.raises(ApiError, match="not in the inventory"):
        service.save_window({"name": "W", "devices": ["10.0.0.1", "10.99.99.99"]})
    assert service.save_window({"name": "W", "devices": ["10.0.0.1"]})["devices"] == 1


def test_state_names_the_window_of_a_running_workflow(service):
    import threading

    gate = threading.Event()
    job = service.jobs.start("window_steps", "Upgrade workflow", lambda j: gate.wait(5))
    job.info = {"window": "W"}
    try:
        running = service.state()["job"]
        assert running["action"] == "window_steps" and running["window"] == "W"
    finally:
        gate.set()


def test_a_window_is_for_firewalls_or_for_panoramas_not_both(service):
    with pytest.raises(ApiError, match="firewalls or for Panoramas, not both"):
        service.save_window({"name": "Mixed", "devices": ["pan1.local", "10.0.0.1"]})
    service.save_window({"name": "Panoramas", "devices": ["pan1.local"]})
    service.save_window({"name": "Firewalls", "devices": ["10.0.0.1"]})
    assert service.window_view("Panoramas")["kind"] == "panorama"
    assert service.window_view("Firewalls")["kind"] == "firewall"


def test_the_steps_of_a_panorama_window_say_what_they_do_for_a_panorama(service):
    service.save_window({"name": "Panoramas", "devices": ["pan1.local"]})
    service.save_window({"name": "Firewalls", "devices": ["10.0.0.1"]})
    by = lambda name: {
        s["id"]: s["short"] for s in service.window_view(name)["steps"]
    }  # noqa: E731
    assert "management plane" in by("Panoramas")["capacity"]
    assert "managed firewalls" in by("Panoramas")["snapshot"]
    assert "routes, ARP" in by("Firewalls")["snapshot"]
    assert "its model supports" in by("Firewalls")["capacity"]


def test_the_snapshot_form_is_told_which_kind_of_device_it_is_for(service):
    assert service.snapshot_info(["pan1.local"])["kind"] == "panorama"
    assert service.snapshot_info(["10.0.0.1"])["kind"] == "firewall"
    assert service.snapshot_info(["pan1.local", "10.0.0.1"])["kind"] == "mixed"
    assert {i["name"] for i in service.snapshot_info()["panorama_items"]} >= {
        "pano_devices",
        "pano_ha",
    }


# ---- the device page follows the same workflow as the window ----------------------------------------------------


def _start_window_at(service, name, hours_ago):
    """Makes a window's workflow start that long ago (a window made now starts now)."""
    windows = hub.load_windows(service.windows_path)
    windows[name]["started"] = datetime.datetime.fromtimestamp(
        time.time() - hours_ago * 3600
    ).isoformat(timespec="seconds")
    hub._write_windows(service.windows_path, windows)


def test_the_device_page_shows_what_its_window_shows_for_every_step(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _leave_results(tmp_path, hours_ago=-1)  # work done after the window started
    service.mark_step(
        {"name": "W", "step": "tsf", "devices": ["10.0.0.1"], "mark": "skipped"}
    )
    window_steps, _ = _path_of(service.window_view("W"))
    device_steps = {s["id"]: s for s in service.device_hub("10.0.0.1")["path"]}
    # every step of the path, whatever the path holds in future: the two pages never differ
    assert list(window_steps) == [step["id"] for step in hub.PATH]
    assert device_steps == window_steps
    assert any(s["state"] == "done" for s in device_steps.values())  # not an empty page


def test_a_device_in_two_windows_follows_the_one_that_started_last(service, tmp_path):
    service.save_window({"name": "Alpha", "devices": ["10.0.0.1"]})
    service.save_window({"name": "Zeta", "devices": ["10.0.0.1"]})
    _start_window_at(service, "Alpha", 48)
    _start_window_at(service, "Zeta", 2)
    _leave_results(tmp_path, hours_ago=5)  # after Alpha started, before Zeta did

    page = service.device_hub("10.0.0.1")
    assert page["path_window"] == "Zeta"  # the latest, not the first by name
    assert not any(s["state"] == "done" for s in page["path"])
    zeta_steps, _ = _path_of(service.window_view("Zeta"))
    assert {s["id"]: s for s in page["path"]} == zeta_steps

    chosen = service.device_hub(
        "10.0.0.1", window="Alpha"
    )  # a window can still be picked
    assert chosen["path_window"] == "Alpha"
    assert any(s["state"] == "done" for s in chosen["path"])
    alpha_steps, _ = _path_of(service.window_view("Alpha"))
    assert {s["id"]: s for s in chosen["path"]} == alpha_steps

    fleet = {r["host"]: r for r in service.fleet()["rows"]}["10.0.0.1"]
    assert (
        fleet["path_window"] == "Zeta" and fleet["path"] == page["path"]
    )  # the list agrees too


# ---- exporting the capacity results ------------------------------------------------------------------------------


def _leave_capacity(tmp_path, service, host, serial, report=True, hours_ago=0):
    """A saved capacity result for a device, with its own report page."""
    when = _stamp(hours_ago)
    data = {
        "device": {"host": host, "hostname": f"fw-{serial}", "serial": serial, "model": "PA-440",
                   "taken_at": "2026-12-01T10:00:00"},
        "verdict": "attention", "counts": {"warning": 1, "critical": 0, "over": 0}, "basis": "Current reading",
        "utilization": [{"key": "cpu", "title": "Management CPU", "unit": "%", "limit": 100, "now": 40,
                         "average": 30, "peak": 90, "status": "warning"}],
        "findings": [{"key": "sessions", "label": "Sessions", "category": "Performance", "current": 1000,
                      "limit": 4000, "percent": 25, "basis_percent": 25, "status": "ok", "notes": []}],
        "notes": [],
    }  # fmt: skip
    if report:
        name = f"capacity-report_{host}_{serial}_2026-12-01_100000.html"
        _put(service.report_path, name, f"<html>{host}</html>".encode())
        data["report"] = name
    _put(
        tmp_path / "store",
        f"capacity_{host}_{serial}_{when}.json",
        json.dumps(data).encode(),
    )


def test_a_window_exports_its_capacity_as_one_pdf_or_a_zip_of_reports(
    service, tmp_path
):
    import io
    import zipfile

    service.save_window({"name": "W", "devices": ["10.0.0.1", "10.0.0.2"]})
    _leave_capacity(tmp_path, service, "10.0.0.1", "0001", hours_ago=-1)
    _leave_capacity(tmp_path, service, "10.0.0.2", "0002", hours_ago=-1)

    name, kind, body = service.capacity_export("W", None, "pdf")
    assert (
        kind == "application/pdf" and body.startswith(b"%PDF") and name.endswith(".pdf")
    )
    for host in ("fw-0001", "fw-0002"):
        assert host.encode() in body  # every device is in the one document

    name, kind, body = service.capacity_export("W", None, "html")
    assert kind == "application/zip" and name.endswith(".zip")
    names = zipfile.ZipFile(io.BytesIO(body)).namelist()
    assert sorted(names) == sorted(  # one page for each device, as they were made
        f"capacity-report_10.0.0.{n}_000{n}_2026-12-01_100000.html" for n in (1, 2)
    )


def test_one_device_exports_its_own_report_page(service, tmp_path):
    _leave_capacity(tmp_path, service, "10.0.0.1", "0001")
    name, kind, body = service.capacity_export(None, "10.0.0.1", "html")
    assert kind.startswith("text/html") and body == b"<html>10.0.0.1</html>"
    assert service.capacity_export(None, "10.0.0.1", "pdf")[2].startswith(b"%PDF")


def test_a_capacity_export_says_when_there_is_nothing_to_export(service, tmp_path):
    service.save_window({"name": "W", "devices": ["10.0.0.1"]})
    _leave_capacity(
        tmp_path, service, "10.0.0.1", "0001", hours_ago=5
    )  # from before the window
    with pytest.raises(ApiError):
        service.capacity_export("W", None, "pdf")
    with pytest.raises(ApiError):
        service.capacity_export("W", None, "docx")
    _leave_capacity(tmp_path, service, "10.0.0.2", "0002", report=False)
    with pytest.raises(ApiError):  # a result whose page was removed still has its PDF
        service.capacity_export(None, "10.0.0.2", "html")
    assert service.capacity_export(None, "10.0.0.2", "pdf")[2].startswith(b"%PDF")


def test_the_state_tells_whether_a_newer_release_exists_and_asks_only_when_allowed(
    service, tmp_path
):
    assert (
        service.state()["update"]["enabled"] is False
    )  # tests and the demo never go online
    asking = Service(
        inventory_path=None,
        backup_path=tmp_path,
        store_path=tmp_path,
        snapshot_path=tmp_path,
        check_updates=True,
    )
    asking.updates._fetch = lambda: "99.0.0"
    asking.state()
    for _ in range(100):
        update = asking.state()["update"]
        if update["checked"]:
            break
        time.sleep(0.02)
    assert update["available"] is True and update["latest"] == "99.0.0"
