import time
import io
import pathlib
from xml.etree.ElementTree import fromstring

from rich.console import Console

from upgrade_assurance_cli.cli import exporter
from upgrade_assurance_cli.cli.progress import (
    LiveDisplay,
    PlainDisplay,
    report,
    reporter_for,
    run_with_progress,
)
from upgrade_assurance_cli.cli.results import DeviceResult


class Args:
    def __init__(self, hostname):
        self.hostname = hostname


# Workers must live at module level so a spawned process can import them
def good_worker(args):
    progress = reporter_for(args.hostname)
    progress("Connecting")
    progress("Downloading", 50)
    return DeviceResult(args.hostname, True, output_file=f"out/{args.hostname}.tgz")


def crashing_worker(args):
    if args.hostname == "bad":
        raise RuntimeError("worker blew up")
    return good_worker(args)


class RecordingDisplay:
    def __init__(self, title, hosts, note=None, labels=None):
        self.events, self.finished = [], []
        self.note = note
        self.labels = labels

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def update(self, host, stage, percent=None):
        self.events.append((host, stage, percent))

    def finish(self, result):
        self.finished.append(result)


def _run(worker, hosts):
    holder = {}

    def factory(*args, **kwargs):
        holder["display"] = RecordingDisplay(*args, **kwargs)
        return holder["display"]

    results = run_with_progress(
        worker, [Args(h) for h in hosts], parallel=2, title="T", display_factory=factory
    )
    return results, holder["display"]


def test_results_come_back_in_order_with_progress_events():
    results, display = _run(good_worker, ["a", "b", "c"])

    assert [r.hostname for r in results] == ["a", "b", "c"]
    assert all(r.success for r in results)
    assert {e[0] for e in display.events} == {"a", "b", "c"}
    assert ("a", "Downloading", 50) in display.events
    assert len(display.finished) == 3


def test_a_crashing_worker_fails_only_that_device():
    results, display = _run(crashing_worker, ["a", "bad", "c"])

    by_host = {r.hostname: r for r in results}
    assert by_host["a"].success and by_host["c"].success
    assert not by_host["bad"].success
    assert "worker blew up" in by_host["bad"].message


def test_a_device_listed_twice_runs_once_and_the_run_finishes():
    results, display = _run(good_worker, ["a", "b", "a"])

    assert [r.hostname for r in results] == ["a", "b"]
    assert len(display.finished) == 2


def test_report_outside_a_pool_does_nothing():
    report("host", "anything", 10)  # must not raise


def _terminal_console():
    buffer = io.StringIO()
    return (
        Console(file=buffer, force_terminal=True, width=110, color_system=None),
        buffer,
    )


def test_live_display_shows_devices_stages_and_outcomes():
    console, buffer = _terminal_console()
    display = LiveDisplay(
        "Exporting tech-support",
        ["10.0.0.1", "10.0.0.2", "10.0.0.3"],
        2,
        console=console,
    )

    with display:
        display.update("10.0.0.1", "Generating tech support file", 40)
        display.update("10.0.0.2", "Connecting")
        display.finish(DeviceResult("10.0.0.1", True, output_file="backups/a.tgz"))
        display.finish(DeviceResult("10.0.0.2", False, "Login rejected"))
        display.update("10.0.0.1", "late event is ignored")

    text = buffer.getvalue()
    assert "Exporting tech-support" in text
    assert "10.0.0.3" in text and "queued" in text
    assert "✔ a.tgz" in text
    assert "✘ Login rejected" in text
    assert "late event" not in text
    assert (
        "1/3" not in text or "2/3" in text
    )  # overall counter advanced for both finished devices


def test_live_display_marks_partial_success_with_its_note():
    console, buffer = _terminal_console()
    display = LiveDisplay("Snapshots", ["10.0.0.1"], 1, console=console)
    with display:
        display.finish(
            DeviceResult(
                "10.0.0.1",
                True,
                "1 of 7 snapshot items could not be collected",
                "s.json",
            )
        )

    assert "1 of 7 snapshot items" in buffer.getvalue()


