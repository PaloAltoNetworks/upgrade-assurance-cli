import time

from upgrade_assurance_cli.web import updates
from upgrade_assurance_cli.web.updates import UpdateCheck, is_newer


def _wait(check, key="checked"):
    for _ in range(100):
        status = check.status()
        if status[key]:
            return status
        time.sleep(0.02)
    return check.status()


def test_a_newer_version_is_told_from_an_older_or_the_same_one():
    assert is_newer("1.5.4", "1.5.3")
    assert is_newer("1.10.0", "1.9.9")  # numbers, not text
    assert not is_newer("1.5.3", "1.5.3")
    assert not is_newer("1.5.2", "1.5.3")
    assert not is_newer(None, "1.5.3")


def test_a_check_that_is_off_never_asks_anyone():
    asked = []
    check = UpdateCheck("1.5.3", enabled=False, fetch=lambda: asked.append(1))
    assert check.status() == {
        "enabled": False,
        "checked": False,
        "latest": None,
        "available": False,
    }
    assert asked == []


def test_the_answer_comes_in_the_background_and_says_when_a_newer_one_exists():
    check = UpdateCheck("1.5.3", enabled=True, fetch=lambda: "1.5.4")
    first = check.status()  # does not wait for the answer
    assert first["enabled"] is True
    status = _wait(check)
    assert (status["checked"], status["latest"], status["available"]) == (
        True,
        "1.5.4",
        True,
    )


def test_running_the_latest_version_is_not_an_update():
    check = UpdateCheck("1.5.3", enabled=True, fetch=lambda: "1.5.3")
    check.status()
    status = _wait(check)
    assert status["checked"] and not status["available"]


def test_when_it_cannot_be_reached_nothing_is_claimed_and_it_asks_again_later():
    calls = []
    check = UpdateCheck(
        "1.5.3", enabled=True, fetch=lambda: calls.append(1)
    )  # None: offline
    check.status()
    time.sleep(0.2)
    assert (
        check.status()["checked"] is False and len(calls) == 1
    )  # not asked again at once
    check._asked_at -= updates.RETRY_AFTER + 1
    check.status()
    time.sleep(0.2)
    assert len(calls) == 2


def test_the_answer_is_kept_for_a_day():
    calls = []
    check = UpdateCheck("1.5.3", enabled=True, fetch=lambda: calls.append(1) or "1.5.4")
    check.status()
    _wait(check)
    for _ in range(5):
        check.status()
    assert len(calls) == 1


def test_an_unreadable_answer_from_pypi_is_not_an_error(monkeypatch):
    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b"not json"

    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: Reply())
    assert updates.fetch_latest() is None
