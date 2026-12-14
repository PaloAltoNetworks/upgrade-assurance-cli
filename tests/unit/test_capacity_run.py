import datetime
import pathlib

import pytest

from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot
from upgrade_assurance_cli.cli.results import DeviceResult


def test_a_firewall_named_for_a_capacity_run_has_a_tech_support_file_exported_then_analysed(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import capacity_run as run
    from upgrade_assurance_cli.cli.exporter import BackupTypeEnum, ExporterArguments

    asked = []

    def export(args):
        asked.append(args)
        return DeviceResult(
            args.hostname, True, output_file=str(tmp_path / "exported.tgz")
        )

    read = []
    monkeypatch.setattr(run, "export_config", export)
    monkeypatch.setattr(
        run,
        "collect_tsf",
        lambda path: read.append(path) or DeviceSnapshot(source="tsf", hostname="fw"),
    )
    item = run.ExportArg(
        ExporterArguments(
            "u",
            "p",
            "10.0.0.1",
            tmp_path / "x.tgz",
            BackupTypeEnum.tech_support_file,
            name="fw",
        )
    )
    results, snapshots = run.read_all([item], [])
    assert results[0].success and asked[0].hostname == "10.0.0.1"
    assert read == [tmp_path / "exported.tgz"] and "10.0.0.1" in snapshots


def test_an_export_that_fails_is_reported_and_nothing_is_analysed(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import capacity_run as run
    from upgrade_assurance_cli.cli.exporter import BackupTypeEnum, ExporterArguments

    monkeypatch.setattr(
        run,
        "export_config",
        lambda args: DeviceResult(args.hostname, False, "Login rejected"),
    )
    monkeypatch.setattr(
        run, "collect_tsf", lambda path: pytest.fail("nothing to analyse")
    )
    item = run.ExportArg(
        ExporterArguments(
            "u", "p", "10.0.0.2", tmp_path / "x.tgz", BackupTypeEnum.tech_support_file
        )
    )
    results, snapshots = run.read_all([item], [])
    assert (
        not results[0].success
        and results[0].message == "Login rejected"
        and snapshots == {}
    )


def test_run_capacity_names_the_new_file_like_any_export(tmp_path, monkeypatch):
    from upgrade_assurance_cli.cli import actions
    from upgrade_assurance_cli.cli.inventory import ResolvedDevice

    seen = {}
    monkeypatch.setattr(
        actions.capacity_run,
        "run",
        lambda exports, files, options: seen.update(exports=exports, files=files) or [],
    )
    device = ResolvedDevice("10.0.0.1", "u", "p", name="fw-a", serial="0123")
    actions.run_capacity(
        [device],
        tmp_path / "store",
        backup_path=tmp_path / "backups",
        tech_support_timeout=600,
    )
    (export,) = seen["exports"]
    assert (
        export.export.output_file.parent == tmp_path / "backups" / "tech-support-files"
    )
    assert export.export.output_file.name.startswith(
        "tech-support_fw-a_10.0.0.1_-_0123_"
    )
    assert export.export.tech_support_generation_timeout == 600 and seen["files"] == []


def test_files_with_the_same_name_in_different_folders_are_both_analyzed(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import capacity_run as run

    first, second = tmp_path / "one" / "ts.tgz", tmp_path / "two" / "ts.tgz"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("x")
    monkeypatch.setattr(
        run,
        "collect_tsf",
        lambda path: DeviceSnapshot("tsf", hostname=path.parent.name),
    )

    results, snapshots = run.read_all(
        [], [run.FileArg(first), run.FileArg(second), run.FileArg(first)]
    )

    assert [r.hostname for r in results] == ["one/ts.tgz", "two/ts.tgz"]
    assert all(r.success for r in results)
    assert {s.hostname for s in snapshots.values()} == {"one", "two"}


def test_each_device_gets_a_report_of_its_own(tmp_path):
    import json

    from upgrade_assurance_cli.cli import capacity_run as run

    snapshots = {
        host: DeviceSnapshot(
            "tsf",
            host=host,
            hostname=f"fw-{n}",
            serial=f"00{n}",
            model="PA-440",
            taken_at=datetime.datetime(2026, 12, 1, 10, n),
        )
        for n, host in enumerate(("10.0.0.1", "10.0.0.2", "10.0.0.3"), 1)
    }
    results = [DeviceResult(host, True) for host in snapshots]
    seen = []
    run.finish(
        results,
        snapshots,
        run.Options(
            store_path=tmp_path / "store",
            report_path=tmp_path / "reports",
            on_report=seen.append,
        ),
    )

    reports = sorted((tmp_path / "reports").glob("capacity-report_*.html"))
    assert len(reports) == 3 and sorted(seen) == reports
    for result, host in zip(results, snapshots):
        name = result.details["report"]  # the run knows each device's report
        assert host in name and name.endswith(".html")
        page = (tmp_path / "reports" / name).read_text(encoding="utf-8")
        assert snapshots[host].hostname in page
        others = [h for h in snapshots if h != host]
        assert not any(
            snapshots[o].hostname in page for o in others
        )  # only this device
        stored = json.loads(pathlib.Path(result.output_file).read_text())
        assert stored["report"] == name  # and its result points at it