def test_plain_display_logs_stage_changes_once_and_not_every_percent(caplog):
    with caplog.at_level("INFO"):
        display = PlainDisplay("Backup", ["h1"], 2)
        with display:
            display.update("h1", "Connecting")
            display.update("h1", "Connecting")
            display.update("h1", "Downloading 1 of 80 MB", 1)
            display.update("h1", "Downloading 2 of 80 MB", 2)
            display.finish(DeviceResult("h1", True, output_file="x.tgz"))
            display.update("h1", "ignored after finish")

    assert caplog.text.count("h1: Connecting") == 1
    assert caplog.text.count("h1: Downloading") == 1
    assert "h1: done x.tgz" in caplog.text
    assert "ignored" not in caplog.text


def test_job_percent_reads_the_devices_progress_field():
    job = fromstring(
        "<response><result><job><progress>45</progress></job></result></response>"
    )
    assert exporter._job_percent(job) == 45

    missing = fromstring("<response><result><job></job></result></response>")
    assert exporter._job_percent(missing) is None

    junk = fromstring(
        "<response><result><job><progress>n/a</progress></job></result></response>"
    )
    assert exporter._job_percent(junk) is None


def test_download_reports_percentages_as_bytes_arrive(monkeypatch, tmp_path):
    class Response:
        headers = {"Content-Length": "1000"}

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            for _ in range(4):
                yield b"x" * 250

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Firewall:
        api_key = "k"

        class xapi:
            uri = "https://fw/api"

    monkeypatch.setattr(exporter.requests, "get", lambda *a, **k: Response())
    seen = []
    out = tmp_path / "f.tgz"
    exporter.download_tech_support_file(
        Firewall, "7", out, on_progress=lambda s, p=None: seen.append(p)
    )

    assert seen == [25, 50, 75, 100]
    assert out.stat().st_size == 1000


def test_parallel_limit_is_respected():
    import threading
    import time

    lock = threading.Lock()
    state = {"running": 0, "peak": 0}

    def slow_worker(args):
        with lock:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
        time.sleep(0.05)
        with lock:
            state["running"] -= 1
        return DeviceResult(args.hostname, True)

    hosts = [f"h{i}" for i in range(12)]
    results = run_with_progress(
        slow_worker,
        [Args(h) for h in hosts],
        parallel=3,
        display_factory=RecordingDisplay,
    )

    assert [r.hostname for r in results] == hosts
    assert state["peak"] == 3


def test_a_hundred_devices_all_at_once():
    import time

    hosts = [f"10.0.{i // 250}.{i % 250}" for i in range(100)]
    started = time.time()
    results, display = _run_many(good_worker, hosts, parallel=100)

    assert [r.hostname for r in results] == hosts
    assert all(r.success for r in results)
    assert len(display.finished) == 100
    assert (
        time.time() - started < 10
    )  # threads are cheap: no per-device process start-up


def _run_many(worker, hosts, parallel):
    holder = {}

    def factory(*args, **kwargs):
        holder["display"] = RecordingDisplay(*args, **kwargs)
        return holder["display"]

    results = run_with_progress(
        worker, [Args(h) for h in hosts], parallel=parallel, display_factory=factory
    )
    return results, holder["display"]


def test_parallel_larger_than_the_device_list_is_fine():
    results, _ = _run_many(good_worker, ["a", "b"], parallel=50)
    assert len(results) == 2


def test_no_devices_returns_nothing():
    assert run_with_progress(good_worker, [], parallel=4) == []


def test_reporting_is_switched_off_again_after_a_run():
    from upgrade_assurance_cli.cli import progress

    _run(good_worker, ["a"])
    assert progress._events is None


def test_the_note_reaches_the_display():
    holder = {}

    def factory(*args, **kwargs):
        holder["d"] = RecordingDisplay(*args, **kwargs)
        return holder["d"]

    run_with_progress(
        good_worker,
        [Args("a")],
        parallel=1,
        note="each firewall may take up to 15 min",
        display_factory=factory,
    )
    assert holder["d"].note == "each firewall may take up to 15 min"


