import logging
import xml.etree.ElementTree as ET

import pytest

from upgrade_assurance_cli.cli import exporter


class Clock:
    """Time that only moves when something sleeps or the firewall is asked."""

    def __init__(self, cost_of_asking=1.2):
        self.now, self.cost = 0.0, cost_of_asking

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Firewall:
    def __init__(self, clock, finish_after=None):
        self.clock, self.asked, self.finish_after = clock, 0, finish_after

    def op(self, xml, cmd_xml=False):
        self.clock.now += self.clock.cost  # the answer takes a moment too
        self.asked += 1
        done = self.finish_after is not None and self.clock.now >= self.finish_after
        status = "FIN" if done else "ACT"
        return ET.fromstring(
            f"<response><result><job><status>{status}</status><progress>10</progress></job></result></response>"
        )


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(exporter.time, "monotonic", c.monotonic)
    monkeypatch.setattr(exporter.time, "sleep", c.sleep)
    return c


LOG = logging.getLogger("timing-test")


def test_the_limit_is_real_time_not_a_count_of_pauses(clock):
    firewall = Firewall(clock)
    with pytest.raises(TimeoutError):
        exporter.get_and_wait_for_job(
            firewall, "7", LOG, check_interval=10, timeout=180
        )
    # each look takes 11.2 s (10 waited, 1.2 asked), so 180 s allows 17 looks, not 18
    assert firewall.asked == 17 and clock.now < 180 + 11.2


def test_a_job_that_finishes_in_time_is_returned(clock):
    firewall = Firewall(clock, finish_after=60)
    job = exporter.get_and_wait_for_job(
        firewall, "7", LOG, check_interval=10, timeout=180
    )
    assert job.find("status").text == "FIN"


def test_running_out_of_time_says_so_and_what_to_do(clock):
    class Starts(Firewall):
        def op(self, xml, cmd_xml=False):
            if "dump" in xml:
                return ET.fromstring(
                    "<response><result><job>99</job></result></response>"
                )
            return super().op(xml, cmd_xml)

    wrapper = type("Proxy", (), {})()
    wrapper._fw = Starts(clock)
    with pytest.raises(exporter.TechSupportError) as raised:
        exporter.generate_tech_support_file(
            wrapper, LOG, check_interval=10, timeout=180
        )
    text = str(raised.value)
    assert (
        "Still building the file after 3 min" in text
        and "more minutes per firewall" in text
    )


def test_a_stop_while_waiting_for_the_file_explains_that_the_firewall_may_keep_going(
    clock,
):
    from upgrade_assurance_cli.cli.progress import Cancelled

    class Starts(Firewall):
        def op(self, xml, cmd_xml=False):
            if "dump" in xml:
                return ET.fromstring(
                    "<response><result><job>99</job></result></response>"
                )
            return super().op(xml, cmd_xml)

    wrapper = type("Proxy", (), {})()
    wrapper._fw = Starts(clock)

    def stop_at_once(stage, percent=None):
        raise Cancelled()

    with pytest.raises(Cancelled) as raised:
        exporter.generate_tech_support_file(
            wrapper, LOG, check_interval=10, timeout=180, on_progress=stop_at_once
        )
    assert "may keep building its file" in raised.value.note


def test_a_download_that_is_stopped_or_fails_leaves_no_half_file(tmp_path, monkeypatch):
    from upgrade_assurance_cli.cli.progress import Cancelled

    class Response:
        headers = {"Content-Length": "100"}

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            yield b"x" * 50
            yield b"x" * 50

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(exporter.requests, "get", lambda *a, **k: Response())
    firewall = type(
        "Fw", (), {"api_key": "k", "xapi": type("X", (), {"uri": "https://fw/api"})()}
    )()
    target = tmp_path / "tech_support.tgz"

    def stop_halfway(stage, percent=None):
        if percent == 50:
            raise Cancelled()

    with pytest.raises(Cancelled):
        exporter.download_tech_support_file(
            firewall, "7", target, on_progress=stop_halfway
        )
    assert not target.exists()
    exporter.download_tech_support_file(
        firewall, "7", target
    )  # an uninterrupted one is kept
    assert target.read_bytes() == b"x" * 100


# ---- a firewall that is already building a tech support file ---------------------------------------------------

BUSY = "Another user activity report or techsupport generation is pending. Please try again later."


class BusyThenFree:
    """Refuses to start a tech support file `busy_for` times, then starts one that finishes at once."""

    def __init__(self, clock, busy_for, message=BUSY):
        self.clock, self.busy_for, self.message, self.starts, self.asked = (
            clock,
            busy_for,
            message,
            0,
            0,
        )

    def op(self, xml, cmd_xml=False):
        import panos.errors

        if "dump" in xml:
            self.starts += 1
            if self.starts <= self.busy_for:
                raise panos.errors.PanDeviceXapiError(self.message)
            return ET.fromstring("<response><result><job>99</job></result></response>")
        self.clock.now += 1.2
        return ET.fromstring(
            "<response><result><job><status>FIN</status></job></result></response>"
        )


def proxy_of(firewall):
    wrapper = type("Proxy", (), {})()
    wrapper._fw = firewall
    return wrapper


def test_a_firewall_that_is_busy_is_waited_for_instead_of_failing_the_job(clock):
    firewall = BusyThenFree(clock, busy_for=4)
    stages = []
    job = exporter.generate_tech_support_file(
        proxy_of(firewall),
        LOG,
        check_interval=10,
        timeout=300,
        on_progress=lambda stage, percent=None: stages.append(stage),
    )
    assert (
        job == "99" and firewall.starts == 5
    )  # asked again every 10 s until it was free
    waiting = [s for s in stages if "waiting for it" in s]
    assert (
        len(waiting) == 4
        and "Another tech support file is being built" in waiting[0]
        and "30 s" in waiting[-1]
    )
    assert 40 <= clock.now < 60  # it really waited, and not for ever


def test_waiting_for_a_busy_firewall_has_a_limit_and_says_why_it_gave_up(clock):
    firewall = BusyThenFree(clock, busy_for=10_000)
    with pytest.raises(exporter.TechSupportError) as raised:
        exporter.generate_tech_support_file(
            proxy_of(firewall), LOG, check_interval=10, timeout=120
        )
    text = str(raised.value)
    assert (
        "still being built on this firewall after 2 min" in text
        and "Try again once it has finished" in text
    )
    assert 120 <= clock.now < 135  # gave up when the time was up, not before


def test_other_refusals_still_fail_straight_away(clock):
    firewall = BusyThenFree(clock, busy_for=10_000, message="Invalid credentials")
    with pytest.raises(
        exporter.TechSupportError,
        match="refused to start a tech support file: Invalid credentials",
    ):
        exporter.generate_tech_support_file(
            proxy_of(firewall), LOG, check_interval=10, timeout=300
        )
    assert (
        firewall.starts == 1 and clock.now == 0
    )  # no waiting for something that will not change


def test_a_stop_while_waiting_for_a_busy_firewall_stops_at_once(clock):
    from upgrade_assurance_cli.cli.progress import Cancelled

    firewall = BusyThenFree(clock, busy_for=10_000)

    def stop(stage, percent=None):
        raise Cancelled()

    with pytest.raises(Cancelled):
        exporter.generate_tech_support_file(
            proxy_of(firewall), LOG, check_interval=10, timeout=300, on_progress=stop
        )
    assert firewall.starts == 1
