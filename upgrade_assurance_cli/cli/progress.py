"""Running a task against many devices at once, with live progress.

The work is almost entirely waiting on firewalls (API calls, tech support generation, downloads), so devices are
processed by threads rather than processes. That keeps 100 parallel devices cheap, where 100 worker processes would
each cost tens of megabytes and seconds to start.

Workers report what they're doing (device, stage, optional percentage) and the main thread turns that into a live
display: an overall bar plus a line per device. When the output isn't a terminal (pipes, CI) the display falls back to
plain log lines.
"""

import contextlib
import contextvars
import queue as queue_module
import threading
import time
from typing import Callable

from rich import get_console
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Column

from upgrade_assurance_cli.cli.results import DeviceResult, device_label, friendly_error
from upgrade_assurance_cli.cli.utils import log

ProgressCallback = Callable[..., None]

# ----------------------------------------------------------------------------------------------------------------
# Worker side
# ----------------------------------------------------------------------------------------------------------------

_events: queue_module.Queue | None = None


class Cancelled(BaseException):
    """Raised inside a device's work when it was asked to stop.

    Deliberately not an `Exception`: the many `except Exception` blocks around a device's work (which turn any error
    into a failed result) must not swallow it. The pool turns it into a 'cancelled' result.
    """

    def __init__(self, note: str = ""):
        super().__init__(note)
        self.note = note


class CancelControl:
    """What a run has been asked to stop: all of it, or particular devices. Safe to use from any thread."""

    def __init__(self):
        self._all = threading.Event()
        self._hosts: set[str] = set()
        self._lock = threading.Lock()

    def cancel_all(self):
        self._all.set()

    def cancel(self, *hosts: str):
        with self._lock:
            self._hosts.update(hosts)

    @property
    def all_requested(self) -> bool:
        return self._all.is_set()

    def is_cancelled(self, host: str) -> bool:
        with self._lock:
            return self._all.is_set() or host in self._hosts


_cancel: CancelControl | None = None  # of the run in progress, like `_events`
_current = threading.local()  # the device the current worker thread is working on
_cancel_override: contextvars.ContextVar[CancelControl | None] = contextvars.ContextVar(
    "cancel_override", default=None
)


def check_cancelled(host: str | None = None):
    """Raises `Cancelled` if the device this thread is working on (or `host`) has been asked to stop."""
    control = _cancel
    host = host or getattr(_current, "host", None)
    if control is not None and host and control.is_cancelled(host):
        raise Cancelled()


def pause(seconds: float, step: float = 0.25):
    """Sleeps, but notices a request to stop within a fraction of a second instead of at the end."""
    remaining = seconds
    while remaining > 0:
        wait = min(step, remaining)
        time.sleep(wait)
        remaining -= wait
        check_cancelled()


# A display supplied by the caller (the web server) for the runs started in the current thread. When it is set,
# it is used instead of the terminal display.
_display_override: contextvars.ContextVar[Callable | None] = contextvars.ContextVar(
    "display_override", default=None
)


@contextlib.contextmanager
def use_display(factory: Callable, cancel: CancelControl | None = None):
    """Within this block, runs started by the current thread report to `factory(...)` instead of the terminal, and
    can be stopped through `cancel`."""
    token = _display_override.set(factory)
    cancel_token = _cancel_override.set(cancel)
    try:
        yield
    finally:
        _display_override.reset(token)
        _cancel_override.reset(cancel_token)


def report(host: str, stage: str, percent: int | None = None):
    """Tells the display what a device is doing now. Does nothing outside `run_with_progress`."""
    check_cancelled(host)  # every progress report is a chance to stop
    events = _events
    if events is None:
        return
    try:
        events.put_nowait((host, stage, percent))
    except Exception:  # progress is cosmetic, it must never break a device's run
        pass


def reporter_for(host: str) -> ProgressCallback:
    """Returns `report(stage, percent=None)` bound to one device."""

    def bound(stage: str, percent: int | None = None):
        report(host, stage, percent)

    return bound


# ----------------------------------------------------------------------------------------------------------------
# Displays
# ----------------------------------------------------------------------------------------------------------------


class PlainDisplay:
    """Log lines instead of a live display: one per stage change and per finished device."""

    def __init__(
        self,
        title: str,
        hosts: list[str],
        note: str | None = None,
        labels: dict[str, str] | None = None,
    ):
        self._labels = labels or {}
        self._last_stage: dict[str, str] = {}
        self._done: set[str] = set()
        log.info(f"{title}: {len(hosts)} devices")
        if note:
            log.info(note)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def update(self, host: str, stage: str, percent: int | None = None):
        if host in self._done or self._last_stage.get(host) == stage:
            return
        if percent is not None and self._last_stage.get(host, "").startswith(
            stage.split(" ")[0]
        ):
            return  # don't log every percentage point
        self._last_stage[host] = stage
        log.info(f"{self._labels.get(host, host)}: {stage}")

    def finish(self, result: DeviceResult):
        self._done.add(result.hostname)
        label = self._labels.get(result.hostname, result.hostname)
        if result.cancelled:
            log.warning(f"{label}: cancelled")
        elif result.success:
            log.info(f"{label}: done {result.output_file or ''}".rstrip())
        else:
            log.error(f"{label}: FAILED - {result.message}")