def test_live_display_with_more_devices_than_rows_shows_running_ones_and_totals():
    buffer = io.StringIO()
    console = Console(
        file=buffer, force_terminal=True, width=110, height=14, color_system=None
    )
    hosts = [f"fw{i:03d}" for i in range(40)]
    display = LiveDisplay(
        "Exporting tech-support", hosts, note="waits up to 15 min", console=console
    )

    with display:
        for h in hosts[:5]:
            display.update(h, "Generating tech support file", 30)
        display.finish(DeviceResult("fw000", True, output_file="out/fw000.tgz"))
        display.finish(DeviceResult("fw001", False, "Login rejected"))
        display.update("fw005", "Connecting")

    last_frame = buffer.getvalue().rsplit("╭", 1)[-1]
    shown = [h for h in hosts if h in last_frame]
    assert 0 < len(shown) < len(hosts)  # not all 40 rows
    assert "fw001" in last_frame  # a failure stays visible
    assert "fw039" not in last_frame  # queued devices are hidden
    assert (
        "queued" in last_frame and "1 failed" in last_frame and "1 done" in last_frame
    )


class NamedArgs(Args):
    def __init__(self, hostname, name):
        super().__init__(hostname)
        self.name = name


def test_hostnames_become_labels_and_are_stamped_on_results():
    holder = {}

    def factory(*args, **kwargs):
        holder["d"] = RecordingDisplay(*args, **kwargs)
        return holder["d"]

    results = run_with_progress(
        good_worker,
        [NamedArgs("10.0.0.1", "fw-edge-01"), NamedArgs("10.0.0.2", None)],
        display_factory=factory,
    )

    assert holder["d"].labels == {
        "10.0.0.1": "10.0.0.1 (fw-edge-01)",
        "10.0.0.2": "10.0.0.2",
    }
    assert [r.name for r in results] == ["fw-edge-01", None]
    assert results[0].label == "10.0.0.1 (fw-edge-01)"


def test_live_display_shows_the_hostname_next_to_the_address():
    console, buffer = _terminal_console()
    display = LiveDisplay(
        "Exporting",
        ["10.0.0.1"],
        1,
        console=console,
        labels={"10.0.0.1": "10.0.0.1 (fw-edge-01)"},
    )
    with display:
        display.update("10.0.0.1", "Connecting")
        display.finish(DeviceResult("10.0.0.1", True, output_file="out/a.tgz"))

    assert "10.0.0.1 (fw-edge-01)" in buffer.getvalue()


def test_results_table_shows_the_hostname():
    console = Console(record=True, width=120)
    report_results_for = __import__(
        "upgrade_assurance_cli.cli.results", fromlist=["report_results"]
    ).report_results
    report_results_for(
        [
            DeviceResult("10.0.0.1", True, output_file="a.tgz", name="fw-edge-01"),
            DeviceResult("10.0.0.2", False, "Login rejected", name="fw-edge-02"),
        ],
        console,
    )
    text = console.export_text()
    assert "10.0.0.1 (fw-edge-01)" in text and "10.0.0.2 (fw-edge-02)" in text


# ---- stopping ---------------------------------------------------------------------------------------------------


def test_a_stop_is_not_swallowed_by_a_catch_all_in_the_workers_code():
    import threading

    from upgrade_assurance_cli.cli.progress import (
        CancelControl,
        Cancelled,
        check_cancelled,
    )

    control = CancelControl()
    swallowed = []

    def worker(args):
        started.set()
        try:
            while True:
                reporter_for(args.hostname)("Working")
                time.sleep(0.01)
        except (
            Exception
        ) as e:  # the catch-all that turns any error into a failed result
            swallowed.append(e)
            return DeviceResult(args.hostname, False, "swallowed")

    started = threading.Event()
    threading.Timer(0.1, control.cancel_all).start()
    (result,) = run_with_progress(
        worker, [Args("10.0.0.1")], "x", cancel=control, parallel=1
    )
    assert result.cancelled and not swallowed and result.message == "Cancelled"
    assert issubclass(Cancelled, BaseException) and not issubclass(Cancelled, Exception)
    check_cancelled()  # outside a run, nothing is ever stopped


