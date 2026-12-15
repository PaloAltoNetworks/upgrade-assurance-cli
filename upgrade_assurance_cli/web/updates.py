"""Is there a newer release of the tool?

The web interface asks PyPI, the public package index the tool is installed from, which version is the latest. This is
the only place the tool talks to anything other than your devices. Nothing about you, your devices or your inventory is
sent: it is one plain request for the public page of this package.

* it runs in the background, so the interface never waits for it;
* it asks at most once a day (and again an hour later if it could not reach PyPI), and remembers the answer;
* when it cannot reach PyPI, for instance on a network with no internet access, nothing is shown and nothing fails;
* it can be turned off with `--no-update-check`, or by setting the environment variable `UA_NO_UPDATE_CHECK`.
"""

import json
import re
import threading
import time
import urllib.request

PACKAGE_URL = "https://pypi.org/pypi/upgrade-assurance-cli/json"
ASK_AGAIN_AFTER = 24 * 3600  # a day
RETRY_AFTER = 3600  # an hour, when PyPI could not be reached
TIMEOUT = 4  # seconds


def fetch_latest() -> str | None:
    """The latest release on PyPI, or None when it cannot be read."""
    request = urllib.request.Request(
        PACKAGE_URL,
        headers={
            "User-Agent": "upgrade-assurance-cli update check",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return str(json.load(response)["info"]["version"])
    except (
        Exception
    ):  # offline, blocked, slow or an unexpected answer: there is simply nothing to show
        return None


def _numbers(version: str) -> tuple[int, ...]:
    match = re.match(r"\d+(?:\.\d+)*", version or "")
    return tuple(int(part) for part in match.group(0).split(".")) if match else ()


def is_newer(latest: str | None, current: str) -> bool:
    return bool(latest) and _numbers(latest) > _numbers(current)


class UpdateCheck:
    def __init__(self, current: str, enabled: bool = False, fetch=fetch_latest):
        self.current = current
        self.enabled = enabled
        self._fetch = fetch
        self._latest: str | None = None
        self._asked_at: float | None = None  # when PyPI was last asked, answered or not
        self._running = False
        self._lock = threading.Lock()

    def _due(self) -> bool:
        if self._asked_at is None:
            return True
        wait = ASK_AGAIN_AFTER if self._latest else RETRY_AFTER
        return time.time() - self._asked_at >= wait

    def _ask(self):
        latest = self._fetch()
        with self._lock:
            self._asked_at = time.time()
            if latest:
                self._latest = latest
            self._running = False

    def status(self) -> dict:
        """What the page shows: whether it is checked, the latest version once known, and whether it is newer."""
        if self.enabled:
            with self._lock:
                start = self._due() and not self._running
                if start:
                    self._running = True
            if start:
                threading.Thread(
                    target=self._ask, name="update-check", daemon=True
                ).start()
        with self._lock:
            return {
                "enabled": self.enabled,
                "checked": self._latest is not None,
                "latest": self._latest,
                "available": is_newer(self._latest, self.current),
            }