class LiveDisplay:
    """An overall bar plus one animated line per device, redrawn in place.

    With more devices than fit on screen, only the busiest rows are drawn (running first, then recent failures, then
    recent successes, then queued) and the panel footer carries the totals.
    """

    def __init__(
        self,
        title: str,
        hosts: list[str],
        note: str | None = None,
        console: Console | None = None,
        labels: dict[str, str] | None = None,
    ):
        labels = labels or {}
        self.console = console or get_console()
        self.overall = Progress(
            TextColumn("[bold]Overall"),
            BarColumn(bar_width=None, complete_style="green", finished_style="green"),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self.console,
        )
        self.devices = Progress(
            SpinnerColumn("dots", style="cyan", finished_text=" "),
            TextColumn(
                "[bold cyan]{task.fields[host]}",
                table_column=Column(
                    min_width=max(len(labels.get(h, h)) for h in hosts), no_wrap=True
                ),
            ),
            BarColumn(bar_width=24),
            TextColumn("{task.fields[pct]:>4}"),
            TextColumn(
                "{task.fields[status]}",
                table_column=Column(ratio=1, no_wrap=True, overflow="ellipsis"),
            ),
            TimeElapsedColumn(),
            console=self.console,
        )
        self._overall_task = self.overall.add_task("devices", total=len(hosts))
        self._order = list(hosts)
        self._tasks: dict[str, TaskID] = {
            host: self.devices.add_task(
                "",
                total=None,
                start=False,
                host=labels.get(host, host),
                pct="",
                status="[dim]queued[/dim]",
            )
            for host in hosts
        }
        self._started: set[str] = set()
        self._finished: set[str] = set()
        self._ok: list[str] = []  # in the order they finished
        self._failed: list[str] = []
        self._base_subtitle = f"{len(hosts)} devices" + (f" · {note}" if note else "")
        self._panel = Panel(
            Group(self.overall, self.devices),
            title=f"[bold]{title}[/bold]",
            subtitle=self._base_subtitle,
            border_style="cyan",
        )
        self._live = Live(self._panel, console=self.console, refresh_per_second=12)
        self._relayout()

    def __enter__(self):
        self._live.__enter__()
        return self

    def __exit__(self, *exc):
        return self._live.__exit__(*exc)

    def _relayout(self):
        """Chooses which device rows to draw when there are more than the terminal can show."""
        rows = max(4, self.console.size.height - 8)
        running = [
            h for h in self._order if h in self._started and h not in self._finished
        ]
        queued = [h for h in self._order if h not in self._started]

        if len(self._order) <= rows:
            visible = set(self._order)
        else:
            visible = set()
            for group in (running, reversed(self._failed), reversed(self._ok), queued):
                for host in group:
                    if len(visible) >= rows:
                        break
                    visible.add(host)

        for host, task in self._tasks.items():
            self.devices.update(task, visible=host in visible)

        if len(self._order) > rows:
            self._panel.subtitle = (
                f"{len(running)} running · {len(queued)} queued · "
                f"{len(self._ok)} done · {len(self._failed)} failed"
                f" · showing {len(visible)} of {len(self._order)}"
            )
        else:
            self._panel.subtitle = self._base_subtitle

    def _start(self, host: str):
        if host not in self._started:
            self._started.add(host)
            self.devices.start_task(self._tasks[host])
            self._relayout()

    def update(self, host: str, stage: str, percent: int | None = None):
        if host in self._finished or host not in self._tasks:
            return
        self._start(host)
        task = self._tasks[host]
        if percent is None:
            # Unknown progress: show a pulsing bar
            self.devices.update(task, total=None, completed=0, pct="", status=stage)
        else:
            self.devices.update(
                task, total=100, completed=percent, pct=f"{percent}%", status=stage
            )

    def finish(self, result: DeviceResult):
        host = result.hostname
        if host not in self._tasks or host in self._finished:
            return
        self._start(host)
        self._finished.add(host)
        if result.cancelled:
            status = f"[yellow]■ {result.message or 'cancelled'}[/yellow]"
            pct = ""
            self._failed.append(host)
        elif result.success:
            what = (result.output_file or "done").split("/")[-1]
            note = f" [yellow]({result.message})[/yellow]" if result.message else ""
            status = f"[green]✔ {what}[/green]{note}"
            pct = "100%"
            self._ok.append(host)
        else:
            status = f"[bold red]✘ {result.message}[/bold red]"
            pct = ""
            self._failed.append(host)
        self.devices.update(
            self._tasks[host], total=100, completed=100, pct=pct, status=status
        )
        self.overall.advance(self._overall_task)
        self._relayout()


