from tests.unit.fixtures import report_store


def test_generate_report_from_store(report_store):
    from upgrade_assurance_cli.cli.report import generate_reports_from_store

    reports = generate_reports_from_store(report_store)
    # 7 passed, 2 failed, 3 warnings and 5 skipped: a skipped check is neither a pass nor a failure, a warning is not a failure
    assert reports.reports[0].count_failed_checks == 2
    assert reports.reports[0].count_passed_checks == 7
    assert reports.reports[0].count_skipped_checks == 5
    assert reports.reports[0].device == "1.1.1.1"


def test_one_unreadable_file_does_not_hide_the_other_reports(tmp_path):
    import json

    from upgrade_assurance_cli.cli.report import generate_reports_from_store

    ok = {"jobs": {"state": True, "status": "SUCCESS", "reason": ""}}
    (tmp_path / "readiness_10.0.0.1_S1_1700000000.json").write_text(json.dumps(ok))
    (tmp_path / "capacity_10.0.0.1_S1_1700000000.json").write_text(
        ""
    )  # left by a run that failed
    (tmp_path / "readiness_10.0.0.2_1700000000.json").write_text("{ not json")
    (tmp_path / "notes.json").write_text("{}")  # not named like a report
    (tmp_path / "readiness_10.0.0.3_1700000000.json").write_text(
        "[1, 2]"
    )  # not a report either
    reports = generate_reports_from_store(tmp_path)
    assert [r.device for r in reports.reports] == ["10.0.0.1"]


def test_an_empty_result_file_is_skipped_without_a_warning(tmp_path, caplog):
    import json

    from upgrade_assurance_cli.cli.report import generate_reports_from_store

    (tmp_path / "capacity_1.1.1.1_1700000000.json").write_text("")
    ok = {"jobs": {"state": True, "status": "SUCCESS", "reason": ""}}
    (tmp_path / "readiness_1.1.1.1_1700000001.json").write_text(json.dumps(ok))
    with caplog.at_level("WARNING"):
        reports = generate_reports_from_store(tmp_path)
    assert len(reports.reports) == 1
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