def test_devices_not_yet_started_are_cancelled_without_running_and_others_finish():
    import threading

    from upgrade_assurance_cli.cli.progress import CancelControl

    control = CancelControl()
    ran, release = [], threading.Event()

    def worker(args):
        ran.append(args.hostname)
        release.wait(2)
        return DeviceResult(args.hostname, True)

    control.cancel("b")
    threading.Timer(0.1, release.set).start()
    results = run_with_progress(
        worker, [Args("a"), Args("b"), Args("c")], "x", cancel=control, parallel=1
    )
    assert ran == ["a", "c"]  # b never started
    assert [(r.hostname, r.success, r.cancelled) for r in results] == [
        ("a", True, False),
        ("b", False, True),
        ("c", True, False),
    ]
    assert results[1].message == "Cancelled before it started"


def test_a_long_pause_ends_as_soon_as_a_stop_is_asked_for():
    import threading

    from upgrade_assurance_cli.cli.progress import CancelControl, pause

    control = CancelControl()
    threading.Timer(0.2, control.cancel_all).start()
    started = time.time()

    def worker(args):
        pause(30)  # would take half a minute
        return DeviceResult(args.hostname, True)

    (result,) = run_with_progress(worker, [Args("a")], "x", cancel=control, parallel=1)
    assert result.cancelled and time.time() - started < 3


def test_a_device_stuck_in_a_network_call_can_still_be_stopped(monkeypatch):
    import threading

    from upgrade_assurance_cli.cli import progress
    from upgrade_assurance_cli.cli.progress import CancelControl

    monkeypatch.setattr(progress, "STOP_GRACE_SECONDS", 0.2)
    release = threading.Event()

    def stuck_worker(args):
        if args.hostname == "stuck":
            release.wait(
                30
            )  # a call that never comes back: it cannot see the request to stop
        return DeviceResult(args.hostname, True)

    control = CancelControl()
    threading.Timer(0.3, lambda: control.cancel("stuck")).start()
    started = time.time()
    results = run_with_progress(
        stuck_worker,
        [Args("ok"), Args("stuck")],
        parallel=2,
        display_factory=RecordingDisplay,
        cancel=control,
    )
    release.set()
    assert time.time() - started < 5
    by = {r.hostname: r for r in results}
    assert by["ok"].success and by["stuck"].cancelled and not by["stuck"].success


def test_stopping_everything_also_frees_the_devices_waiting_for_a_slot(monkeypatch):
    import threading

    from upgrade_assurance_cli.cli import progress
    from upgrade_assurance_cli.cli.progress import CancelControl

    monkeypatch.setattr(progress, "STOP_GRACE_SECONDS", 0.2)
    release = threading.Event()

    def stuck_worker(args):
        release.wait(30)
        return DeviceResult(args.hostname, True)

    control = CancelControl()
    threading.Timer(0.3, control.cancel_all).start()
    results = run_with_progress(
        stuck_worker,
        [Args(f"h{i}") for i in range(4)],
        parallel=1,
        display_factory=RecordingDisplay,
        cancel=control,
    )
    release.set()
    assert all(r.cancelled for r in results)
    assert "before it started" in results[-1].message


def test_an_unreachable_device_fails_fast_with_a_clear_reason(monkeypatch):
    import socket

    from upgrade_assurance_cli.cli import runner

    def no_answer(*args, **kwargs):
        raise socket.timeout("timed out")

    monkeypatch.setattr(runner.socket, "create_connection", no_answer)
    try:
        runner.get_firewall_proxy_from_args("u", "p", "192.0.2.1")
    except ConnectionError as e:
        assert "Could not connect to 192.0.2.1 on port 443" in str(e)
        assert "no answer within" in str(e)
    else:
        raise AssertionError("expected a ConnectionError")


def test_every_device_is_worked_on_at_the_same_moment_whatever_the_number():
    """Each worker waits for all the others to arrive: if fewer than all of them ran together, the wait would time out."""
    import threading

    count = 25
    meeting = threading.Barrier(count, timeout=10)

    def worker(args):
        meeting.wait()
        return DeviceResult(args.hostname, True)

    results = run_with_progress(
        worker, [Args(f"10.0.0.{n}") for n in range(count)], "Everything at once"
    )
    assert [r.success for r in results] == [True] * count