# ----------------------------------------------------------------------------------------------------------------
# Running
# ----------------------------------------------------------------------------------------------------------------


STOP_GRACE_SECONDS = (
    3  # how long a device gets to notice a request to stop before it is left behind
)


def run_with_progress(
    worker: Callable,
    exec_args: list,
    title: str = "Working",
    note: str | None = None,
    display_factory: Callable | None = None,
    cancel: CancelControl | None = None,
    parallel: int | None = None,
) -> list[DeviceResult]:
    """Runs `worker(args)` for every item at the same time, with live progress. Returns results in input order.
    (`parallel` limits that, and is for the tests: no command offers it.)

    Workers are expected to return a `DeviceResult` rather than raise. If one does raise anyway, that device is
    reported as failed and the rest carry on.
    """
    global _events, _cancel

    if not exec_args:
        return []
    # Each device runs once: results are kept by host, so a host listed twice would never be counted as done
    unique = []
    for a in exec_args:
        if a.hostname not in {u.hostname for u in unique}:
            unique.append(a)
    hosts = [a.hostname for a in unique]
    names = {a.hostname: getattr(a, "name", None) for a in exec_args}
    labels = {h: device_label(h, n) for h, n in names.items()}
    if display_factory is None:
        display_factory = _display_override.get() or (
            LiveDisplay if get_console().is_terminal else PlainDisplay
        )

    control = cancel or _cancel_override.get() or CancelControl()
    events: queue_module.Queue = queue_module.Queue()
    to_do: queue_module.Queue = queue_module.Queue()
    finished: queue_module.Queue = queue_module.Queue()
    for args in unique:
        to_do.put(args)

    started: set[str] = set()
    lock = threading.Lock()
    stop_seen: dict[str, float] = {}

    def work():
        while True:
            try:
                args = to_do.get_nowait()
            except queue_module.Empty:
                return
            host = args.hostname
            _current.host = host
            with lock:
                started.add(host)
            try:
                if control.is_cancelled(host):  # stopped before it ever started
                    result = DeviceResult(
                        host, False, "Cancelled before it started", cancelled=True
                    )
                else:
                    result = worker(args)
            except Cancelled as stop:
                result = DeviceResult(
                    host, False, stop.note or "Cancelled", cancelled=True
                )
            except Exception as e:
                log.error(f"{host}: unexpected error: {e}")
                result = DeviceResult(host, False, friendly_error(e))
            finally:
                _current.host = None
            finished.put(result)

    results: dict[str, DeviceResult] = {}

    def _abandon_stopped():
        """A device that was asked to stop but is stuck in a network call cannot see the request. After a short grace
        (for the ones that can), it is reported as stopped and left behind: its thread finishes on its own, and its
        late result is ignored. Devices that never started are stopped at once."""
        now = time.time()
        for host in hosts:
            if host in results or not control.is_cancelled(host):
                continue
            with lock:
                running = host in started
            first = stop_seen.setdefault(host, now)
            if running and now - first < STOP_GRACE_SECONDS:
                continue
            result = DeviceResult(
                host,
                False,
                "Stopped" if running else "Cancelled before it started",
                cancelled=True,
            )
            result.name = names.get(host)
            results[host] = result
            display.finish(result)

    _events, _cancel = events, control
    try:
        # Daemon threads, so Ctrl-C ends the program straight away instead of waiting out a long tech support job
        for _ in range(max(1, min(parallel or len(unique), len(unique)))):
            threading.Thread(target=work, daemon=True).start()

        with display_factory(title, hosts, note=note, labels=labels) as display:
            while len(results) < len(unique):
                try:
                    _drain(events, display)
                    result = finished.get(timeout=0.1)
                except queue_module.Empty:
                    _abandon_stopped()
                    continue
                except KeyboardInterrupt:
                    if control.all_requested:  # a second Ctrl-C: quit at once
                        raise
                    log.warning(
                        "Stopping: each device stops at its next step. Press Ctrl-C again to quit at once."
                    )
                    control.cancel_all()
                    continue
                if (
                    result.hostname in results
                ):  # already stopped and left behind: its late result is ignored
                    continue
                result.name = result.name or names.get(result.hostname)
                results[result.hostname] = result
                display.finish(result)
    finally:
        _events, _cancel = None, None

    return [results[a.hostname] for a in unique]


def _drain(events, display):
    while True:
        try:
            host, stage, percent = events.get_nowait()
        except queue_module.Empty:
            return
        display.update(host, stage, percent)
