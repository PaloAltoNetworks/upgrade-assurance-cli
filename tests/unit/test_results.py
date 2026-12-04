import pathlib

import pytest
from rich.console import Console
from typer.testing import CliRunner

from upgrade_assurance_cli.cli.exporter import (
    BackupTypeEnum,
    ExporterArguments,
    export_config,
)
from upgrade_assurance_cli.cli.results import (
    DeviceResult,
    friendly_error,
    report_results,
)
from upgrade_assurance_cli.cli.runner import (
    CheckExecutionArgs,
    get_snapshots_on_device,
    run_readiness_checks_on_device,
)


@pytest.fixture(autouse=True)
def in_tmp_dir(tmp_path, monkeypatch):
    """Workers write <device>.log into the logs folder of the current directory."""
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize(
    "error, expected",
    [
        (
            Exception("URLError: code: 403 reason: API Error: Invalid Credential"),
            "Login rejected",
        ),
        (Exception("HTTPSConnectionPool: Read timed out."), "Timed out"),
        (TimeoutError(), "Timed out"),
        (Exception("[Errno 61] Connection refused"), "Could not connect"),
        (
            Exception("nodename nor servname provided, or not known"),
            "Could not connect",
        ),
        (ValueError("something odd\nsecond line"), "ValueError: something odd"),
    ],
)
def test_friendly_error(error, expected):
    message = friendly_error(error)
    assert expected in message
    assert "\n" not in message


def _summary(results):
    console = Console(record=True, width=120)
    failed = report_results(results, console)
    return failed, console.export_text()


def test_summary_lists_each_device_and_counts_failures():
    failed, text = _summary(
        [
            DeviceResult("10.0.0.1", True, output_file="backups/a.tgz"),
            DeviceResult("10.0.0.2", False, "Login rejected - check the username"),
        ]
    )
    assert failed == 1
    assert "10.0.0.1" in text and "OK" in text
    assert "10.0.0.2" in text and "FAILED" in text
    assert "1 succeeded, 1 failed" in text


def test_summary_is_silent_for_a_single_success():
    failed, text = _summary([DeviceResult("10.0.0.1", True)])
    assert failed == 0
    assert text.strip() == ""


def test_summary_shown_for_a_single_failure():
    failed, text = _summary([DeviceResult("10.0.0.1", False, "boom")])
    assert failed == 1
    assert "boom" in text


def _exporter_args(export_type=BackupTypeEnum.device_state):
    return ExporterArguments("u", "p", "10.0.0.2", pathlib.Path("out"), export_type)


def test_export_failure_is_returned_not_raised(monkeypatch):
    from upgrade_assurance_cli.cli import exporter

    def reject(*args, **kwargs):
        raise Exception("URLError: code: 403 reason: API Error: Invalid Credential")

    monkeypatch.setattr(exporter, "get_firewall_proxy_from_args", reject)
    result = export_config(_exporter_args())

    assert result == DeviceResult(
        "10.0.0.2",
        False,
        "Login rejected - check the username and password used for this device",
    )
    assert "Invalid Credential" in pathlib.Path("logs/10.0.0.2.log").read_text()


def test_export_failure_inside_proxy_creation_does_not_need_a_logger(monkeypatch):
    """Readiness used to hit an unbound variable if setup failed before the logger existed."""
    from upgrade_assurance_cli.cli import runner

    def broken(*args, **kwargs):
        raise Exception("Connection refused")

    monkeypatch.setattr(runner, "get_firewall_proxy_from_args", broken)
    args = CheckExecutionArgs("u", "p", "10.0.0.3", None, pathlib.Path("r.json"))
    result = run_readiness_checks_on_device(args)

    assert not result.success and "Could not connect" in result.message
    assert "Critical error" in pathlib.Path("r.json").read_text()


def test_snapshot_failures_are_returned(monkeypatch):
    worker = get_snapshots_on_device
    from upgrade_assurance_cli.cli import runner

    def broken(*args, **kwargs):
        raise Exception("Invalid Credential")

    monkeypatch.setattr(runner, "get_firewall_proxy_from_args", broken)
    result = worker(
        CheckExecutionArgs("u", "p", "10.0.0.4", [], pathlib.Path("o.json"))
    )

    assert not result.success and "Login rejected" in result.message


def test_export_success_returns_the_file(monkeypatch):
    from upgrade_assurance_cli.cli import exporter

    class Response:
        status_code = 200
        content = b"tgz-bytes"

    monkeypatch.setattr(exporter, "get_firewall_proxy_from_args", lambda *a: _Proxy())
    monkeypatch.setattr(exporter, "get_device_state", lambda *a, **k: Response())
    result = export_config(_exporter_args())

    assert result.success and result.output_file.endswith("out.tgz")
    assert pathlib.Path(result.output_file).read_bytes() == b"tgz-bytes"


def test_export_with_http_error_fails(monkeypatch):
    from upgrade_assurance_cli.cli import exporter

    class Response:
        status_code = 403
        content = b"<error/>"

    monkeypatch.setattr(exporter, "get_firewall_proxy_from_args", lambda *a: _Proxy())
    monkeypatch.setattr(exporter, "get_device_state", lambda *a, **k: Response())
    result = export_config(_exporter_args())

    assert not result.success and "HTTP 403" in result.message
    assert not pathlib.Path("out.tgz").exists()


class _Proxy:
    _fw = object()


def _run_backup(monkeypatch, results, extra=()):
    from upgrade_assurance_cli.cli import actions, main

    monkeypatch.setattr(actions, "pooled_take_config_backup", lambda args: results)
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    return CliRunner().invoke(
        main.app,
        [
            "backup",
            "10.0.0.1",
            "10.0.0.2",
            "--username",
            "u",
            "--password",
            "p",
            *extra,
        ],
    )


