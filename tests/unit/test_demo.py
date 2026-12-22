import time

import pytest

from upgrade_assurance_cli.web import demo_fleet, hub
from upgrade_assurance_cli.web.demo import create_demo_service


@pytest.fixture(scope="module")
def service():
    return create_demo_service()


def _rows(service, window):
    view = service.window_view(window)
    return {r["host"]: r for r in (view.get("devices") or view.get("rows"))}


def _wait(job, timeout=30):
    end = time.time() + timeout
    while job.status == "running" and time.time() < end:
        time.sleep(0.05)
    assert job.status == "done", job.error
    return job.snapshot()


def test_the_demo_starts_with_a_window_for_firewalls_and_one_for_panoramas(service):
    windows = hub.load_windows(service.windows_path)
    assert set(windows) == {demo_fleet.FIREWALL_WINDOW, demo_fleet.PANORAMA_WINDOW}
    assert windows[demo_fleet.FIREWALL_WINDOW]["target_version"] == "12.1.10-h7"
    assert len(windows[demo_fleet.FIREWALL_WINDOW]["devices"]) == 14


def test_the_firewalls_are_a_mix_of_platforms_and_ha_states():
    models = {d.model for d in demo_fleet.FIREWALLS}
    roles = {d.role for d in demo_fleet.FIREWALLS}
    modes = {d.mode for d in demo_fleet.FIREWALLS if d.role != "standalone"}
    assert len(models) >= 6 and "PA-VM" in models
    assert roles == {"active", "passive", "standalone", "attention"}
    assert modes == {"Active-Passive", "Active-Active"}
    assert len({d.serial for d in demo_fleet.BY_HOST.values()}) == len(
        demo_fleet.BY_HOST
    )


def test_the_devices_are_at_different_points_of_the_path(service):
    rows = _rows(service, demo_fleet.FIREWALL_WINDOW)
    state = lambda host: [s["state"] for s in rows[host]["path"]]  # noqa: E731
    assert set(state("10.20.5.52")) == {"done"}  # upgraded and compared
    assert state("10.20.5.51")[:6] == ["done"] * 6 and state("10.20.5.51")[6] == "todo"
    assert state("10.20.6.62")[0] == "todo" and state("10.20.6.62")[4] == "attention"
    assert set(state("10.20.3.34")) == {"todo"}  # nothing yet
    panoramas = _rows(service, demo_fleet.PANORAMA_WINDOW)
    assert [s["state"] for s in panoramas["10.20.0.1"]["path"]][1] == "na"


def test_the_comparison_after_an_upgrade_finds_what_went_missing(service):
    routes = {
        i["name"]: i for i in service.result_post_upgrade("10.20.1.12", "")["items"]
    }["routes"]
    assert routes["passed"] is False and routes["missing_count"] == 1
    assert routes["after_count"] == routes["before_count"] - 1

    items = {
        i["name"]: i for i in service.result_post_upgrade("10.20.8.82", "")["items"]
    }
    assert items["routes"]["missing_count"] == 6
    assert items["bgp_peers"]["changes"][0]["after"] == "Idle"
    sessions = {r["property"]: r for r in items["session_stats"]["stats"]}["num-active"]
    assert sessions["change"] < -30  # the sessions that did not come back

    clean = service.result_post_upgrade("10.20.5.52", "")
    assert not clean["failed"] and all(i["passed"] for i in clean["items"])
    pano = {i["name"]: i for i in service.result_post_upgrade("10.20.0.2", "")["items"]}
    assert pano["pano_devices"]["passed"] is False


def test_a_post_upgrade_check_run_live_finds_the_routes_one_firewall_lost(service):
    job = service.start_job(
        {"action": "post_upgrade", "targets": ["10.20.7.71", "10.20.7.72"]}
    )
    comparisons = {c["host"]: c for c in _wait(job)["extra"]["comparisons"]}
    assert comparisons["10.20.7.71"]["verdict"] == "pass"
    assert comparisons["10.20.7.72"]["verdict"] == "check"


def test_an_export_run_in_the_demo_leaves_a_file_and_moves_the_workflow_on(service):
    host = "10.20.3.34"  # nothing done yet
    before = _rows(service, demo_fleet.FIREWALL_WINDOW)[host]["path"][2]["state"]
    snap = _wait(service.start_job({"action": "configuration", "targets": [host]}))
    assert snap["results"][0]["success"] and snap["results"][0]["output_file"].endswith(
        ".xml"
    )
    after = _rows(service, demo_fleet.FIREWALL_WINDOW)[host]["path"][2]["state"]
    assert (before, after) == ("todo", "done")


def test_the_workflow_reads_the_tech_support_files_its_first_step_made():
    service = create_demo_service()
    window, host = (
        demo_fleet.FIREWALL_WINDOW,
        "10.20.3.34",
    )  # branch-d: nothing done yet
    path = lambda: {  # noqa: E731
        s["id"]: s["state"] for s in _rows(service, window)[host]["path"]
    }
    assert path()["capacity"] == "todo"
    job = service.start_job(
        {"action": "window_steps", "window": window, "targets": [host]}
    )
    _wait(job, 90)
    states = path()
    assert states["tsf"] == "done" and states["capacity"] == "done"


def test_a_window_can_be_renamed_and_keeps_everything_it_holds():
    from upgrade_assurance_cli.web.service import ApiError

    service = create_demo_service()
    old, other = demo_fleet.FIREWALL_WINDOW, demo_fleet.PANORAMA_WINDOW
    before = hub.load_windows(service.windows_path)[old]
    assert service.rename_window({"name": old, "new_name": "Spring upgrade"}) == {
        "renamed": "Spring upgrade"
    }
    windows = hub.load_windows(service.windows_path)
    assert old not in windows and windows["Spring upgrade"] == before
    assert len(_rows(service, "Spring upgrade")) == 14
    with pytest.raises(ApiError, match="already a window"):
        service.rename_window({"name": "Spring upgrade", "new_name": other})
    with pytest.raises(ApiError, match="letters, digits"):
        service.rename_window({"name": "Spring upgrade", "new_name": "a/b"})
    with pytest.raises(ApiError):
        service.rename_window({"name": "nope", "new_name": "x"})


def test_checking_again_after_the_upgrade_keeps_what_was_found():
    service = create_demo_service()
    window, host = (
        demo_fleet.FIREWALL_WINDOW,
        "10.20.1.12",
    )  # east-fw-02: one route missing
    state = lambda: {  # noqa: E731
        s["id"]: s["state"] for s in _rows(service, window)[host]["path"]
    }["compare"]
    assert state() == "attention"
    _wait(service.start_job({"action": "post_upgrade", "targets": [host]}), 60)
    assert state() == "attention"  # the difference is still found
