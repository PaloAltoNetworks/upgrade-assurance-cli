"""Running one task at a time in the background, and describing its progress for the web page.

A `Job` records the state of every device and a stream of small events. The web page reads the current state
with a normal request and follows the events as a Server-Sent-Events stream, so the progress bars move live.

Only one job runs at a time: the work is heavy on the firewalls, and the progress plumbing is shared by the whole
process.
"""

import threading
import time
import uuid
from typing import Callable

from upgrade_assurance_cli.cli.progress import CancelControl, use_display
from upgrade_assurance_cli.cli.results import DeviceResult, friendly_error
from upgrade_assurance_cli.cli.utils import log


class Busy(Exception):
    """A job is already running."""


class Job:
    def __init__(self, action: str, title: str):
        self.id = uuid.uuid4().hex[:12]
        self.action = action
        self.title = title
        self.status = "running"  # running, done, failed
        self.error: str | None = None
        self.note: str | None = None
        self.started = time.time()
        self.finished: float | None = None
        self.total = 0
        self.done = 0
        self.devices: dict[str, dict] = {}
        self.results: list[dict] = []
        self.extra: dict = (
            {}
        )  # action specific output, e.g. the post-upgrade comparisons
        self.info: dict = (
            {}
        )  # what the page may know about how it was started, e.g. the minutes per firewall
        self.cancel = CancelControl()  # to stop all of it, or some devices
        self._payload: dict | None = (
            None  # how it was started, kept to repeat it: never sent to the page
        )
        self._events: list[dict] = []
        self._condition = threading.Condition()

    # ---- events -----------------------------------------------------------------------------------------

    def emit(self, event: dict):
        with self._condition:
            event["id"] = len(self._events)
            self._events.append(event)
            self._condition.notify_all()

    def events_after(self, last_id: int, timeout: float = 15.0) -> list[dict]:
        """Events with an id greater than `last_id`, waiting up to `timeout` seconds if there are none yet."""
        with self._condition:
            if len(self._events) - 1 <= last_id and self.status == "running":
                self._condition.wait(timeout)
            return self._events[last_id + 1 :]

    @property
    def finished_state(self) -> bool:
        return self.status != "running"

    # ---- state ------------------------------------------------------------------------------------------

    def snapshot(self) -> dict:
        with self._condition:
            return {
                "id": self.id,
                "action": self.action,
                "title": self.title,
                "status": self.status,
                "error": self.error,
                "note": self.note,
                "now": time.time(),  # the server's clock, so the page's timers are right even if its own clock differs
                "started": self.started,
                "finished": self.finished,
                "total": self.total,
                "done": self.done,
                "devices": [dict(d, host=h) for h, d in self.devices.items()],
                "results": list(self.results),
                "extra": dict(self.extra),
                "info": dict(self.info),
                "stopped": self.cancel.all_requested,
                "last_event": len(self._events) - 1,
            }

    def finish(self, error: str | None = None):
        with self._condition:
            self.error = error
            self.status = "failed" if error else "done"
            self.finished = time.time()
            self._condition.notify_all()
        self.emit({"type": "finished", "status": self.status, "error": error})


class WebDisplay:
    """Stands in for the terminal display: records every device's progress on the job."""

    def __init__(self, job: Job):
        self.job = job

    def __call__(self, title, hosts, note=None, labels=None):
        job = self.job
        labels = labels or {}
        with job._condition:
            job.total = len(hosts)
            job.done = 0
            job.note = note
            job.devices = {
                host: {
                    "label": labels.get(host, host),
                    "status": "queued",
                    "stage": "",
                    "percent": None,
                    "message": "",
                    "output_file": None,
                    "started": None,
                    "finished": None,
                }
                for host in hosts
            }
        job.emit({"type": "start", "snapshot": job.snapshot()})
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def update(self, host: str, stage: str, percent: int | None = None):
        job = self.job
        device = job.devices.get(host)
        if device is None or device["status"] in ("ok", "failed", "cancelled"):
            return
        with job._condition:
            if device["started"] is None:
                device["started"] = time.time()
            device.update(status="running", stage=stage, percent=percent)
        job.emit(
            {"type": "device", "host": host, "status": "running", "stage": stage, "percent": percent,
             "started": device["started"]}
        )  # fmt: skip

    def finish(self, result: DeviceResult):
        job = self.job
        device = job.devices.get(result.hostname)
        if device is None:
            return
        with job._condition:
            now = time.time()
            device.update(
                status=(
                    "cancelled"
                    if result.cancelled
                    else "ok" if result.success else "failed"
                ),
                stage="",
                percent=100 if result.success else None,
                message=result.message,
                output_file=result.output_file,
                started=device["started"] or now,
                finished=now,
            )
            job.done += 1
            job.results.append(
                {
                    "host": result.hostname,
                    "label": result.label,
                    "name": result.name,
                    "success": result.success,
                    "message": result.message,
                    "output_file": result.output_file,
                }
            )
        job.emit(
            {"type": "device", "host": result.hostname, "status": device["status"], "message": result.message,
             "output_file": result.output_file, "started": device["started"], "finished": device["finished"],
             "done": job.done, "total": job.total}
        )  # fmt: skip


class JobManager:
    """Starts jobs in background threads and remembers recent ones. One job runs at a time."""

    def __init__(self, keep: int = 20):
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._keep = keep
        self._lock = threading.Lock()

    @property
    def running(self) -> Job | None:
        with self._lock:
            return next((j for j in self._jobs.values() if j.status == "running"), None)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def recent(self) -> list[Job]:
        with self._lock:
            return [self._jobs[i] for i in reversed(self._order)]

    def start(self, action: str, title: str, work: Callable[[Job], None]) -> Job:
        with self._lock:
            if any(j.status == "running" for j in self._jobs.values()):
                raise Busy("Another job is still running. Wait for it to finish.")
            job = Job(action, title)
            self._jobs[job.id] = job
            self._order.append(job.id)
            for stale in self._order[: -self._keep]:
                self._jobs.pop(stale, None)
            self._order = self._order[-self._keep :]

        def run():
            try:
                with use_display(WebDisplay(job), job.cancel):
                    work(job)
                job.finish()
            except Exception as e:  # a job must never die silently
                log.error(f"Job {job.id} ({action}) failed: {e}", exc_info=True)
                job.finish(friendly_error(e))

        threading.Thread(target=run, name=f"job-{job.id}", daemon=True).start()
        return job