def test_backup_exits_non_zero_when_any_device_fails(monkeypatch):
    result = _run_backup(
        monkeypatch,
        [
            DeviceResult("10.0.0.1", True, output_file="a"),
            DeviceResult("10.0.0.2", False, "Login rejected"),
        ],
    )
    assert result.exit_code == 1
    assert "FAILED" in result.output


def test_backup_exits_zero_when_all_succeed(monkeypatch):
    result = _run_backup(
        monkeypatch,
        [
            DeviceResult("10.0.0.1", True, output_file="a"),
            DeviceResult("10.0.0.2", True, output_file="b"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "2 succeeded, 0 failed" in result.output


def test_backup_log_names_the_export_type_plainly(monkeypatch, caplog):
    with caplog.at_level("INFO"):
        _run_backup(
            monkeypatch,
            [DeviceResult("10.0.0.1", True), DeviceResult("10.0.0.2", True)],
            extra=("--export-type", "device-state"),
        )
    assert "Taking device-state backups of 2 devices" in caplog.text
    assert "BackupTypeEnum" not in caplog.text


def _snapshot_args():
    return CheckExecutionArgs("u", "p", "10.0.0.5", [], pathlib.Path("snap.json"))


def _fake_checks(monkeypatch, snapshot_result):
    from upgrade_assurance_cli.cli import runner

    class Checks:
        def run_snapshots(self, config):
            return snapshot_result

    monkeypatch.setattr(runner, "setup_for_checks", lambda args: (Checks(), runner.log))


ERROR_ITEM = {
    "state": False,
    "status": "ERROR",
    "reason": "Failed to retrieve routes: URLError: reason: [Errno 61] Connection refused",
    "snapshot": None,
}
GOOD_ITEM = {"state": True, "status": "SUCCESS", "reason": "", "snapshot": {"a": 1}}


def test_snapshot_where_every_item_errored_is_a_failure_and_writes_nothing(monkeypatch):
    _fake_checks(monkeypatch, {"routes": ERROR_ITEM, "nics": ERROR_ITEM})
    result = get_snapshots_on_device(_snapshot_args())

    assert not result.success and "Could not connect" in result.message
    assert not pathlib.Path("snap.json").exists()


def test_partly_failed_snapshot_is_saved_with_a_note(monkeypatch):
    _fake_checks(monkeypatch, {"routes": ERROR_ITEM, "nics": GOOD_ITEM})
    result = get_snapshots_on_device(_snapshot_args())

    assert result.success and "1 of 2 snapshot items" in result.message
    assert pathlib.Path("snap.json").exists()


def _capture_backup(monkeypatch, tmp_path, export_type):
    from upgrade_assurance_cli.cli import actions, main

    captured = []

    def fake_pool(exec_args):
        captured.extend(exec_args)
        return [DeviceResult(a.hostname, True) for a in exec_args]

    monkeypatch.setattr(actions, "pooled_take_config_backup", fake_pool)
    result = CliRunner().invoke(
        main.app,
        [
            "backup", "10.0.0.1", "fe80::1",
            "--username", "u", "--password", "p",
            "--export-type", export_type,
            "--backup-path", str(tmp_path / "bk"),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return captured


import pytest as _pytest


@_pytest.mark.parametrize(
    "export_type, folder",
    [
        ("tech-support", "tech-support-files"),
        ("device-state", "device-states"),
        ("configuration", "configurations"),
    ],
)
def test_backups_go_into_a_folder_per_type_which_is_created(
    monkeypatch, tmp_path, export_type, folder
):
    captured = _capture_backup(monkeypatch, tmp_path, export_type)

    assert (tmp_path / "bk" / folder).is_dir()
    assert len(captured) == 2
    for args in captured:
        assert pathlib.Path(args.output_file).parent == tmp_path / "bk" / folder
    # IPv6 addresses stay filesystem safe
    assert ":" not in pathlib.Path(captured[1].output_file).name


def test_existing_backup_folders_are_reused(monkeypatch, tmp_path):
    (tmp_path / "bk" / "tech-support-files").mkdir(parents=True)
    (tmp_path / "bk" / "tech-support-files" / "old.tgz").write_text("keep me")

    _capture_backup(monkeypatch, tmp_path, "tech-support")

    assert (tmp_path / "bk" / "tech-support-files" / "old.tgz").read_text() == "keep me"


def test_a_cancelled_device_is_listed_as_cancelled_not_failed():
    import io

    from rich.console import Console

    from upgrade_assurance_cli.cli.results import DeviceResult, report_results

    out = io.StringIO()
    failed = report_results(
        [
            DeviceResult("a", True),
            DeviceResult("b", False, "Cancelled", cancelled=True),
            DeviceResult("c", False, "boom"),
        ],
        Console(file=out, width=120),
    )
    text = out.getvalue()
    assert failed == 2  # neither finished, so the exit code still says so
    assert (
        "CANCELLED" in text
        and "FAILED" in text
        and "1 succeeded, 1 failed, 1 cancelled." in text
    )


def test_device_logs_go_into_a_logs_folder_not_the_working_directory(tmp_path):
    import logging

    from upgrade_assurance_cli.cli.runner import setup_logger_for_runners

    log = setup_logger_for_runners("10.9.9.9")
    try:
        log.warning("hello")
        assert (
            (tmp_path / "logs" / "10.9.9.9.log").read_text().strip().endswith("hello")
        )
        assert not list(
            tmp_path.glob("*.log")
        )  # nothing is left next to the other folders
    finally:
        for handler in list(log.handlers):
            handler.close()
            log.removeHandler(handler)
        logging.getLogger("10.9.9.9").handlers.clear()
